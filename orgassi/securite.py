"""Sécurité : comptes locaux, limitation des tentatives, jeton Sekoia, journal d'audit, purge RGPD.

Comptes : `donnees/utilisateurs.yaml` (mots de passe hachés scrypt via Werkzeug), gérés
en ligne de commande (`python -m orgassi utilisateur ...`). Prévu pour être remplacé
par un SSO d'entreprise plus tard (l'identité viendrait alors du reverse proxy).
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import secrets
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml
from werkzeug.security import check_password_hash, generate_password_hash

from .config import Absence, Chemins, charger_absences, ecrire_atomique, motif_minimise, sauver_absences
from .verrou import verrou_donnees

LONGUEUR_MIN_MDP = 12


# --------------------------------------------------------------------------- #
# Comptes
# --------------------------------------------------------------------------- #
def _fichier_comptes(ch: Chemins) -> Path:
    return ch.donnees / "utilisateurs.yaml"


def charger_comptes(ch: Chemins) -> dict[str, dict]:
    f = _fichier_comptes(ch)
    if not f.exists():
        return {}
    return (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("utilisateurs", {}) or {}


def _sauver_comptes(ch: Chemins, comptes: dict) -> None:
    ecrire_atomique(_fichier_comptes(ch), yaml.safe_dump({"utilisateurs": comptes}, allow_unicode=True,
                                                         sort_keys=True))


def valider_mdp(mdp: str) -> None:
    if len(mdp) < LONGUEUR_MIN_MDP:
        raise ValueError(f"Mot de passe trop court ({LONGUEUR_MIN_MDP} caractères minimum).")


def definir_compte(ch: Chemins, login: str, mdp: str) -> None:
    login = login.strip().lower()
    if not login or not login.replace(".", "").replace("-", "").replace("_", "").isalnum():
        raise ValueError("Identifiant invalide (lettres, chiffres, . - _).")
    valider_mdp(mdp)
    with verrou_donnees(ch):
        comptes = charger_comptes(ch)
        # Nouveau mot de passe : toutes les sessions ouvertes avec l'ancien sont invalidées
        comptes[login] = {"hash": generate_password_hash(mdp), "actif": True,
                          "modifie_le": datetime.now().isoformat(timespec="seconds"),
                          "sessions_valides_depuis": time.time()}
        _sauver_comptes(ch, comptes)


def fermer_sessions(ch: Chemins, login: str) -> None:
    """Invalide toutes les sessions du compte (déconnexion, départ, soupçon de vol de cookie)."""
    with verrou_donnees(ch):
        comptes = charger_comptes(ch)
        if login in comptes:
            comptes[login]["sessions_valides_depuis"] = time.time()
            _sauver_comptes(ch, comptes)


DUREE_SESSION = 12 * 3600  # durée absolue, indépendante du renouvellement du cookie


def session_valide(ch: Chemins, login: str | None, connecte_le) -> bool:
    """Le compte existe, est actif, la session est postérieure à la dernière invalidation et a
    moins de 12 h. Le cookie seul ne suffit donc plus (compte supprimé, déconnexion, mot de passe changé)."""
    if not login or not isinstance(connecte_le, (int, float)):
        return False
    c = charger_comptes(ch).get(login)
    if not c or not c.get("actif", True):
        return False
    if connecte_le < float(c.get("sessions_valides_depuis") or 0):
        return False
    return 0 <= time.time() - connecte_le < DUREE_SESSION


def supprimer_compte(ch: Chemins, login: str) -> bool:
    with verrou_donnees(ch):
        comptes = charger_comptes(ch)
        if comptes.pop(login.strip().lower(), None) is None:
            return False
        _sauver_comptes(ch, comptes)
        return True


# Hash factice pour que la vérification d'un login inconnu prenne le même temps
_HASH_FACTICE = generate_password_hash(secrets.token_hex(16))


def verifier_identifiants(ch: Chemins, login: str, mdp: str) -> bool:
    c = charger_comptes(ch).get((login or "").strip().lower())
    if not c or not c.get("actif", True):
        check_password_hash(_HASH_FACTICE, mdp or "")
        return False
    return check_password_hash(c["hash"], mdp or "")


class Limiteur:
    """Bloque un identifiant / une IP après trop d'échecs de connexion."""

    def __init__(self, essais: int = 5, fenetre: int = 900, blocage: int = 900):
        self.essais, self.fenetre, self.blocage = essais, fenetre, blocage
        self._echecs: dict[str, list[float]] = {}
        self._verrou = threading.Lock()

    def bloque(self, *cles: str) -> bool:
        now = time.monotonic()
        with self._verrou:
            for c in cles:
                recents = [t for t in self._echecs.get(c, []) if now - t < max(self.fenetre, self.blocage)]
                self._echecs[c] = recents
                if len(recents) >= self.essais and now - recents[-1] < self.blocage:
                    return True
        return False

    def echec(self, *cles: str) -> None:
        with self._verrou:
            for c in cles:
                self._echecs.setdefault(c, []).append(time.monotonic())

    def succes(self, *cles: str) -> None:
        with self._verrou:
            for c in cles:
                self._echecs.pop(c, None)


# --------------------------------------------------------------------------- #
# Secrets
# --------------------------------------------------------------------------- #
def cle_secrete(ch: Chemins) -> str:
    """Clé de signature des sessions : variable d'environnement, sinon fichier généré (0600)."""
    if os.environ.get("ORGASSI_SECRET_KEY"):
        return os.environ["ORGASSI_SECRET_KEY"]
    f = ch.donnees / ".cle_secrete"
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(secrets.token_urlsafe(48), encoding="utf-8")
        os.chmod(f, 0o600)
    return f.read_text(encoding="utf-8").strip()


def jeton_sekoia_valide(fourni: str | None) -> bool:
    """Jeton courant, ou jeton précédent pendant une rotation (ORGASSI_SEKOIA_TOKEN_PRECEDENT),
    le temps de mettre à jour le secret côté Sekoia sans interrompre l'attribution des alertes."""
    if not fourni:
        return False
    ok = False
    for var in ("ORGASSI_SEKOIA_TOKEN", "ORGASSI_SEKOIA_TOKEN_PRECEDENT"):
        attendu = os.environ.get(var, "")
        if len(attendu) >= 32 and hmac.compare_digest(fourni.encode(), attendu.encode()):
            ok = True
    return ok


def ip_sekoia_autorisee(ip: str | None) -> bool:
    """Adresses autorisées sur l'API Sekoia (ORGASSI_SEKOIA_IPS : IP ou réseaux CIDR séparés par
    des virgules, typiquement l'adresse du local runner). Variable vide = pas de filtrage."""
    liste = [x.strip() for x in os.environ.get("ORGASSI_SEKOIA_IPS", "").split(",") if x.strip()]
    if not liste:
        return True
    try:
        adresse = ipaddress.ip_address(ip or "")
    except ValueError:
        return False
    for reseau in liste:
        try:
            if adresse in ipaddress.ip_network(reseau, strict=False):
                return True
        except ValueError:
            continue
    return False


# --------------------------------------------------------------------------- #
# Journal d'audit (JSON lines)
# --------------------------------------------------------------------------- #
_verrou_audit = threading.Lock()


def auditer(ch: Chemins, utilisateur: str | None, action: str, **details) -> None:
    ligne = {"le": datetime.now().astimezone().isoformat(timespec="seconds"),
             "utilisateur": utilisateur, "action": action, **details}
    texte = json.dumps(ligne, ensure_ascii=False, default=str) + "\n"
    try:
        with _verrou_audit:
            f = ch.donnees / "audit.log"
            f.parent.mkdir(parents=True, exist_ok=True)
            with f.open("a", encoding="utf-8") as fh:
                fh.write(texte)
    except OSError as e:  # disque plein… : ne jamais bloquer l'outil, mais garder une trace
        sys.stderr.write(f"[audit indisponible : {e}] {texte}")


# --------------------------------------------------------------------------- #
# Minimisation des données (RGPD)
# --------------------------------------------------------------------------- #
def purger(ch: Chemins, retention_mois: int = 12, aujourd_hui: date | None = None) -> dict:
    """Supprime les données plus anciennes que la rétention et neutralise les motifs sensibles."""
    with verrou_donnees(ch):
        return _purger(ch, retention_mois, aujourd_hui)


def _purger(ch: Chemins, retention_mois: int, aujourd_hui: date | None) -> dict:
    limite = (aujourd_hui or date.today()) - timedelta(days=int(retention_mois * 30.5))
    bilan = {"absences": 0, "motifs": 0, "plannings": 0, "fichiers": 0}

    absences, gardees = charger_absences(ch), []
    for a in absences:
        if a.au < limite:
            bilan["absences"] += 1
            continue
        m = motif_minimise(a.motif)
        if m != a.motif:
            bilan["motifs"] += 1
        gardees.append(Absence(a.nom, a.du, a.au, m, a.source))
    if bilan["absences"] or bilan["motifs"]:
        sauver_absences(ch, gardees)

    for f in ch.plannings.glob("*.json"):
        try:
            lundi = date.fromisoformat(json.loads(f.read_text(encoding="utf-8"))["lundi"])
        except (OSError, ValueError, KeyError):
            continue
        if lundi + timedelta(days=6) < limite:
            f.unlink()
            bilan["plannings"] += 1

    seuil = time.time() - retention_mois * 30.5 * 86400
    for dossier in (ch.sortie / "mails", ch.sortie / "sekoia", ch.sortie):
        if dossier.is_dir():
            for f in dossier.iterdir():
                if f.is_file() and f.stat().st_mtime < seuil:
                    f.unlink()
                    bilan["fichiers"] += 1

    audit = ch.donnees / "audit.log"
    with _verrou_audit:  # aucune ligne écrite pendant la réécriture ne doit être perdue
        if audit.exists():
            lignes = audit.read_text(encoding="utf-8").splitlines()
            gardees_l = [l for l in lignes if l[8:18] >= limite.isoformat() or not l.startswith('{"le": "')]
            if len(gardees_l) != len(lignes):
                ecrire_atomique(audit, "\n".join(gardees_l) + ("\n" if gardees_l else ""))
    return bilan

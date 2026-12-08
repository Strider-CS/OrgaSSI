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
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml
from werkzeug.security import check_password_hash, generate_password_hash

from .config import Absence, Chemins, charger_absences, motif_minimise, sauver_absences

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
    f = _fichier_comptes(ch)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(yaml.safe_dump({"utilisateurs": comptes}, allow_unicode=True, sort_keys=True), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(f)


def valider_mdp(mdp: str) -> None:
    if len(mdp) < LONGUEUR_MIN_MDP:
        raise ValueError(f"Mot de passe trop court ({LONGUEUR_MIN_MDP} caractères minimum).")


def definir_compte(ch: Chemins, login: str, mdp: str) -> None:
    login = login.strip().lower()
    if not login or not login.replace(".", "").replace("-", "").replace("_", "").isalnum():
        raise ValueError("Identifiant invalide (lettres, chiffres, . - _).")
    valider_mdp(mdp)
    comptes = charger_comptes(ch)
    comptes[login] = {"hash": generate_password_hash(mdp), "actif": True,
                      "modifie_le": datetime.now().isoformat(timespec="seconds")}
    _sauver_comptes(ch, comptes)


def supprimer_compte(ch: Chemins, login: str) -> bool:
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
    attendu = os.environ.get("ORGASSI_SEKOIA_TOKEN", "")
    return bool(attendu) and len(attendu) >= 32 and bool(fourni) and hmac.compare_digest(fourni, attendu)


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
    with _verrou_audit:
        f = ch.donnees / "audit.log"
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ligne, ensure_ascii=False, default=str) + "\n")


# --------------------------------------------------------------------------- #
# Minimisation des données (RGPD)
# --------------------------------------------------------------------------- #
def purger(ch: Chemins, retention_mois: int = 12, aujourd_hui: date | None = None) -> dict:
    """Supprime les données plus anciennes que la rétention et neutralise les motifs sensibles."""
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
    if audit.exists():
        lignes = audit.read_text(encoding="utf-8").splitlines()
        gardees_l = [l for l in lignes if l[8:18] >= limite.isoformat() or not l.startswith('{"le": "')]
        if len(gardees_l) != len(lignes):
            audit.write_text("\n".join(gardees_l) + ("\n" if gardees_l else ""), encoding="utf-8")
    return bilan

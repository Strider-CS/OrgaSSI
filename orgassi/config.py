"""Chargement / sauvegarde de la configuration, de l'équipe et des absences."""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

ROLES = ("SOC", "BAL")
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
TYPES_PREFERENCE = ("prefere", "evite")

# Minimisation RGPD : aucun motif révélant une information de santé / vie privée n'est stocké
MOTIFS_SENSIBLES = ("MALADIE", "MALADE", "ARRET", "ARRÊT", "MEDICAL", "MÉDICAL", "MATERNITE", "MATERNITÉ",
                    "PATERNITE", "PATERNITÉ", "HOSPITAL", "ACCIDENT", "THERAPEUTIQUE", "THÉRAPEUTIQUE",
                    "DECES", "DÉCÈS", "SYNDICAL", "GROSSESSE", "HANDICAP", "URGENCE PERSO")
MOTIF_GENERIQUE = "Indisponible"


def motif_minimise(motif: str) -> str:
    m = (motif or "").upper()
    return MOTIF_GENERIQUE if any(s in m for s in MOTIFS_SENSIBLES) else motif


class DonneesInvalides(ValueError):
    """Fichier de configuration ou de données illisible ou incohérent (message lisible)."""


# --------------------------------------------------------------------------- #
# Modèles
# --------------------------------------------------------------------------- #
@dataclass
class Preference:
    type: str                 # "prefere" | "evite"
    role: str | None = None   # "SOC" | "BAL" | None (= les deux)
    jour: str | None = None   # "lundi"... | None (= tous les jours)

    def concerne(self, role: str, jour: date) -> bool:
        if self.role and self.role != role:
            return False
        if self.jour and JOURS.index(self.jour) != jour.weekday():
            return False
        return True


@dataclass
class Membre:
    nom: str
    email: str = ""
    actif: bool = True
    jours_off: list[str] = field(default_factory=list)  # jours récurrents non travaillés
    preferences: list[Preference] = field(default_factory=list)
    horoquartz: str = ""  # nom dans Horoquartz si différent (ex. « DUPONT JEAN »)
    sekoia_id: str = ""   # identifiant de l'utilisateur dans Sekoia (UUID)


@dataclass
class Absence:
    nom: str
    du: date
    au: date
    motif: str = ""
    source: str = ""      # "" = saisie manuelle, "horoquartz" = importée

    def couvre(self, jour: date) -> bool:
        return self.du <= jour <= self.au


@dataclass
class Reglages:
    max_creneaux_semaine: int = 2
    semaines_historique: int = 12
    heure_debut: str = "07:00"
    heure_fin: str = "19:00"
    fuseau: str = "Europe/Paris"
    statut_agenda: str = "BUSY"
    feries_ignores: list[str] = field(default_factory=list)
    feries_supplementaires: list[date] = field(default_factory=list)
    messagerie: dict = field(default_factory=dict)
    horoquartz: dict = field(default_factory=dict)
    retention_mois: int = 12
    brouillon_automatique: bool = True   # brouillon de la semaine suivante créé dès le jeudi


# --------------------------------------------------------------------------- #
# Chemins
# --------------------------------------------------------------------------- #
class Chemins:
    def __init__(self, base: str | Path | None = None):
        self.base = Path(base or os.environ.get("ORGASSI_DIR") or Path(__file__).resolve().parent.parent)
        self.config = self.base / "config.yaml"
        self.donnees = self.base / "donnees"
        self.equipe = self.donnees / "equipe.yaml"
        self.absences = self.donnees / "absences.yaml"
        self.plannings = self.donnees / "plannings"
        self.sortie = self.base / "sortie"

    def preparer(self) -> None:
        for d in (self.donnees, self.plannings, self.sortie):
            d.mkdir(parents=True, exist_ok=True)
        if not self.config.exists():  # premier lancement : configuration d'exemple
            exemple = Path(__file__).resolve().parent.parent / "config.example.yaml"
            if exemple.exists():
                self.config.write_text(exemple.read_text(encoding="utf-8"), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Lecture / écriture
# --------------------------------------------------------------------------- #
def _lire_yaml(chemin: Path) -> dict:
    if not chemin.exists():
        return {}
    try:
        with chemin.open(encoding="utf-8") as f:
            d = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        ligne = getattr(getattr(e, "problem_mark", None), "line", None)
        raise DonneesInvalides(f"{chemin.name} illisible"
                               + (f" (ligne {ligne + 1})" if ligne is not None else "") + ".") from e
    except ValueError as e:  # ex. date impossible (2027-02-30) refusée par le lecteur YAML
        raise DonneesInvalides(f"{chemin.name} : valeur invalide ({e}).") from e
    if not isinstance(d, dict):
        raise DonneesInvalides(f"{chemin.name} : contenu inattendu (un dictionnaire YAML est attendu).")
    return d


def ecrire_atomique(chemin: Path, texte: str, mode: int = 0o600) -> None:
    """Écrit `texte` sans jamais laisser de fichier tronqué : fichier temporaire, fsync, renommage.
    Un lecteur simultané voit l'ancienne ou la nouvelle version, jamais un état intermédiaire."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=chemin.parent, prefix=f".{chemin.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texte)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, chemin)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _ecrire_yaml(chemin: Path, contenu: dict, entete: str = "") -> None:
    ecrire_atomique(chemin, entete + yaml.safe_dump(contenu, allow_unicode=True, sort_keys=False,
                                                    default_flow_style=False))


def _heure(v, nom: str) -> str:
    """« 07:00 » ; accepte aussi 7:00 sans guillemets (lu par YAML comme 420 minutes)."""
    if isinstance(v, int) and not isinstance(v, bool):
        v = f"{v // 60:02d}:{v % 60:02d}"
    try:
        return time.fromisoformat(str(v).strip()).strftime("%H:%M")
    except ValueError:
        raise DonneesInvalides(f"config.yaml : horaires.{nom} invalide ({v!r}), format attendu HH:MM.")


def _en_date(v, ou: str = "") -> date:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        raise DonneesInvalides(f"{ou or 'Date'} : date invalide ({v!r}), format attendu AAAA-MM-JJ.")


def _entier(v, nom: str) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        raise DonneesInvalides(f"config.yaml : {nom} doit être un nombre ({v!r}).")


def charger_reglages(chemins: Chemins) -> Reglages:
    d = _lire_yaml(chemins.config)
    regles = d.get("regles", {}) or {}
    horaires = d.get("horaires", {}) or {}
    feries = d.get("jours_feries", {}) or {}
    fuseau = str(horaires.get("fuseau", "Europe/Paris"))
    try:
        ZoneInfo(fuseau)
    except (ZoneInfoNotFoundError, ValueError):
        raise DonneesInvalides(f"config.yaml : fuseau horaire inconnu ({fuseau!r}), ex. Europe/Paris.")
    r = Reglages(
        max_creneaux_semaine=_entier(regles.get("max_creneaux_semaine", 2), "regles.max_creneaux_semaine"),
        semaines_historique=_entier(regles.get("semaines_historique", 12), "regles.semaines_historique"),
        heure_debut=_heure(horaires.get("debut", "07:00"), "debut"),
        heure_fin=_heure(horaires.get("fin", "19:00"), "fin"),
        fuseau=fuseau,
        statut_agenda=str(horaires.get("statut_agenda", "BUSY")).upper(),
        feries_ignores=list(feries.get("ignores", []) or []),
        feries_supplementaires=[_en_date(x, "config.yaml : jours_feries.supplementaires")
                                for x in (feries.get("supplementaires", []) or [])],
        messagerie=d.get("messagerie", {}) or {},
        horoquartz=d.get("horoquartz", {}) or {},
        retention_mois=_entier((d.get("donnees") or {}).get("retention_mois", 12), "donnees.retention_mois"),
        brouillon_automatique=bool(regles.get("brouillon_automatique", True)),
    )
    if r.heure_fin <= r.heure_debut:
        raise DonneesInvalides("config.yaml : horaires.fin doit être après horaires.debut.")
    return r


def _preference(p: dict, qui: str) -> Preference:
    type_ = str(p.get("type") or "").strip().lower().replace("é", "e")
    role = (str(p.get("role") or "").strip().upper() or None)
    jour = (str(p.get("jour") or "").strip().lower() or None)
    if type_ not in TYPES_PREFERENCE or (role and role not in ROLES) or (jour and jour not in JOURS):
        raise DonneesInvalides(f"equipe.yaml : préférence invalide pour {qui} ({p}).")
    return Preference(type=type_, role=role, jour=jour)


def charger_equipe(chemins: Chemins) -> list[Membre]:
    membres = []
    for m in _lire_yaml(chemins.equipe).get("equipe", []) or []:
        if not isinstance(m, dict) or not str(m.get("nom") or "").strip():
            raise DonneesInvalides(f"equipe.yaml : membre sans nom ({m}).")
        prefs = [_preference(p if isinstance(p, dict) else {}, m["nom"]) for p in (m.get("preferences") or [])]
        membres.append(Membre(
            nom=str(m["nom"]).strip(),
            email=str(m.get("email") or "").strip(),
            actif=bool(m.get("actif", True)),
            jours_off=[str(j).lower() for j in (m.get("jours_off") or [])],
            preferences=prefs,
            horoquartz=str(m.get("horoquartz") or "").strip(),
            sekoia_id=str(m.get("sekoia_id") or "").strip(),
        ))
    return membres


def sauver_equipe(chemins: Chemins, membres: list[Membre]) -> None:
    contenu = {"equipe": []}
    for m in membres:
        e = {"nom": m.nom, "email": m.email, "actif": m.actif}
        if m.horoquartz:
            e["horoquartz"] = m.horoquartz
        if m.sekoia_id:
            e["sekoia_id"] = m.sekoia_id
        if m.jours_off:
            e["jours_off"] = m.jours_off
        if m.preferences:
            e["preferences"] = [
                {k: v for k, v in (("type", p.type), ("role", p.role), ("jour", p.jour)) if v}
                for p in m.preferences
            ]
        contenu["equipe"].append(e)
    _ecrire_yaml(chemins.equipe, contenu,
                 "# Équipe OrgaSSI — modifiable à la main ou via l'interface.\n")


def charger_absences(chemins: Chemins) -> list[Absence]:
    res = []
    for a in _lire_yaml(chemins.absences).get("absences", []) or []:
        if not isinstance(a, dict) or not a.get("nom") or not a.get("du"):
            raise DonneesInvalides(f"absences.yaml : absence incomplète ({a}).")
        du = _en_date(a["du"], f"absences.yaml ({a['nom']})")
        au = _en_date(a.get("au") or du, f"absences.yaml ({a['nom']})")
        if au < du:
            raise DonneesInvalides(f"absences.yaml : fin avant début pour {a['nom']} ({du} → {au}).")
        res.append(Absence(nom=str(a["nom"]).strip(), du=du, au=au, motif=str(a.get("motif") or ""),
                           source=str(a.get("source") or "")))
    return res


def sauver_absences(chemins: Chemins, absences: list[Absence]) -> None:
    contenu = {"absences": [
        {"nom": a.nom, "du": a.du.isoformat(), "au": a.au.isoformat(), "motif": motif_minimise(a.motif),
         **({"source": a.source} if a.source else {})}
        for a in sorted(absences, key=lambda a: (a.du, a.nom))
    ]}
    _ecrire_yaml(chemins.absences, contenu,
                 "# Absences (congés, formations, indispos). Une absence = journée(s) entière(s).\n")

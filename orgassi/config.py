"""Chargement / sauvegarde de la configuration, de l'équipe et des absences."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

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
    with chemin.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _ecrire_yaml(chemin: Path, contenu: dict, entete: str = "") -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("w", encoding="utf-8") as f:
        if entete:
            f.write(entete)
        yaml.safe_dump(contenu, f, allow_unicode=True, sort_keys=False, default_flow_style=False)


def _en_date(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def charger_reglages(chemins: Chemins) -> Reglages:
    d = _lire_yaml(chemins.config)
    regles = d.get("regles", {}) or {}
    horaires = d.get("horaires", {}) or {}
    feries = d.get("jours_feries", {}) or {}
    return Reglages(
        max_creneaux_semaine=int(regles.get("max_creneaux_semaine", 2)),
        semaines_historique=int(regles.get("semaines_historique", 12)),
        heure_debut=str(horaires.get("debut", "07:00")),
        heure_fin=str(horaires.get("fin", "19:00")),
        fuseau=str(horaires.get("fuseau", "Europe/Paris")),
        statut_agenda=str(horaires.get("statut_agenda", "BUSY")).upper(),
        feries_ignores=list(feries.get("ignores", []) or []),
        feries_supplementaires=[_en_date(x) for x in (feries.get("supplementaires", []) or [])],
        messagerie=d.get("messagerie", {}) or {},
        horoquartz=d.get("horoquartz", {}) or {},
        retention_mois=int((d.get("donnees") or {}).get("retention_mois", 12)),
    )


def charger_equipe(chemins: Chemins) -> list[Membre]:
    membres = []
    for m in _lire_yaml(chemins.equipe).get("equipe", []) or []:
        prefs = [
            Preference(type=p["type"], role=p.get("role") or None, jour=p.get("jour") or None)
            for p in (m.get("preferences") or [])
        ]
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
        du = _en_date(a["du"])
        au = _en_date(a.get("au") or du)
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

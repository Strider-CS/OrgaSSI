"""Import des absences depuis un export Horoquartz : aperçu puis application.

Règles :
- les absences importées portent `source: horoquartz` ;
- un nouvel import REMPLACE les absences Horoquartz des personnes reconnues sur la
  période couverte par l'export (une annulation de congé disparaît donc aussi) ;
- les absences saisies à la main ne sont jamais modifiées.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import stockage
from .config import ROLES, Absence, Chemins, Membre, charger_absences, charger_equipe, charger_reglages, \
    sauver_absences, sauver_equipe
from .horoquartz import (DISPONIBLES_DEFAUT, Export, est_disponible, jetons, libelle_affichage,
                         nom_affichage, normaliser)

SOURCE = "horoquartz"


@dataclass
class Apercu:
    export: Export
    correspondances: dict[str, str | None]
    resultat: list[Absence]                      # liste complète des absences après import
    changements: list[dict] = field(default_factory=list)
    disponibles: Counter = field(default_factory=Counter)
    a_verifier: list[str] = field(default_factory=list)
    conflits: list[str] = field(default_factory=list)

    @property
    def non_reconnus(self) -> list[str]:
        return [p for p, n in self.correspondances.items() if n is None]

    @property
    def nb_changements(self) -> int:
        return sum(len(c["ajouts"]) + len(c["retraits"]) for c in self.changements)


def correspondre(personnes: list[str], membres: list[Membre]) -> dict[str, str | None]:
    res = {}
    for p in personnes:
        trouve = None
        for m in membres:
            if m.horoquartz and normaliser(m.horoquartz) == normaliser(p):
                trouve = m.nom
                break
        if trouve is None:
            trouve = next((m.nom for m in membres if not m.horoquartz and jetons(m.nom) == jetons(p)), None)
        res[p] = trouve
    return res


def _plages(jours: dict[date, str]) -> list[tuple[date, date, str]]:
    """Regroupe des jours (date → motif) en plages, en enjambant les week-ends."""
    plages = []
    for j in sorted(jours):
        if plages:
            du, au, motif = plages[-1]
            ecart = [au + timedelta(days=k) for k in range(1, (j - au).days)]
            if motif == jours[j] and all(d.weekday() >= 5 for d in ecart):
                plages[-1] = (du, j, motif)
                continue
        plages.append((j, j, jours[j]))
    return plages


def _fmt(du: date, au: date) -> str:
    return f"{du:%d/%m}" if du == au else f"{du:%d/%m} → {au:%d/%m}"


def apercu(chemins: Chemins, export: Export) -> Apercu:
    cfg = charger_reglages(chemins).horoquartz
    disponibles = cfg.get("libelles_disponibles") or DISPONIBLES_DEFAUT
    demi_indispo = cfg.get("demi_journee_indisponible", True)
    annulees_absentes = cfg.get("annulees_comme_absence", False)

    membres = charger_equipe(chemins)
    corr = correspondre(export.personnes, membres)
    concernes = {n for n in corr.values() if n}

    # Jours d'absence par membre d'après l'export
    nouveaux: dict[str, dict[date, str]] = {n: {} for n in concernes}
    compte_dispo, a_verifier = Counter(), []
    for ev in export.evenements:
        nom = corr.get(ev.personne)
        if est_disponible(ev.libelle, disponibles):
            compte_dispo[libelle_affichage(ev.libelle)] += len(ev.jours)
            continue
        if ev.signale:  # icône ✕ = absence annulée dans Horoquartz
            if not annulees_absentes:
                a_verifier.append(f"{nom or ev.personne} : absence annulée le {_fmt(ev.jours[0], ev.jours[-1])}, ignorée")
                continue
        if ev.demi_journee and not demi_indispo:
            continue
        if not nom:
            continue
        motif = libelle_affichage(ev.libelle) + (" (½ j)" if ev.demi_journee else "")
        for j in ev.jours:
            nouveaux[nom].setdefault(j, motif)

    # Remplacement des absences Horoquartz sur la période, pour les personnes reconnues
    debut, fin = export.debut, export.fin
    existantes = charger_absences(chemins)
    resultat, anciens_jours = [], {n: set() for n in concernes}
    for a in existantes:
        if a.source != SOURCE or a.nom not in concernes or a.au < debut or a.du > fin:
            resultat.append(a)
            continue
        j = max(a.du, debut)
        while j <= min(a.au, fin):
            anciens_jours[a.nom].add(j)
            j += timedelta(days=1)
        if a.du < debut:
            resultat.append(Absence(a.nom, a.du, debut - timedelta(days=1), a.motif, a.source))
        if a.au > fin:
            resultat.append(Absence(a.nom, fin + timedelta(days=1), a.au, a.motif, a.source))
    for nom, jours in nouveaux.items():
        for du, au, motif in _plages(jours):
            resultat.append(Absence(nom, du, au, motif, SOURCE))

    # Différences (jours ouvrés seulement)
    changements = []
    for nom in sorted(concernes):
        nv = {j for j in nouveaux[nom] if j.weekday() < 5}
        av = {j for j in anciens_jours[nom] if j.weekday() < 5}
        ajouts = [_fmt(d, a) for d, a, _ in _plages({j: "" for j in nv - av})]
        retraits = [_fmt(d, a) for d, a, _ in _plages({j: "" for j in av - nv})]
        if ajouts or retraits:
            changements.append({"nom": nom, "ajouts": ajouts, "retraits": retraits})

    # Conflits avec des plannings déjà faits
    conflits, cache = [], {}
    for nom, jours in nouveaux.items():
        for j in sorted(jours):
            lundi = stockage.lundi_de(j)
            if lundi not in cache:
                cache[lundi] = stockage.charger(chemins, lundi)
            p = cache[lundi]
            jd = next((d for d in (p or {}).get("jours", []) if d["date"] == j.isoformat()), None)
            for r in ROLES:
                if jd and jd.get(r) == nom:
                    conflits.append(f"{nom} est {r} le {j:%d/%m} mais sera absent(e) ({jours[j]})")

    return Apercu(export, corr, resultat, changements, compte_dispo, a_verifier, conflits)


def ajouter_membres(chemins: Chemins, personnes_hq: list[str]) -> list[str]:
    """Ajoute à l'équipe les personnes Horoquartz non reconnues. Retourne les noms créés."""
    membres = charger_equipe(chemins)
    crees = []
    for p in personnes_hq:
        nom = nom_affichage(p)
        if any(m.nom == nom for m in membres):
            continue
        membres.append(Membre(nom=nom, horoquartz=p))
        crees.append(nom)
    sauver_equipe(chemins, membres)
    return crees


def appliquer(chemins: Chemins, ap: Apercu) -> None:
    sauver_absences(chemins, ap.resultat)


def en_dict(ap: Apercu) -> dict:
    e = ap.export
    return {
        "periode": f"du {e.debut:%d/%m/%Y} au {e.fin:%d/%m/%Y}",
        "imprime_par": e.imprime_par,
        "correspondances": [{"horoquartz": p, "equipe": n} for p, n in ap.correspondances.items()],
        "non_reconnus": ap.non_reconnus,
        "changements": ap.changements,
        "nb_changements": ap.nb_changements,
        "disponibles": [f"{lib} ({n} j)" for lib, n in ap.disponibles.most_common()],
        "a_verifier": ap.a_verifier,
        "conflits": ap.conflits,
    }

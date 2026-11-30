"""Stockage des plannings hebdomadaires (un fichier JSON par semaine ISO)."""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timedelta

from .config import ROLES, Chemins


def lundi_de(jour: date) -> date:
    return jour - timedelta(days=jour.weekday())


def id_semaine(lundi: date) -> str:
    annee, semaine, _ = lundi.isocalendar()
    return f"{annee}-W{semaine:02d}"


def lundi_depuis_id(texte: str) -> date:
    """Accepte '2026-W49' ou une date ISO quelconque de la semaine."""
    if "W" in texte.upper():
        annee, sem = texte.upper().split("-W")
        return date.fromisocalendar(int(annee), int(sem), 1)
    return lundi_de(date.fromisoformat(texte))


def semaine_prochaine(aujourd_hui: date | None = None) -> date:
    return lundi_de(aujourd_hui or date.today()) + timedelta(days=7)


def _fichier(chemins: Chemins, lundi: date):
    return chemins.plannings / f"{id_semaine(lundi)}.json"


def charger(chemins: Chemins, lundi: date) -> dict | None:
    f = _fichier(chemins, lundi)
    if not f.exists():
        return None
    return json.loads(f.read_text(encoding="utf-8"))


def sauver(chemins: Chemins, planning: dict) -> None:
    chemins.plannings.mkdir(parents=True, exist_ok=True)
    planning["modifie_le"] = datetime.now().isoformat(timespec="seconds")
    f = _fichier(chemins, date.fromisoformat(planning["lundi"]))
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(planning, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(f)


def lister(chemins: Chemins) -> list[dict]:
    res = []
    for f in sorted(chemins.plannings.glob("*.json")):
        try:
            res.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return res


def compteurs_historique(chemins: Chemins, lundi: date, semaines: int) -> dict[str, Counter]:
    """Nombre de créneaux SOC / BAL par personne sur les `semaines` précédant `lundi`."""
    debut = lundi - timedelta(weeks=semaines)
    compte = {r: Counter() for r in ROLES}
    for p in lister(chemins):
        l = date.fromisoformat(p["lundi"])
        if not (debut <= l < lundi):
            continue
        for j in p["jours"]:
            for r in ROLES:
                if j.get(r):
                    compte[r][j[r]] += 1
    return compte

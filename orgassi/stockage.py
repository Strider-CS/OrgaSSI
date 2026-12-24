"""Stockage des plannings hebdomadaires (un fichier JSON par semaine ISO)."""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timedelta

from .config import ROLES, Chemins, DonneesInvalides, ecrire_atomique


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
    try:
        p = json.loads(f.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise DonneesInvalides(f"Planning {f.name} illisible (ligne {e.lineno}).") from e
    if not isinstance(p, dict) or "lundi" not in p or not isinstance(p.get("jours"), list):
        raise DonneesInvalides(f"Planning {f.name} incomplet.")
    return p


def sauver(chemins: Chemins, planning: dict) -> None:
    chemins.plannings.mkdir(parents=True, exist_ok=True)
    planning["modifie_le"] = datetime.now().isoformat(timespec="seconds")
    f = _fichier(chemins, date.fromisoformat(planning["lundi"]))
    ecrire_atomique(f, json.dumps(planning, ensure_ascii=False, indent=2))


def lister(chemins: Chemins, erreurs: list[str] | None = None) -> list[dict]:
    """Tous les plannings lisibles ; les fichiers abîmés sont ignorés et signalés dans `erreurs`."""
    res = []
    for f in sorted(chemins.plannings.glob("*.json")):
        try:
            p = json.loads(f.read_text(encoding="utf-8"))
            date.fromisoformat(p["lundi"])
            if not isinstance(p.get("jours"), list):
                raise ValueError
            res.append(p)
        except (OSError, ValueError, KeyError, TypeError):
            if erreurs is not None:
                erreurs.append(f.name)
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

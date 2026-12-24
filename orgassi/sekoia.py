"""Export du planning et des disponibilités pour Sekoia.

Format JSON (version 1), pensé pour être lu par un playbook / module Sekoia :

{
  "format": "orgassi-planning", "version": 1, "genere_le": "...",
  "fuseau": "Europe/Paris", "horaires": {"debut": "07:00", "fin": "19:00"},
  "periode": {"du": "AAAA-MM-JJ", "au": "AAAA-MM-JJ"},
  "equipe": [{"nom", "email", "sekoia_id"}],          ← membres actifs
  "jours": [{
     "date": "AAAA-MM-JJ", "statut": "planifie" | "non_planifie" | "ferie",
     "ferie": null | "Noël",
     "creneau": {"debut": "AAAA-MM-JJT07:00:00+01:00", "fin": "…T19:00:00+01:00"},  ← évènements Outlook
     "soc": null | {"nom", "email", "sekoia_id"},     ← destinataire des alertes + cases
     "bal": null | {"nom", "email", "sekoia_id"},
     "a_repourvoir": [] | ["soc", "bal"],               ← prévu(e) mais devenu(e) indisponible
     "disponibles": [{"nom", "email", "sekoia_id"}],    ← repli si le SOC du jour manque
     "absents": [{"nom"}]                               ← sans motif (minimisation RGPD)
  }]
}

Seuls les jours ouvrés (lundi → vendredi) sont exportés.

« Qui est de service maintenant ? » (format orgassi-maintenant, version 1), pour un playbook
déclenché à chaque alerte, via le local runner :

{
  "format": "orgassi-maintenant", "version": 1, "instant": "…", "fuseau": "Europe/Paris",
  "en_service": true | false,
  "raison": null | "week-end" | "ferie" | "hors_horaires" | "non_planifie" | "soc_indisponible"
            | "pas_de_soc",
  "soc": null | {"nom", "email", "sekoia_id"},     ← renseigné seulement si en_service
  "bal": null | {"nom", "email", "sekoia_id"},
  "jour": null | { …jour au format ci-dessus… }     ← pour un repli éventuel (disponibles)
}
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import stockage
from .config import ROLES, Chemins, charger_equipe, charger_reglages
from .diffusion import periode as periode_diffusion
from .export import neutraliser
from .jours_feries import ferie as nom_ferie
from .service import contexte


def _creneau(j: date, reglages) -> tuple[datetime, datetime]:
    tz = ZoneInfo(reglages.fuseau)
    return (datetime.combine(j, time.fromisoformat(reglages.heure_debut), tz),
            datetime.combine(j, time.fromisoformat(reglages.heure_fin), tz))


def construire(chemins: Chemins, du: date, au: date) -> dict:
    reglages = charger_reglages(chemins)
    membres = charger_equipe(chemins)
    fiche = {m.nom: {"nom": m.nom, "email": m.email or None, "sekoia_id": m.sekoia_id or None}
             for m in membres}
    semaines: dict[date, tuple] = {}

    jours = []
    j = du
    while j <= au:
        if j.weekday() < 5:
            lundi = stockage.lundi_de(j)
            if lundi not in semaines:
                semaines[lundi] = (stockage.charger(chemins, lundi), contexte(chemins, lundi))
            p, ctx = semaines[lundi]
            jd = next((d for d in (p or {}).get("jours", []) if d["date"] == j.isoformat()), None)
            fer = nom_ferie(j, reglages.feries_ignores, reglages.feries_supplementaires)
            # Disponibilité : même règle que le planificateur. Aucun motif n'est exposé (minimisation).
            dispo = ctx.disponibles(j)
            absents = [{"nom": n} for n in ctx.actifs if n not in dispo]
            prevus = {r: (jd or {}).get(r) for r in ROLES}
            # Une personne prévue mais devenue indisponible (absence importée après coup, membre
            # désactivé…) n'est jamais exposée : le créneau est signalé « à repourvoir ».
            tenus = {r: n if n in dispo else None for r, n in prevus.items()}
            jours.append({
                "date": j.isoformat(),
                "statut": "ferie" if fer else ("planifie" if jd and any(prevus.values()) else "non_planifie"),
                "ferie": fer,
                "creneau": None if fer else dict(zip(("debut", "fin"), (
                    h.isoformat(timespec="seconds") for h in _creneau(j, reglages)))),
                "soc": fiche.get(tenus["SOC"]) if tenus["SOC"] and not fer else None,
                "bal": fiche.get(tenus["BAL"]) if tenus["BAL"] and not fer else None,
                "a_repourvoir": [] if fer else [r.lower() for r in ROLES if prevus[r] and not tenus[r]],
                "disponibles": [] if fer else [fiche[n] for n in dispo],
                "absents": absents,
            })
        j += timedelta(days=1)

    return {
        "format": "orgassi-planning",
        "version": 1,
        "genere_le": datetime.now().astimezone().isoformat(timespec="seconds"),
        "fuseau": reglages.fuseau,
        "horaires": {"debut": reglages.heure_debut, "fin": reglages.heure_fin},
        "periode": {"du": du.isoformat(), "au": au.isoformat()},
        "equipe": [fiche[m.nom] for m in membres if m.actif],
        "jours": jours,
    }


def maintenant(chemins: Chemins, instant: datetime | None = None) -> dict:
    """Personnes de service à un instant donné (par défaut : maintenant)."""
    reglages = charger_reglages(chemins)
    t = (instant or datetime.now(ZoneInfo(reglages.fuseau))).astimezone(ZoneInfo(reglages.fuseau))
    jours = construire(chemins, t.date(), t.date())["jours"]
    jour = jours[0] if jours else None
    debut, fin = _creneau(t.date(), reglages)
    res = {"format": "orgassi-maintenant", "version": 1, "instant": t.isoformat(timespec="seconds"),
           "fuseau": reglages.fuseau, "en_service": False, "raison": None, "soc": None, "bal": None,
           "jour": jour}
    if not jour:
        res["raison"] = "week-end"
    elif jour["statut"] == "ferie":
        res["raison"] = "ferie"
    elif not debut <= t < fin:
        res["raison"] = "hors_horaires"
    elif jour["statut"] == "non_planifie":
        res["raison"] = "non_planifie"
    elif "soc" in jour["a_repourvoir"]:
        res["raison"] = "soc_indisponible"
    elif not jour["soc"]:
        res["raison"] = "pas_de_soc"
    else:
        res.update(en_service=True, soc=jour["soc"], bal=jour["bal"])
    return res


def bornes(lundi: date, portee: str) -> tuple[date, date, str]:
    """(du, au, suffixe de nom de fichier) pour une semaine ou un mois."""
    if portee == "mois":
        _, _, du, au = periode_diffusion(lundi, "mois")
        return du, au, f"{du:%Y-%m}"
    return lundi, lundi + timedelta(days=4), stockage.id_semaine(lundi)


def en_json(export: dict) -> bytes:
    return json.dumps(export, ensure_ascii=False, indent=2).encode("utf-8")


def en_csv(export: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["date", "statut", "role", "nom", "email", "sekoia_id", "absents"])
    for j in export["jours"]:
        absents = neutraliser(", ".join(a["nom"] for a in j["absents"]))
        if j["statut"] == "ferie":
            w.writerow([j["date"], "ferie", "", "", "", "", j["ferie"]])
            continue
        for role in ("soc", "bal"):
            p = j[role] or {}
            w.writerow([j["date"], j["statut"], role.upper(), neutraliser(p.get("nom") or ""),
                        neutraliser(p.get("email") or ""), p.get("sekoia_id") or "", absents])
    return buf.getvalue().encode("utf-8-sig")


def manques(export: dict) -> list[str]:
    """Points qui empêcheraient Sekoia d'attribuer correctement."""
    res = []
    sans_id = sorted({j["soc"]["nom"] for j in export["jours"] if j["soc"] and not j["soc"]["sekoia_id"]})
    if sans_id:
        res.append("Identifiant Sekoia manquant pour : " + ", ".join(sans_id))
    non_plan = [j["date"] for j in export["jours"] if j["statut"] == "non_planifie"]
    if non_plan:
        res.append(f"{len(non_plan)} jour(s) ouvré(s) sans planning")
    a_rep = [j["date"] for j in export["jours"] if j["a_repourvoir"]]
    if a_rep:
        res.append("Personne prévue mais absente le " + ", ".join(
            date.fromisoformat(d).strftime("%d/%m") for d in a_rep) + " : à remplacer (⚡ ou Compléter)")
    sans_soc = [j["date"] for j in export["jours"]
                if j["statut"] == "planifie" and not j["soc"] and "soc" not in j["a_repourvoir"]]
    if sans_soc:
        res.append("Pas de SOC le " + ", ".join(date.fromisoformat(d).strftime("%d/%m") for d in sans_soc))
    return res

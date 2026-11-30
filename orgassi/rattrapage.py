"""Indisponibilité soudaine : marquer quelqu'un absent et le remplacer sur ses créneaux.

Seuls les créneaux de la personne indisponible changent ; le reste du planning
est conservé. Le remplaçant est proposé par l'algorithme (équité + charge de la
semaine) et peut être changé avant validation. L'équité sur la durée se rattrape
d'elle-même : l'historique compte les créneaux réellement tenus.
"""
from __future__ import annotations

import copy
from collections import Counter
from datetime import date, timedelta

from . import stockage
from .config import JOURS, ROLES, Absence, Chemins, charger_absences, sauver_absences
from .diffusion import envoyer_changement, marquer_diffuse
from .planificateur import generer
from .service import contexte


def _jours(du: date, au: date):
    j = du
    while j <= au:
        yield j
        j += timedelta(days=1)


def _lundis(du: date, au: date) -> list[date]:
    res, l = [], stockage.lundi_de(du)
    while l <= au:
        res.append(l)
        l += timedelta(weeks=1)
    return res


def _libelle(d: date) -> str:
    return f"{JOURS[d.weekday()]} {d:%d/%m}"


def periode_txt(du: date, au: date) -> str:
    return f"le {_libelle(du)}" if du == au else f"du {_libelle(du)} au {_libelle(au)}"


def apercu(chemins: Chemins, nom: str, du: date, au: date, motif: str) -> dict:
    if au < du:
        raise ValueError("La date de fin précède la date de début.")
    remplacements, sans_planning = [], []
    for lundi in _lundis(du, au):
        planning = stockage.charger(chemins, lundi)
        if planning is None:
            sans_planning.append(stockage.id_semaine(lundi))
            continue
        ctx = contexte(chemins, lundi)
        if nom not in ctx.actifs:
            raise ValueError(f"{nom} n'est pas un membre actif de l'équipe.")
        ctx.absences.append(Absence(nom, du, au, motif))
        copie = copy.deepcopy(planning)
        a_remplacer = []
        for j in copie["jours"]:
            d = date.fromisoformat(j["date"])
            if du <= d <= au:
                for r in ROLES:
                    if j.get(r) == nom:
                        j[r] = None
                        a_remplacer.append((j["date"], r))
        if not a_remplacer:
            continue
        propose = generer(ctx, ancien=copie, completer=True)
        par_jour = {j["date"]: j for j in propose["jours"]}
        charge = Counter(n for j in propose["jours"] for n in (j.get("SOC"), j.get("BAL")) if n)
        for iso, r in a_remplacer:
            d = date.fromisoformat(iso)
            autre = par_jour[iso].get("BAL" if r == "SOC" else "SOC")
            options = [n for n in ctx.disponibles(d) if n != autre]
            remplacements.append({
                "date": iso, "jour": _libelle(d).capitalize(), "role": r,
                "propose": par_jour[iso].get(r),
                "options": [{"nom": n, "charge": charge[n] - (1 if par_jour[iso].get(r) == n else 0)}
                            for n in sorted(options, key=lambda n: (charge[n], n))],
            })
    return {"nom": nom, "periode": periode_txt(du, au), "remplacements": remplacements,
            "sans_planning": sans_planning}


def appliquer(chemins: Chemins, nom: str, du: date, au: date, motif: str,
              choix: dict[str, str | None], prevenir: bool, destinataires: list[str]) -> dict:
    """`choix` : {"AAAA-MM-JJ|SOC": remplaçant ou None}."""
    absences = charger_absences(chemins)
    absences.append(Absence(nom, du, au, motif or "Imprévu"))
    sauver_absences(chemins, absences)

    lignes_mail, nb, semaines_diffusees = [], 0, []
    for lundi in _lundis(du, au):
        planning = stockage.charger(chemins, lundi)
        if planning is None:
            continue
        ctx = contexte(chemins, lundi)  # contient désormais l'absence
        cles = []
        for j in planning["jours"]:
            d = date.fromisoformat(j["date"])
            if not (du <= d <= au):
                continue
            for r in ROLES:
                if j.get(r) != nom:
                    continue
                cle = f"{j['date']}|{r}"
                rempl = choix.get(cle) or None
                autre = "BAL" if r == "SOC" else "SOC"
                if rempl and (rempl not in ctx.disponibles(d) or j.get(autre) == rempl):
                    raise ValueError(f"{rempl} ne peut pas prendre le {r} du {_libelle(d)}.")
                j[r] = rempl
                cles.append(cle)
                nb += 1
                lignes_mail.append(f"• {_libelle(d).capitalize()} – {r} : {rempl or '⚠ non remplacé'}")
        if cles and planning.get("diffuse") and prevenir:
            marquer_diffuse(planning, cles)
            semaines_diffusees.append(planning["semaine"])
        stockage.sauver(chemins, planning)

    msg = f"{nom} indisponible {periode_txt(du, au)}"
    msg += f" — {nb} créneau(x) réattribué(s)" if nb else " — aucun créneau à remplacer"
    envoi = None
    if prevenir and nb:
        if not destinataires:
            envoi = "mail non envoyé : aucun destinataire"
        else:
            sujet = f"Changement SOC / BAL – {nom} indisponible {periode_txt(du, au)}"
            lignes = [f"{nom} est indisponible ({motif or 'imprévu'}) {periode_txt(du, au)}.",
                      "Remplacements :"] + lignes_mail
            envoi = "équipe prévenue (" + envoyer_changement(chemins, sujet, lignes, destinataires) + ")"
    return {"message": msg + (f" ; {envoi}" if envoi else ""), "nb": nb}

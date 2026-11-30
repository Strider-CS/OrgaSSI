"""Opérations de haut niveau, partagées par l'interface web et la ligne de commande."""
from __future__ import annotations

from datetime import date, timedelta

from . import stockage
from .config import (JOURS, ROLES, Absence, Chemins, charger_absences, charger_equipe,
                     charger_reglages, sauver_absences)
from .planificateur import Contexte, generer, squelette, verifier


def contexte(chemins: Chemins, lundi: date) -> Contexte:
    reglages = charger_reglages(chemins)
    return Contexte(
        lundi=lundi,
        membres=charger_equipe(chemins),
        absences=charger_absences(chemins),
        reglages=reglages,
        historique=stockage.compteurs_historique(chemins, lundi, reglages.semaines_historique),
    )


def generer_semaine(chemins: Chemins, lundi: date, completer: bool = False) -> tuple[dict, list[dict]]:
    ctx = contexte(chemins, lundi)
    planning = generer(ctx, ancien=stockage.charger(chemins, lundi), completer=completer)
    stockage.sauver(chemins, planning)
    return planning, verifier(planning, ctx)


def _libelle(j: date) -> str:
    return f"{JOURS[j.weekday()]} {j:%d/%m}"


def modifier_cellule(chemins: Chemins, lundi: date, nom: str, jour: date, action: str,
                     motif: str = "", jusquau: date | None = None) -> str:
    """Action sur une case (personne × jour) de la grille. Retourne un message lisible.

    action : SOC | BAL | LIBRE | ABSENT | PRESENT (retire ce jour de l'absence)
             | PRESENT_TOUT (supprime toute la période d'absence)
    """
    ctx = contexte(chemins, lundi)
    existant = stockage.charger(chemins, lundi)
    planning = existant or squelette(ctx)
    jd = next((d for d in planning["jours"] if d["date"] == jour.isoformat()), None)
    modifie_planning = False

    if action in ROLES:
        if jd is None or jd.get("ferie"):
            raise ValueError("Ce jour n'est pas attribuable.")
        if ctx.raison_indispo(nom, jour):
            raise ValueError(f"{nom} est indisponible ce jour-là ({ctx.raison_indispo(nom, jour)}).")
        autre = "BAL" if action == "SOC" else "SOC"
        ancien = jd.get(action)
        if jd.get(autre) == nom:
            jd[autre] = None
        jd[action] = nom
        modifie_planning = True
        msg = f"{nom} est {action} {_libelle(jour)}"
        if ancien and ancien != nom:
            msg += f" (à la place de {ancien})"

    elif action == "LIBRE":
        if jd:
            for r in ROLES:
                if jd.get(r) == nom:
                    jd[r] = None
                    modifie_planning = True
        msg = f"{nom} est libre {_libelle(jour)}"

    elif action == "ABSENT":
        fin = max(jusquau or jour, jour)
        absences = charger_absences(chemins)
        absences.append(Absence(nom, jour, fin, motif or "Congés"))
        sauver_absences(chemins, absences)
        liberes = 0
        for d in planning["jours"]:
            if jour.isoformat() <= d["date"] <= fin.isoformat():
                for r in ROLES:
                    if d.get(r) == nom:
                        d[r] = None
                        liberes += 1
        modifie_planning = liberes > 0
        periode = _libelle(jour) if fin == jour else f"du {jour:%d/%m} au {fin:%d/%m}"
        msg = f"{nom} absent(e) {periode}"
        if liberes:
            msg += f" — {liberes} créneau(x) à repourvoir"

    elif action in ("PRESENT", "PRESENT_TOUT"):
        nouvelles = []
        for a in charger_absences(chemins):
            if a.nom != nom or not a.couvre(jour):
                nouvelles.append(a)
            elif action == "PRESENT":
                if a.du < jour:
                    nouvelles.append(Absence(a.nom, a.du, jour - timedelta(days=1), a.motif, a.source))
                if jour < a.au:
                    nouvelles.append(Absence(a.nom, jour + timedelta(days=1), a.au, a.motif, a.source))
        sauver_absences(chemins, nouvelles)
        msg = (f"{nom} disponible {_libelle(jour)}" if action == "PRESENT"
               else f"Absence de {nom} supprimée")
    else:
        raise ValueError(f"Action inconnue : {action}")

    if modifie_planning:
        stockage.sauver(chemins, planning)
    return msg

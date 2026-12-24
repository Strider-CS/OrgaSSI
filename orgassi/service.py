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


DUREE_MAX_JOURS = 93  # bornes des périodes saisies (absence, indisponibilité soudaine)


def verifier_periode(du: date, au: date) -> None:
    if au < du:
        raise ValueError("La date de fin précède la date de début.")
    if (au - du).days > DUREE_MAX_JOURS:
        raise ValueError(f"Période trop longue ({DUREE_MAX_JOURS} jours maximum).")


def verifier_membre(ctx: Contexte, nom: str) -> None:
    if nom not in ctx.actifs:
        raise ValueError(f"« {nom} » n'est pas un membre actif de l'équipe.")


def liberer_indisponibles(chemins: Chemins, du: date, au: date) -> list[str]:
    """Libère, dans les plannings existants, les créneaux tenus par une personne devenue
    indisponible (absence importée après coup, membre désactivé). Retourne les créneaux libérés."""
    liberes = []
    lundi = stockage.lundi_de(du)
    while lundi <= au:
        planning = stockage.charger(chemins, lundi)
        if planning:
            ctx = contexte(chemins, lundi)
            modifie = False
            for jd in planning["jours"]:
                j = date.fromisoformat(jd["date"])
                if not (du <= j <= au):
                    continue
                dispo = ctx.disponibles(j)
                for r in ROLES:
                    if jd.get(r) and jd[r] not in dispo:
                        liberes.append(f"{_libelle(j).capitalize()} – {r} : {jd[r]}")
                        jd[r] = None
                        modifie = True
            if modifie:
                stockage.sauver(chemins, planning)
        lundi += timedelta(weeks=1)
    return liberes


def renommer_membre(chemins: Chemins, ancien: str, nouveau: str) -> int:
    """Propage un renommage dans les plannings (y compris le suivi de diffusion) et les absences,
    pour ne perdre ni l'historique d'équité ni les absences. Retourne le nombre de fichiers modifiés."""
    nb = 0
    for p in stockage.lister(chemins):
        modifie = False
        for jd in p["jours"]:
            for r in ROLES:
                if jd.get(r) == ancien:
                    jd[r], modifie = nouveau, True
        snap = (p.get("diffuse") or {}).get("affectations") or {}
        for cle, n in snap.items():
            if n == ancien:
                snap[cle], modifie = nouveau, True
        if modifie:
            stockage.sauver(chemins, p)
            nb += 1
    absences = charger_absences(chemins)
    if any(a.nom == ancien for a in absences):
        for a in absences:
            if a.nom == ancien:
                a.nom = nouveau
        sauver_absences(chemins, absences)
        nb += 1
    return nb


def modifier_cellule(chemins: Chemins, lundi: date, nom: str, jour: date, action: str,
                     motif: str = "", jusquau: date | None = None) -> str:
    """Action sur une case (personne × jour) de la grille. Retourne un message lisible.

    action : SOC | BAL | LIBRE | ABSENT | PRESENT (retire ce jour de l'absence)
             | PRESENT_TOUT (supprime toute la période d'absence)
    """
    ctx = contexte(chemins, lundi)
    if action in (*ROLES, "ABSENT"):
        verifier_membre(ctx, nom)
    if action == "ABSENT" and jusquau:
        verifier_periode(jour, max(jusquau, jour))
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
        quitte = jd.get(autre) == nom
        if quitte:
            jd[autre] = None
        jd[action] = nom
        modifie_planning = True
        msg = f"{nom} est {action} {_libelle(jour)}"
        if ancien and ancien != nom:
            msg += f" (à la place de {ancien})"
        if quitte:
            msg += f" ; n'est plus {autre}"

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

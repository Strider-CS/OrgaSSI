"""Génération et vérification du planning SOC / BAL d'une semaine.

Principe : on minimise un coût qui pénalise, par ordre d'importance,
  1. le dépassement du max de créneaux par semaine (règle « pas plus de 2 ») ;
  2. une répartition déséquilibrée dans la semaine ;
  3. l'écart d'équité cumulée SOC et BAL sur l'historique ;
  4. le non-respect des préférences (souhaits, jamais bloquants).
Recherche : construction gloutonne + amélioration locale, avec plusieurs
départs aléatoires (graine = n° de semaine, donc résultat reproductible).
"""
from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .config import JOURS, ROLES, Absence, Membre, Reglages
from .jours_feries import ferie
from .stockage import id_semaine

# Poids du coût
P_DEPASSEMENT = 1000.0
P_CHARGE_SEMAINE = 10.0
P_ROLE_SEMAINE = 2.0
P_EQUITE = 1.0
P_PREFERENCE = 3.0

NB_DEPARTS = 30


@dataclass
class Contexte:
    lundi: date
    membres: list[Membre]
    absences: list[Absence]
    reglages: Reglages
    historique: dict[str, Counter]

    @property
    def actifs(self) -> list[str]:
        return [m.nom for m in self.membres if m.actif]

    def jours_semaine(self) -> list[date]:
        return [self.lundi + timedelta(days=i) for i in range(5)]

    def ferie(self, jour: date) -> str | None:
        return ferie(jour, self.reglages.feries_ignores, self.reglages.feries_supplementaires)

    def raison_indispo(self, nom: str, jour: date) -> str | None:
        for a in self.absences:
            if a.nom == nom and a.couvre(jour):
                return a.motif or "Absent"
        m = next((m for m in self.membres if m.nom == nom), None)
        if m and JOURS[jour.weekday()] in m.jours_off:
            return "Jour non travaillé"
        return None

    def disponibles(self, jour: date) -> list[str]:
        return [n for n in self.actifs if self.raison_indispo(n, jour) is None]


# --------------------------------------------------------------------------- #
# Coût
# --------------------------------------------------------------------------- #
def _cout(aff: dict[tuple[date, str], str | None], ctx: Contexte) -> float:
    charge = Counter(p for p in aff.values() if p)
    par_role = {r: Counter(p for (_, rr), p in aff.items() if rr == r and p) for r in ROLES}
    prefs = {m.nom: m.preferences for m in ctx.membres}
    maxi = ctx.reglages.max_creneaux_semaine

    c = 0.0
    for nom in ctx.actifs:
        n = charge[nom]
        c += P_CHARGE_SEMAINE * n * n + P_DEPASSEMENT * max(0, n - maxi)
        for r in ROLES:
            k = par_role[r][nom]
            c += P_ROLE_SEMAINE * k * k
            c += P_EQUITE * (ctx.historique[r][nom] + k) ** 2
    for (jour, role), nom in aff.items():
        if not nom:
            continue
        for p in prefs.get(nom, []):
            if p.concerne(role, jour):
                c += -P_PREFERENCE if p.type == "prefere" else P_PREFERENCE
    return c


def _candidats(aff, jour, role, dispo) -> list[str]:
    autre = aff.get((jour, "BAL" if role == "SOC" else "SOC"))
    return [n for n in dispo[jour] if n != autre]


def _optimiser(slots, fixes, dispo, ctx: Contexte, rng: random.Random):
    # 1. Construction gloutonne dans un ordre aléatoire
    aff = dict(fixes)
    ordre = slots[:]
    rng.shuffle(ordre)
    for s in ordre:
        aff[s] = None
    for s in ordre:
        cands = _candidats(aff, *s, dispo)
        rng.shuffle(cands)
        meilleur, meilleur_cout = None, float("inf")
        for n in cands:
            aff[s] = n
            cc = _cout(aff, ctx)
            if cc < meilleur_cout:
                meilleur, meilleur_cout = n, cc
        aff[s] = meilleur

    # 2. Amélioration locale : réaffectation d'un créneau, puis échange de deux créneaux
    cout = _cout(aff, ctx)
    ameliore = True
    while ameliore:
        ameliore = False
        for s in slots:
            actuel = aff[s]
            for n in _candidats(aff, *s, dispo):
                if n == actuel:
                    continue
                aff[s] = n
                cc = _cout(aff, ctx)
                if cc < cout - 1e-9:
                    cout, actuel, ameliore = cc, n, True
                else:
                    aff[s] = actuel
        for i, a in enumerate(slots):
            for b in slots[i + 1:]:
                pa, pb = aff[a], aff[b]
                if pa == pb:
                    continue
                aff[a], aff[b] = pb, pa
                valide = all(
                    aff[s] is None or (aff[s] in dispo[s[0]] and aff[s] != aff.get((s[0], "BAL" if s[1] == "SOC" else "SOC")))
                    for s in (a, b)
                )
                cc = _cout(aff, ctx) if valide else float("inf")
                if cc < cout - 1e-9:
                    cout, ameliore = cc, True
                else:
                    aff[a], aff[b] = pa, pb
    return aff, cout


def squelette(ctx: Contexte, ancien: dict | None = None) -> dict:
    """Planning vide de la semaine (conserve le suivi d'envoi de `ancien`)."""
    suivi = {"diffuse": ancien["diffuse"]} if ancien and ancien.get("diffuse") else {}
    return {**suivi,
        "semaine": id_semaine(ctx.lundi),
        "lundi": ctx.lundi.isoformat(),
        "statut": (ancien or {}).get("statut", "brouillon"),
        "genere_le": datetime.now().isoformat(timespec="seconds"),
        "jours": [{"date": j.isoformat(), "ferie": ctx.ferie(j), "SOC": None, "BAL": None}
                  for j in ctx.jours_semaine()],
        "invitations": (ancien or {}).get("invitations", {}),
        "recap_envoye": (ancien or {}).get("recap_envoye", False),
    }


def generer(ctx: Contexte, ancien: dict | None = None, completer: bool = False) -> dict:
    """Construit le planning de la semaine.

    `ancien` : planning existant (on conserve son suivi d'envoi).
    `completer` : garde les attributions valides de `ancien` et ne remplit que les cases vides.
    """
    jours = ctx.jours_semaine()
    dispo = {j: ctx.disponibles(j) for j in jours}
    garder = {}
    if completer and ancien:
        for jd in ancien["jours"]:
            j = date.fromisoformat(jd["date"])
            for r in ROLES:
                if jd.get(r) in dispo.get(j, []) and not ctx.ferie(j):
                    garder[(j, r)] = jd[r]
    slots, fixes = [], {}
    for j in jours:
        if ctx.ferie(j):
            continue
        if len(dispo[j]) >= 2:
            if garder.get((j, "SOC")) and garder.get((j, "SOC")) == garder.get((j, "BAL")):
                garder.pop((j, "BAL"))
            for r in ROLES:
                if (j, r) in garder:
                    fixes[(j, r)] = garder[(j, r)]
                else:
                    slots.append((j, r))
        else:  # Pas assez de monde : priorité au SOC
            # la personne la moins sollicitée sur l'historique (indépendant de l'ordre du fichier)
            fixes[(j, "SOC")] = min(dispo[j], key=lambda n: (ctx.historique["SOC"][n], n)) if dispo[j] else None
            fixes[(j, "BAL")] = None

    graine = int(ctx.lundi.strftime("%G%V"))
    meilleur, meilleur_cout = dict(fixes), float("inf")
    if slots:
        for k in range(NB_DEPARTS):
            aff, cout = _optimiser(slots, fixes, dispo, ctx, random.Random(graine * 100 + k))
            if cout < meilleur_cout:
                meilleur, meilleur_cout = aff, cout

    planning = squelette(ctx, ancien)
    for jd in planning["jours"]:
        j = date.fromisoformat(jd["date"])
        jd["SOC"], jd["BAL"] = meilleur.get((j, "SOC")), meilleur.get((j, "BAL"))
    return planning


# --------------------------------------------------------------------------- #
# Vérification (après génération ou correction manuelle)
# --------------------------------------------------------------------------- #
def verifier(planning: dict, ctx: Contexte) -> list[dict]:
    """Liste d'alertes {niveau: 'erreur'|'attention', message}."""
    alertes = []

    def ajout(niveau, msg):
        alertes.append({"niveau": niveau, "message": msg})

    charge = Counter()
    for j in planning["jours"]:
        jour = date.fromisoformat(j["date"])
        libelle = f"{JOURS[jour.weekday()].capitalize()} {jour:%d/%m}"
        if j.get("ferie"):
            if j.get("SOC") or j.get("BAL"):
                ajout("attention", f"{libelle} est férié ({j['ferie']}) mais a une attribution.")
            continue
        nb_dispo = len(ctx.disponibles(jour))
        if nb_dispo < 2:
            ajout("erreur", f"{libelle} : seulement {nb_dispo} personne(s) disponible(s), "
                            f"impossible de couvrir SOC et BAL.")
        for r in ROLES:
            nom = j.get(r)
            if not nom:
                if nb_dispo >= 2:  # sinon déjà signalé ci-dessus
                    ajout("erreur", f"{libelle} : aucun {r} attribué.")
                continue
            charge[nom] += 1
            if nom not in ctx.actifs:
                ajout("erreur", f"{libelle} : {nom} n'est pas un membre actif de l'équipe.")
            raison = ctx.raison_indispo(nom, jour)
            if raison:
                ajout("erreur", f"{libelle} : {nom} est attribué(e) en {r} mais indisponible ({raison}).")
        if j.get("SOC") and j.get("SOC") == j.get("BAL"):
            ajout("erreur", f"{libelle} : {j['SOC']} est à la fois SOC et BAL.")

    maxi = ctx.reglages.max_creneaux_semaine
    for nom, n in sorted(charge.items()):
        if n > maxi:
            ajout("attention", f"{nom} a {n} créneaux cette semaine (max conseillé : {maxi}).")
    return alertes


def charges_semaine(planning: dict) -> dict[str, Counter]:
    res = {r: Counter() for r in ROLES}
    for j in planning["jours"]:
        for r in ROLES:
            if j.get(r):
                res[r][j[r]] += 1
    return res

"""Mail d'organisation envoyé à l'équipe (semaine ou mois) et suivi de ce qui a été diffusé.

Chaque planning garde une photo de ses attributions au moment du dernier mail
(`planning["diffuse"]`). On en déduit son statut (brouillon / envoyé / modifié
depuis l'envoi) et la liste des changements à signaler dans un mail de mise à jour.
"""
from __future__ import annotations

import html
from datetime import date, datetime, timedelta

import yaml

from . import stockage
from .verrou import verrou_donnees
from .config import JOURS, ROLES, Chemins, charger_equipe, charger_reglages, ecrire_atomique
from .notification import _nouveau_message, messagerie

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]


# --------------------------------------------------------------------------- #
# Suivi de diffusion
# --------------------------------------------------------------------------- #
def affectations(planning: dict) -> dict[str, str | None]:
    return {f"{j['date']}|{r}": j.get(r) for j in planning["jours"] if not j.get("ferie") for r in ROLES}


def libelle_jour(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{JOURS[d.weekday()]} {d:%d/%m}"


def changements(planning: dict | None) -> list[str]:
    snap = ((planning or {}).get("diffuse") or {}).get("affectations")
    if snap is None:
        return []
    res = []
    for cle, nom in affectations(planning).items():
        ancien = snap.get(cle)
        if ancien != nom:
            jour, role = cle.split("|")
            res.append(f"{libelle_jour(jour).capitalize()} – {role} : {ancien or '—'} → {nom or '—'}")
    return res


def statut(planning: dict | None) -> str:
    if planning is None:
        return "aucun"
    if not planning.get("diffuse"):
        return "brouillon"
    return "modifie" if changements(planning) else "envoye"


def marquer_diffuse(planning: dict, cles: list[str] | None = None) -> None:
    """Photographie les attributions comme « connues de l'équipe » (toutes, ou seulement `cles`)."""
    actuel = affectations(planning)
    diff = planning.setdefault("diffuse", {"affectations": {}})
    if cles is None:
        diff["affectations"] = actuel
    else:
        for c in cles:
            diff["affectations"][c] = actuel.get(c)
    diff["le"] = datetime.now().isoformat(timespec="seconds")
    planning["statut"] = "envoye"


# --------------------------------------------------------------------------- #
# Destinataires
# --------------------------------------------------------------------------- #
def _fichier_dest(chemins: Chemins):
    return chemins.donnees / "diffusion.yaml"


def destinataires_par_defaut(chemins: Chemins) -> list[str]:
    f = _fichier_dest(chemins)
    if f.exists():
        d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        if d.get("destinataires"):
            return list(d["destinataires"])
    cfg = charger_reglages(chemins).messagerie
    if cfg.get("liste_diffusion"):
        return list(cfg["liste_diffusion"])
    return [m.email for m in charger_equipe(chemins) if m.actif and m.email]


def memoriser_destinataires(chemins: Chemins, dest: list[str]) -> None:
    ecrire_atomique(_fichier_dest(chemins), yaml.safe_dump({"destinataires": dest}, allow_unicode=True))


def analyser_destinataires(texte: str | list) -> list[str]:
    if isinstance(texte, list):
        brut = texte
    else:
        brut = texte.replace(";", ",").replace("\n", ",").split(",")
    return [a.strip() for a in brut if a.strip() and "@" in a]


# --------------------------------------------------------------------------- #
# Construction du mail d'organisation
# --------------------------------------------------------------------------- #
def periode(lundi: date, portee: str) -> tuple[str, list[date], date, date]:
    """(titre, lundis concernés, premier jour, dernier jour)."""
    if portee == "mois":
        ref = lundi + timedelta(days=3)  # le jeudi fixe le mois de la semaine (ISO)
        debut = ref.replace(day=1)
        fin = (debut.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        lundis, l = [], stockage.lundi_de(debut)
        while l <= fin:
            if any(debut <= l + timedelta(days=k) <= fin for k in range(5)):
                lundis.append(l)
            l += timedelta(weeks=1)
        return f"{MOIS[ref.month - 1]} {ref.year}", lundis, debut, fin
    num = int(stockage.id_semaine(lundi)[-2:])
    fin = lundi + timedelta(days=4)
    return f"semaine {num} ({lundi:%d/%m} → {fin:%d/%m})", [lundi], lundi, fin


STYLE_TD = "padding:5px 12px;border-bottom:1px solid #e2e6ec"


def construire(chemins: Chemins, lundi: date, portee: str) -> dict:
    titre, lundis, debut, fin = periode(lundi, portee)
    plannings = {l: stockage.charger(chemins, l) for l in lundis}
    mise_a_jour = any(p and p.get("diffuse") for p in plannings.values())
    chg = [c for p in plannings.values() for c in changements(p)]

    lignes_txt, lignes_html = [], []
    for l in lundis:
        p = plannings[l]
        num = int(stockage.id_semaine(l)[-2:])
        if len(lundis) > 1:
            lignes_txt.append(f"\nSemaine {num}")
            lignes_html.append(f"<tr><td colspan='3' style='padding:10px 12px 4px;font-weight:700;"
                               f"color:#1f3a5f;border-bottom:2px solid #1f3a5f'>Semaine {num}</td></tr>")
        if p is None:
            lignes_txt.append("  Pas encore planifiée")
            lignes_html.append(f"<tr><td colspan='3' style='{STYLE_TD};color:#6a7384'>"
                               "Pas encore planifiée</td></tr>")
            continue
        snap = (p.get("diffuse") or {}).get("affectations", {})
        for j in p["jours"]:
            d = date.fromisoformat(j["date"])
            if not (debut <= d <= fin):
                continue
            jour = libelle_jour(j["date"]).capitalize()
            if j.get("ferie"):
                lignes_txt.append(f"  {jour:<16} Férié ({j['ferie']})")
                lignes_html.append(f"<tr><td style='{STYLE_TD}'>{jour}</td><td colspan='2' "
                                   f"style='{STYLE_TD};color:#6a7384'>Férié ({html.escape(j['ferie'])})</td></tr>")
                continue
            cellules = []
            for r in ROLES:
                nom = j.get(r)
                modifie = mise_a_jour and snap and snap.get(f"{j['date']}|{r}") != nom
                txt = nom or "⚠ non attribué"
                fond = "background:#fff4d6;" if modifie else ""
                gras = "font-weight:700;" if r == "SOC" else ""
                rouge = "color:#b91c1c;" if not nom else ""
                cellules.append(f"<td style='{STYLE_TD};{fond}{gras}{rouge}'>{html.escape(txt)}"
                                f"{' ✎' if modifie else ''}</td>")
            lignes_txt.append(f"  {jour:<16} SOC : {j.get('SOC') or '⚠ non attribué':<22} "
                              f"BAL : {j.get('BAL') or '⚠ non attribué'}")
            lignes_html.append(f"<tr><td style='{STYLE_TD}'>{jour}</td>{''.join(cellules)}</tr>")

    sujet = f"{'[Mise à jour] ' if mise_a_jour else ''}Organisation SOC / BAL – {titre}"
    intro = "Mise à jour de l'organisation" if mise_a_jour else "Voici l'organisation"
    texte = (f"Bonjour à tous,\n\n{intro} SOC / BAL pour {titre} :\n" + "\n".join(lignes_txt)
             + (("\n\nChangements depuis le dernier envoi :\n" + "\n".join(f"- {c}" for c in chg)) if chg else "")
             + "\n\n-- OrgaSSI")
    corps = (
        "<div style='font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1b2230'>"
        f"<p>Bonjour à tous,</p><p>{intro} <b>SOC / BAL</b> pour <b>{html.escape(titre)}</b> :</p>"
        "<table style='border-collapse:collapse;min-width:460px'>"
        "<tr style='background:#1f3a5f;color:#fff'><th style='padding:6px 12px;text-align:left'>Jour</th>"
        "<th style='padding:6px 12px;text-align:left'>SOC (alertes &amp; cases)</th>"
        "<th style='padding:6px 12px;text-align:left'>BAL (boîte aux lettres)</th></tr>"
        + "".join(lignes_html) + "</table>"
        + (("<p><b>Changements depuis le dernier envoi</b> (✎) :</p><ul>"
            + "".join(f"<li>{html.escape(c)}</li>" for c in chg) + "</ul>") if chg else "")
        + "<p style='color:#6a7384'>-- OrgaSSI</p></div>")
    return {"sujet": sujet, "texte": texte, "html": corps, "lundis": lundis,
            "mise_a_jour": mise_a_jour, "titre": titre}


def envoyer(chemins: Chemins, lundi: date, portee: str, destinataires: list[str]) -> str:
    if not destinataires:
        raise ValueError("Aucun destinataire : indiquez au moins une adresse.")
    reglages = charger_reglages(chemins)
    m = construire(chemins, lundi, portee)
    msg = _nouveau_message(reglages.messagerie.get("expediteur") or "orgassi@localhost", destinataires, m["sujet"])
    msg.set_content(m["texte"])
    msg.add_alternative(m["html"], subtype="html")
    resultat = messagerie(reglages, chemins).envoyer(msg)  # hors verrou : le SMTP peut être lent
    with verrou_donnees(chemins):
        memoriser_destinataires(chemins, destinataires)
        for l in m["lundis"]:
            p = stockage.charger(chemins, l)
            if p:
                marquer_diffuse(p)
                stockage.sauver(chemins, p)
    return f"Mail « {m['sujet']} » {resultat}"


def envoyer_changement(chemins: Chemins, sujet: str, lignes: list[str], destinataires: list[str]) -> str:
    reglages = charger_reglages(chemins)
    msg = _nouveau_message(reglages.messagerie.get("expediteur") or "orgassi@localhost", destinataires, sujet)
    msg.set_content("Bonjour à tous,\n\n" + "\n".join(lignes) + "\n\n-- OrgaSSI")
    msg.add_alternative(
        "<div style='font-family:Segoe UI,Arial,sans-serif;font-size:14px'><p>Bonjour à tous,</p>"
        + "".join(f"<p>{html.escape(l)}</p>" if not l.startswith("• ") else
                  f"<p style='margin:2px 0 2px 14px'><b>{html.escape(l)}</b></p>" for l in lignes)
        + "<p style='color:#6a7384'>-- OrgaSSI</p></div>", subtype="html")
    return messagerie(reglages, chemins).envoyer(msg)

"""Diffusion du planning : mail récapitulatif + invitations Outlook.

Aujourd'hui : mails avec invitation .ics, envoyés en SMTP ou écrits dans un
dossier (mode test). Demain : une classe `MessagerieGraph` (Microsoft Graph)
pourra remplacer `MessagerieSMTP` sans toucher au reste.
"""
from __future__ import annotations

import html
import os
import smtplib
from dataclasses import dataclass
from datetime import date, datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from .config import JOURS, ROLES, Chemins, Membre, Reglages
from .invitations import construire_ics, uid_creneau


# --------------------------------------------------------------------------- #
# Transports
# --------------------------------------------------------------------------- #
class MessagerieDossier:
    """Mode test : écrit chaque mail en .eml (ouvrable dans Outlook) au lieu de l'envoyer."""

    def __init__(self, dossier: Path):
        self.dossier = dossier

    def envoyer(self, msg: EmailMessage) -> str:
        self.dossier.mkdir(parents=True, exist_ok=True)
        horodatage = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        f = self.dossier / f"{horodatage}.eml"
        f.write_bytes(bytes(msg))
        return f"enregistré dans {self.dossier.parent.name}/{self.dossier.name} (mode test)"


class MessagerieSMTP:
    def __init__(self, cfg: dict):
        self.hote = cfg.get("hote", "localhost")
        self.port = int(cfg.get("port", 25))
        self.starttls = bool(cfg.get("starttls", False))
        self.utilisateur = cfg.get("utilisateur") or None
        self.mot_de_passe = os.environ.get(cfg.get("mot_de_passe_env", "ORGASSI_SMTP_PASSWORD"))

    def envoyer(self, msg: EmailMessage) -> str:
        with smtplib.SMTP(self.hote, self.port, timeout=30) as s:
            if self.starttls:
                s.starttls()
            if self.utilisateur and self.mot_de_passe:
                s.login(self.utilisateur, self.mot_de_passe)
            s.send_message(msg)
        return f"envoyé via {self.hote}"


def messagerie(reglages: Reglages, chemins: Chemins):
    cfg = reglages.messagerie
    if cfg.get("mode", "dossier") == "smtp":
        return MessagerieSMTP(cfg.get("smtp", {}) or {})
    return MessagerieDossier(chemins.base / cfg.get("dossier_sortie", "sortie/mails"))


# --------------------------------------------------------------------------- #
# Calcul des actions d'envoi
# --------------------------------------------------------------------------- #
@dataclass
class Action:
    type: str          # "invitation" | "annulation" | "recap"
    description: str
    message: EmailMessage
    cle: str = ""      # "date|role" pour invitation / annulation
    nom: str = ""
    sequence: int = 0


def _nouveau_message(expediteur: str, a: list[str], sujet: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = expediteur
    msg["To"] = ", ".join(a)
    msg["Subject"] = sujet
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="orgassi")
    return msg


def _invitation(methode, jour, role, nom, email, sequence, reglages, expediteur) -> EmailMessage:
    ics = construire_ics(
        methode=methode, jour=jour, role=role, sequence=sequence, nom=nom, email=email,
        organisateur=expediteur, debut=reglages.heure_debut, fin=reglages.heure_fin,
        fuseau=reglages.fuseau, statut_agenda=reglages.statut_agenda,
    )
    libelle = f"{JOURS[jour.weekday()]} {jour:%d/%m}"
    if methode == "CANCEL":
        sujet = f"Annulé : {role} – {nom} – {libelle}"
        texte = f"Bonjour {nom},\n\nVotre créneau {role} du {libelle} est annulé (planning modifié).\n"
    else:
        sujet = f"{role} – {nom} – {libelle}"
        texte = (f"Bonjour {nom},\n\nVous êtes de {role} le {libelle} "
                 f"({reglages.heure_debut}–{reglages.heure_fin}).\n")
    msg = _nouveau_message(expediteur, [email], sujet)
    msg.set_content(texte)
    msg.add_alternative(ics, subtype="calendar", params={"method": methode})
    return msg


def _recap(planning: dict, alertes: list[dict], destinataires: list[str],
           expediteur: str, mise_a_jour: bool) -> EmailMessage:
    lundi = date.fromisoformat(planning["lundi"])
    sujet = (f"{'[Mise à jour] ' if mise_a_jour else ''}Planning SOC / BAL – "
             f"semaine du {lundi:%d/%m/%Y}")
    lignes_txt, lignes_html = [], []
    for j in planning["jours"]:
        d = date.fromisoformat(j["date"])
        jour = f"{JOURS[d.weekday()].capitalize()} {d:%d/%m}"
        if j.get("ferie"):
            soc = bal = f"Férié ({j['ferie']})"
        else:
            soc, bal = j.get("SOC") or "⚠ NON ATTRIBUÉ", j.get("BAL") or "⚠ NON ATTRIBUÉ"
        lignes_txt.append(f"{jour:<16} SOC : {soc:<20} BAL : {bal}")
        lignes_html.append(
            f"<tr><td style='padding:4px 10px'>{html.escape(jour)}</td>"
            f"<td style='padding:4px 10px'><b>{html.escape(soc)}</b></td>"
            f"<td style='padding:4px 10px'>{html.escape(bal)}</td></tr>")
    alertes_txt = "\n".join(f"- {a['message']}" for a in alertes)
    texte = (f"Bonjour à tous,\n\nVoici l'organisation de la semaine {planning['semaine']} :\n\n"
             + "\n".join(lignes_txt)
             + (f"\n\nPoints d'attention :\n{alertes_txt}" if alertes else "")
             + "\n\nLes invitations Outlook suivent séparément.\n-- OrgaSSI")
    corps_html = (
        "<p>Bonjour à tous,</p>"
        f"<p>Voici l'organisation de la semaine <b>{planning['semaine']}</b> :</p>"
        "<table style='border-collapse:collapse;font-family:Segoe UI,Arial;font-size:14px' border='1'>"
        "<tr style='background:#1F3A5F;color:#fff'><th style='padding:4px 10px'>Jour</th>"
        "<th style='padding:4px 10px'>SOC</th><th style='padding:4px 10px'>BAL</th></tr>"
        + "".join(lignes_html) + "</table>"
        + ("<p><b>Points d'attention :</b></p><ul>"
           + "".join(f"<li>{html.escape(a['message'])}</li>" for a in alertes) + "</ul>"
           if alertes else "")
        + "<p>Les invitations Outlook suivent séparément.<br>-- OrgaSSI</p>")
    msg = _nouveau_message(expediteur, destinataires, sujet)
    msg.set_content(texte)
    msg.add_alternative(corps_html, subtype="html")
    return msg


def preparer_envoi(planning: dict, membres: list[Membre], reglages: Reglages,
                   alertes: list[dict]) -> tuple[list[Action], list[str]]:
    """Calcule ce qu'il faut envoyer (sans rien envoyer). Retourne (actions, avertissements).

    Seules les différences avec le dernier envoi génèrent des invitations :
    un créneau réattribué produit une annulation pour l'ancien titulaire et
    une invitation pour le nouveau.
    """
    cfg = reglages.messagerie
    expediteur = cfg.get("expediteur") or "orgassi@localhost"
    emails = {m.nom: m.email for m in membres}
    deja = planning.get("invitations", {})
    actions, avert = [], []

    for j in planning["jours"]:
        jour = date.fromisoformat(j["date"])
        for r in ROLES:
            cle = f"{j['date']}|{r}"
            nom = None if j.get("ferie") else j.get(r)
            prec = deja.get(cle)
            if prec and prec["nom"] == nom:
                continue
            seq = prec["sequence"] + 1 if prec else 0
            if prec and prec.get("nom"):
                mail = emails.get(prec["nom"])
                if mail:
                    actions.append(Action(
                        "annulation", f"Annulation {r} {jour:%d/%m} pour {prec['nom']}",
                        _invitation("CANCEL", jour, r, prec["nom"], mail, seq, reglages, expediteur),
                        cle=cle, nom=None, sequence=seq))
            if nom:
                mail = emails.get(nom)
                if not mail:
                    avert.append(f"Pas d'adresse mail pour {nom} : invitation {r} du {jour:%d/%m} non envoyée.")
                    continue
                actions.append(Action(
                    "invitation", f"Invitation {r} {jour:%d/%m} pour {nom}",
                    _invitation("REQUEST", jour, r, nom, mail, seq, reglages, expediteur),
                    cle=cle, nom=nom, sequence=seq))
            elif prec:
                # Créneau vidé : on mémorise juste l'annulation
                if not any(a.cle == cle for a in actions):
                    actions.append(Action("annulation", f"Créneau {r} {jour:%d/%m} vidé", None,
                                          cle=cle, nom=None, sequence=seq))

    destinataires = cfg.get("liste_diffusion") or [m.email for m in membres if m.actif and m.email]
    if destinataires and (actions or not planning.get("recap_envoye")):
        actions.insert(0, Action(
            "recap", f"Récapitulatif à {len(destinataires)} destinataire(s)",
            _recap(planning, alertes, destinataires, expediteur, planning.get("recap_envoye", False))))
    elif not destinataires:
        avert.append("Aucun destinataire pour le mail récapitulatif.")
    return actions, avert


def executer_envoi(planning: dict, actions: list[Action], transport) -> list[str]:
    """Envoie les actions et met à jour `planning` (à sauvegarder ensuite)."""
    journal = []
    inv = planning.setdefault("invitations", {})
    for a in actions:
        if a.message is not None:
            journal.append(f"{a.description} : {transport.envoyer(a.message)}")
        if a.type == "recap":
            planning["recap_envoye"] = True
        elif a.cle:
            inv[a.cle] = {"nom": a.nom, "sequence": a.sequence,
                          "le": datetime.now().isoformat(timespec="seconds")}
    planning["statut"] = "envoye"
    return journal

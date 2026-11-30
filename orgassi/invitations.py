"""Génération d'invitations calendrier iCalendar (.ics) compatibles Outlook."""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo


def _echapper(texte: str) -> str:
    return (texte.replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\n", "\\n"))


def _plier(ligne: str) -> str:
    """Plie les lignes à 75 octets (RFC 5545)."""
    octets = ligne.encode("utf-8")
    if len(octets) <= 75:
        return ligne
    morceaux, courant = [], b""
    for ch in ligne:
        b = ch.encode("utf-8")
        limite = 75 if not morceaux else 74
        if len(courant) + len(b) > limite:
            morceaux.append(courant.decode("utf-8"))
            courant = b""
        courant += b
    morceaux.append(courant.decode("utf-8"))
    return "\r\n ".join(morceaux)


def _utc(jour: date, heure: str, fuseau: str) -> str:
    h, m = (int(x) for x in heure.split(":"))
    dt = datetime.combine(jour, time(h, m), tzinfo=ZoneInfo(fuseau))
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def uid_creneau(jour: date, role: str) -> str:
    return f"orgassi-{jour.isoformat()}-{role.lower()}@orgassi"


def construire_ics(*, methode: str, jour: date, role: str, sequence: int,
                   nom: str, email: str, organisateur: str,
                   debut: str, fin: str, fuseau: str, statut_agenda: str = "BUSY") -> str:
    """methode : 'REQUEST' (création / mise à jour) ou 'CANCEL' (annulation)."""
    annule = methode == "CANCEL"
    resume = f"{role} – {nom}"
    description = (f"Vous êtes de {role} le {jour:%d/%m/%Y} de {debut} à {fin}."
                   if not annule else f"Annulé : vous n'êtes plus de {role} le {jour:%d/%m/%Y}.")
    lignes = [
        "BEGIN:VCALENDAR",
        "PRODID:-//OrgaSSI//Planning SOC-BAL//FR",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        f"METHOD:{methode}",
        "BEGIN:VEVENT",
        f"UID:{uid_creneau(jour, role)}",
        f"SEQUENCE:{sequence}",
        f"DTSTAMP:{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}",
        f"DTSTART:{_utc(jour, debut, fuseau)}",
        f"DTEND:{_utc(jour, fin, fuseau)}",
        f"SUMMARY:{_echapper(resume)}",
        f"DESCRIPTION:{_echapper(description)}",
        f"ORGANIZER;CN=OrgaSSI:mailto:{organisateur}",
        f"ATTENDEE;CN={_echapper(nom)};ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=FALSE:mailto:{email}",
        f"STATUS:{'CANCELLED' if annule else 'CONFIRMED'}",
        "TRANSP:OPAQUE" if statut_agenda != "FREE" else "TRANSP:TRANSPARENT",
        f"X-MICROSOFT-CDO-BUSYSTATUS:{statut_agenda}",
        f"X-MICROSOFT-CDO-INTENDEDSTATUS:{statut_agenda}",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(_plier(l) for l in lignes) + "\r\n"

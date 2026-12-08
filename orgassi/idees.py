"""Boîte à idées : retours et propositions d'amélioration de l'équipe sur l'outil.

Stockage : donnees/idees.yaml. Chacun peut proposer, voter (une voix par personne, retirable),
changer le statut et répondre ; seul l'auteur peut supprimer sa proposition.
"""
from __future__ import annotations

from datetime import datetime

from .config import Chemins, _ecrire_yaml, _lire_yaml

CATEGORIES = {"amelioration": "Amélioration", "fonctionnalite": "Nouvelle fonctionnalité",
              "bug": "Bug", "autre": "Autre"}
STATUTS = {"nouveau": "Nouveau", "etude": "À l'étude", "prevu": "Prévu", "fait": "Fait", "refuse": "Refusé"}
TERMINES = ("fait", "refuse")
LONGUEUR_TITRE = 120
LONGUEUR_TEXTE = 2000


def _fichier(ch: Chemins):
    return ch.donnees / "idees.yaml"


def charger(ch: Chemins) -> list[dict]:
    return list(_lire_yaml(_fichier(ch)).get("idees", []) or [])


def _sauver(ch: Chemins, idees: list[dict]) -> None:
    _ecrire_yaml(_fichier(ch), {"idees": idees},
                 "# Boîte à idées OrgaSSI — géré par l'interface (onglet 💡 Idées)\n")


def _maintenant() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _texte(v, nom: str, maxi: int, obligatoire: bool = False) -> str:
    v = str(v or "").strip()
    if obligatoire and len(v) < 3:
        raise ValueError(f"{nom} : 3 caractères minimum.")
    if len(v) > maxi:
        raise ValueError(f"{nom} : {maxi} caractères maximum.")
    return v


def _trouver(idees: list[dict], ident) -> dict:
    try:
        ident = int(ident)
    except (TypeError, ValueError):
        raise KeyError(ident)
    for i in idees:
        if i["id"] == ident:
            return i
    raise KeyError(ident)


def lister(ch: Chemins) -> list[dict]:
    """En cours d'abord (les plus votées en tête), puis terminées ; les plus récentes ensuite."""
    idees = charger(ch)
    idees.sort(key=lambda i: i["cree_le"], reverse=True)
    idees.sort(key=lambda i: (i["statut"] in TERMINES, -len(i.get("votes", []))))
    return idees


def ajouter(ch: Chemins, auteur: str, titre, description="", categorie="amelioration") -> dict:
    if categorie not in CATEGORIES:
        raise ValueError("Catégorie inconnue.")
    idees = charger(ch)
    idee = {"id": max((i["id"] for i in idees), default=0) + 1,
            "titre": _texte(titre, "Titre", LONGUEUR_TITRE, obligatoire=True),
            "description": _texte(description, "Description", LONGUEUR_TEXTE),
            "categorie": categorie, "statut": "nouveau", "auteur": auteur,
            "cree_le": _maintenant(), "votes": [auteur], "reponse": ""}
    idees.append(idee)
    _sauver(ch, idees)
    return idee


def voter(ch: Chemins, ident, login: str) -> dict:
    idees = charger(ch)
    idee = _trouver(idees, ident)
    votes = idee.setdefault("votes", [])
    if login in votes:
        votes.remove(login)
    else:
        votes.append(login)
    _sauver(ch, idees)
    return idee


def modifier(ch: Chemins, ident, login: str, statut=None, reponse=None) -> dict:
    idees = charger(ch)
    idee = _trouver(idees, ident)
    if statut is not None:
        if statut not in STATUTS:
            raise ValueError("Statut inconnu.")
        idee["statut"] = statut
    if reponse is not None:
        idee["reponse"] = _texte(reponse, "Réponse", LONGUEUR_TEXTE)
    idee["modifie_le"], idee["modifie_par"] = _maintenant(), login
    _sauver(ch, idees)
    return idee


def supprimer(ch: Chemins, ident, login: str) -> None:
    idees = charger(ch)
    idee = _trouver(idees, ident)
    if idee["auteur"] != login:
        raise PermissionError("Seul l'auteur peut supprimer sa proposition.")
    idees.remove(idee)
    _sauver(ch, idees)

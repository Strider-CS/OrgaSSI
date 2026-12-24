"""Ligne de commande OrgaSSI.

    python -m orgassi generer  [--semaine 2026-W49] [--tout]   (défaut : complète les cases vides)
    python -m orgassi verifier-config   (configuration et données lisibles ?)
    python -m orgassi verifier [--semaine ...]
    python -m orgassi exporter [--semaine ...]
    python -m orgassi envoyer  [--semaine ...] [--mois] [--simulation]
    python -m orgassi sekoia   [--semaine ...] [--mois]
    python -m orgassi utilisateur ajouter|mdp|supprimer|liste [identifiant]
    python -m orgassi purger
    python -m orgassi jeton-sekoia
    python -m orgassi demo            (équipe d'exemple + compte admin si l'installation est vide)
    python -m orgassi interface
"""
from __future__ import annotations

import argparse
import getpass
import secrets
import sys
from datetime import date

from . import stockage
from .config import Chemins, charger_absences, charger_equipe, ecrire_atomique
from .export import en_csv, en_excel, lignes
from .planificateur import verifier
from . import diffusion, securite, sekoia
from .config import charger_reglages
from .service import contexte, generer_semaine
from .verrou import verrou_donnees


def _afficher(planning: dict, alertes: list[dict]) -> None:
    print(f"\nPlanning {planning['semaine']} ({planning['statut']})")
    for l in lignes(planning):
        print(f"  {l['Jour']:<9} {l['Date']}  SOC: {l['SOC']:<18} BAL: {l['BAL']:<18} {l['Remarque']}")
    for a in alertes:
        print(f"  [{a['niveau'].upper()}] {a['message']}")
    print()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="orgassi", description="Planning SOC / BAL")
    p.add_argument("commande", choices=["generer", "verifier", "exporter", "envoyer", "sekoia", "interface",
                                        "utilisateur", "purger", "jeton-sekoia", "demo",
                                        "verifier-config"])
    p.add_argument("args", nargs="*", help="utilisateur : action (ajouter|mdp|supprimer|liste) puis identifiant")
    p.add_argument("--semaine", help="ex. 2026-W49 ou une date de la semaine (défaut : semaine prochaine)")
    p.add_argument("--mois", action="store_true", help="envoyer / sekoia : mois entier au lieu de la semaine")
    p.add_argument("--simulation", action="store_true", help="envoyer : affiche le mail sans l'envoyer")
    p.add_argument("--tout", action="store_true",
                   help="generer : recalculer toute la semaine (par défaut : compléter les cases vides)")
    a = p.parse_args(argv)

    chemins = Chemins()
    chemins.preparer()

    if a.commande == "utilisateur":
        return _utilisateur(chemins, a.args)

    if a.commande == "demo":
        with verrou_donnees(chemins):
            return _demo(chemins)

    if a.commande == "verifier-config":
        return _verifier_config(chemins)

    if a.commande == "purger":
        bilan = securite.purger(chemins, charger_reglages(chemins).retention_mois)
        securite.auditer(chemins, "cli", "purge_rgpd", **bilan)
        print("Purge :", ", ".join(f"{k} {v}" for k, v in bilan.items()))
        return 0

    if a.commande == "jeton-sekoia":
        print("Jeton à placer dans ORGASSI_SEKOIA_TOKEN (fichier .env du serveur) et dans les secrets Sekoia :")
        print(secrets.token_urlsafe(32))
        return 0

    if a.commande == "interface":
        from .web import main as web
        sys.argv = [sys.argv[0]]
        web()
        return 0

    lundi = stockage.lundi_depuis_id(a.semaine) if a.semaine else stockage.semaine_prochaine(date.today())

    if a.commande == "generer":
        with verrou_donnees(chemins):
            existant = stockage.charger(chemins, lundi)
            if a.tout and existant and existant.get("diffuse"):
                print("Cette semaine a déjà été envoyée à l'équipe : recalcul complet refusé "
                      "(utilisez l'interface, ou retirez --tout pour compléter les cases vides).")
                return 2
            planning, alertes = generer_semaine(chemins, lundi, completer=not a.tout)
        _afficher(planning, alertes)
        return 1 if any(x["niveau"] == "erreur" for x in alertes) else 0

    if a.commande == "sekoia":
        du, au, suffixe = sekoia.bornes(lundi, "mois" if a.mois else "semaine")
        exp = sekoia.construire(chemins, du, au)
        f = chemins.sortie / "sekoia" / f"orgassi_planning_{suffixe}.json"
        ecrire_atomique(f, sekoia.en_json(exp).decode("utf-8"), mode=0o640)
        print(f"Exporté : {f}")
        for m in sekoia.manques(exp):
            print(f"  [ATTENTION] {m}")
        return 0

    planning = stockage.charger(chemins, lundi)
    if planning is None:
        print(f"Aucun planning pour {stockage.id_semaine(lundi)} : lancez d'abord 'generer'.")
        return 2
    alertes = verifier(planning, contexte(chemins, lundi))

    if a.commande == "verifier":
        _afficher(planning, alertes)
        return 1 if any(x["niveau"] == "erreur" for x in alertes) else 0

    if a.commande == "exporter":
        base = chemins.sortie / f"planning_{planning['semaine']}"
        base.with_suffix(".xlsx").write_bytes(en_excel(planning, alertes))
        base.with_suffix(".csv").write_bytes(en_csv(planning))
        print(f"Exporté : {base}.xlsx et {base}.csv")
        return 0

    if a.commande == "envoyer":
        portee = "mois" if a.mois else "semaine"
        if a.simulation:
            m = diffusion.construire(chemins, lundi, portee)
            print(m["sujet"] + "\n\n" + m["texte"])
        else:
            print(diffusion.envoyer(chemins, lundi, portee, diffusion.destinataires_par_defaut(chemins)))
        return 0
    return 0


def _verifier_config(chemins: Chemins) -> int:
    """Contrôle que la configuration et les données sont lisibles et cohérentes (code 0 si oui)."""
    erreurs = []
    for nom, f in (("config.yaml", charger_reglages), ("équipe", charger_equipe), ("absences", charger_absences),
                   ("comptes", securite.charger_comptes)):
        try:
            f(chemins)
        except Exception as e:  # noqa: BLE001
            erreurs.append(str(e) if nom.split(".")[0] in str(e) else f"{nom} : {e}")
    abimes = []
    stockage.lister(chemins, abimes)
    erreurs += [f"planning illisible : {n}" for n in abimes]
    if not securite.charger_comptes(chemins):
        erreurs.append("aucun compte : python -m orgassi utilisateur ajouter <identifiant>")
    for e in erreurs:
        print(f"  ÉCHEC  {e}")
    if not erreurs:
        print("Configuration et données valides.")
    return 1 if erreurs else 0


EQUIPE_DEMO = ["Alice Martin", "Bruno Petit", "Camille Roux", "David Leroy", "Emma Garnier", "Farid Benali"]


def _demo(chemins: Chemins) -> int:
    """Prépare une installation vide pour une démonstration (sans rien écraser)."""
    from .config import Membre, charger_equipe, sauver_equipe
    if not charger_equipe(chemins):
        sauver_equipe(chemins, [
            Membre(nom=n, email=f"{n.split()[0].lower()}@exemple.fr") for n in EQUIPE_DEMO])
        print(f"Équipe d'exemple créée ({len(EQUIPE_DEMO)} personnes fictives).")
    if not securite.charger_comptes(chemins):
        mdp = secrets.token_urlsafe(12)
        securite.definir_compte(chemins, "admin", mdp)
        securite.auditer(chemins, "cli", "compte_demo")
        lignes = ["Compte créé — notez-le, il ne sera plus affiché",
                  "  identifiant  : admin", f"  mot de passe : {mdp}"]
        larg = max(len(l) for l in lignes) + 2
        print("\n┌" + "─" * larg + "┐")
        for l in lignes:
            print("│ " + l.ljust(larg - 1) + "│")
        print("└" + "─" * larg + "┘\n")
    return 0


def _utilisateur(chemins: Chemins, args: list[str]) -> int:
    action = args[0] if args else "liste"
    if action == "liste":
        comptes = securite.charger_comptes(chemins)
        if not comptes:
            print("Aucun compte. Créez-en un : python -m orgassi utilisateur ajouter <identifiant>")
        for login, c in sorted(comptes.items()):
            print(f"  {login:<20} {'actif' if c.get('actif', True) else 'désactivé':<10} modifié le {c.get('modifie_le', '?')}")
        return 0
    if len(args) < 2:
        print("Identifiant manquant.")
        return 2
    login = args[1]
    if action == "supprimer":
        ok = securite.supprimer_compte(chemins, login)
        securite.auditer(chemins, "cli", "compte_supprime", compte=login)
        print("Compte supprimé." if ok else "Compte introuvable.")
        return 0 if ok else 1
    if action in ("ajouter", "mdp"):
        if action == "mdp" and login.strip().lower() not in securite.charger_comptes(chemins):
            print("Compte introuvable.")
            return 1
        mdp = getpass.getpass(f"Mot de passe pour {login} ({securite.LONGUEUR_MIN_MDP} caractères min.) : ")
        if mdp != getpass.getpass("Confirmez : "):
            print("Les mots de passe ne correspondent pas.")
            return 1
        try:
            securite.definir_compte(chemins, login, mdp)
        except ValueError as e:
            print(e)
            return 1
        securite.auditer(chemins, "cli", "compte_" + action, compte=login)
        print("Compte enregistré.")
        return 0
    print(f"Action inconnue : {action}")
    return 2


if __name__ == "__main__":
    sys.exit(main())

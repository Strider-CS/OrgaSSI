"""Serveur web OrgaSSI : API JSON + page unique (grille équipe × jours)."""
from __future__ import annotations

import os
import re
import secrets
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, Response, abort, g, jsonify, redirect, request, send_from_directory, session
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from . import stockage
from . import __version__
from .config import (JOURS, ROLES, TYPES_PREFERENCE, Chemins, DonneesInvalides, Membre, Preference,
                     charger_absences, charger_equipe, charger_reglages, ecrire_atomique, sauver_equipe)
from .export import en_csv, en_excel
from .horoquartz import FormatInconnu, lire_pdf
from .import_absences import ajouter_membres, apercu, appliquer, en_dict
from . import diffusion, idees, rattrapage, securite, sekoia
from .notification import executer_envoi, messagerie, preparer_envoi
from .planificateur import charges_semaine, verifier
from .service import (contexte, generer_semaine, liberer_indisponibles, modifier_cellule,
                      renommer_membre)
from .verrou import VerrouOccupe, verrou_donnees

STATIC = Path(__file__).resolve().parent / "static"
MOTIFS = ["Congés", "RTT", "Formation", "Déplacement", "Indisponible", "Imprévu", "Autre"]
EN_TETE_CSRF = "X-Requested-With"
VALEUR_CSRF = "OrgaSSI"
ROUTES_PUBLIQUES = {"login", "page_login", "static", "sante"}
# Routes qui prennent elles-mêmes le verrou, seulement autour des écritures : jamais pendant un
# envoi SMTP ou l'analyse d'un PDF, qui peuvent être lents (sinon l'API Sekoia serait bloquée).
ROUTES_SANS_VERROU_GLOBAL = {"api_hq_analyser", "api_diffusion_envoyer", "api_ratt_appliquer", "logout"}
RE_EMAIL = re.compile(r"^[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+$")
RE_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
RE_CONTROLE = re.compile(r"[\x00-\x1f\x7f]")

CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; frame-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


def _env_bool(nom: str, defaut: bool) -> bool:
    v = os.environ.get(nom)
    return defaut if v is None else v.strip().lower() in ("1", "true", "oui", "yes")
MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


def _jour_court(d: date) -> str:
    return f"{JOURS[d.weekday()][:3].capitalize()} {d.day:02d}"


def _date_longue(d: date) -> str:
    return f"{d.day} {MOIS[d.month - 1]}"


def creer_app(chemins: Chemins | None = None, cookie_secure: bool | None = None) -> Flask:
    ch = chemins or Chemins()
    ch.preparer()
    app = Flask(__name__, static_folder=str(STATIC), static_url_path="/static")
    app.json.ensure_ascii = False
    app.secret_key = securite.cle_secrete(ch)
    app.config.update(
        MAX_CONTENT_LENGTH=20 * 1024 * 1024,
        SESSION_COOKIE_NAME="orgassi_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=_env_bool("ORGASSI_COOKIE_SECURE", True) if cookie_secure is None else cookie_secure,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    if _env_bool("ORGASSI_DERRIERE_PROXY", False):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    imports_en_attente: dict[str, object] = {}
    limiteur = securite.Limiteur()                     # par adresse, et par couple identifiant + adresse
    limiteur_compte = securite.Limiteur(essais=30)     # plafond par identifiant (attaque distribuée)
    quotidien = {"jour": None}
    annulations: dict[str, dict] = {}                  # dernière action annulable, par utilisateur

    def aujourdhui() -> date:
        try:
            fuseau = charger_reglages(ch).fuseau
        except DonneesInvalides:  # configuration cassée : /health le signale, la date reste juste
            fuseau = "Europe/Paris"
        return datetime.now(ZoneInfo(fuseau)).date()

    def utilisateur() -> str | None:
        return session.get("utilisateur")

    def taches_quotidiennes() -> None:
        """Une fois par jour (déclenché par la première requête, le healthcheck Docker suffit) :
        purge RGPD, puis brouillon automatique de la semaine suivante à partir du jeudi."""
        auj = aujourdhui()
        if quotidien["jour"] == auj:
            return
        quotidien["jour"] = auj
        try:
            bilan = securite.purger(ch, charger_reglages(ch).retention_mois)
            if any(bilan.values()):
                securite.auditer(ch, None, "purge_rgpd", **bilan)
            prochaine = stockage.semaine_prochaine(auj)
            if (charger_reglages(ch).brouillon_automatique and auj.weekday() >= 3
                    and stockage.charger(ch, prochaine) is None and contexte(ch, prochaine).actifs):
                with verrou_donnees(ch):
                    generer_semaine(ch, prochaine)
                securite.auditer(ch, None, "brouillon_automatique", semaine=stockage.id_semaine(prochaine))
        except Exception as e:  # noqa: BLE001 — ne jamais bloquer les requêtes ; /health le signalera
            sys.stderr.write(f"[tâches quotidiennes] {e}\n")

    def audit(action: str, **details) -> None:
        securite.auditer(ch, utilisateur(), action, **details)

    # ------------------------------------------------------------------ #
    # Contrôles avant chaque requête
    @app.before_request
    def controles():
        taches_quotidiennes()

        if request.endpoint in ROUTES_PUBLIQUES:
            return None
        if request.endpoint and request.endpoint.startswith("sekoia_v1"):
            ip = request.remote_addr
            if not securite.ip_sekoia_autorisee(ip):
                securite.auditer(ch, "api_sekoia", "api_sekoia_refusee", ip=ip, motif="adresse")
                return jsonify({"erreur": "Adresse non autorisée"}), 403
            jeton = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
            if not securite.jeton_sekoia_valide(jeton):
                securite.auditer(ch, "api_sekoia", "api_sekoia_refusee", ip=ip, motif="jeton")
                return jsonify({"erreur": "Jeton invalide"}), 401
            securite.auditer(ch, "api_sekoia", "api_sekoia", ip=ip, route=request.path)
            return None
        if utilisateur() and not securite.session_valide(ch, utilisateur(), session.get("connecte_le")):
            session.clear()  # compte supprimé ou désactivé, déconnexion ailleurs, session de plus de 12 h
        if not utilisateur():
            if request.path.startswith("/api/"):
                return jsonify({"erreur": "Session expirée : reconnectez-vous."}), 401
            return redirect("/login")
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            # Anti-CSRF : en-tête personnalisé (impossible à poser depuis un autre site sans CORS)
            # + origine identique si le navigateur la fournit
            if request.headers.get(EN_TETE_CSRF) != VALEUR_CSRF:
                return jsonify({"erreur": "Requête refusée (CSRF)."}), 403
            origine = request.headers.get("Origin")
            if origine and urlparse(origine).netloc != request.host:
                return jsonify({"erreur": "Requête refusée (origine)."}), 403
            if request.endpoint not in ROUTES_SANS_VERROU_GLOBAL:
                pile = ExitStack()
                pile.enter_context(verrou_donnees(ch, delai=10))  # VerrouOccupe → 503
                g.verrou = pile
        return None

    @app.teardown_request
    def liberer(_exc):
        pile = g.pop("verrou", None)
        if pile:
            pile.close()

    # Erreurs : toujours du JSON lisible sur /api/* (le runner Sekoia et l'interface en dépendent)
    @app.errorhandler(Exception)
    def erreur(e):
        if isinstance(e, HTTPException) and not request.path.startswith("/api/"):
            return e
        if isinstance(e, HTTPException):
            return jsonify({"erreur": e.description or e.name}), e.code
        if isinstance(e, VerrouOccupe):
            return jsonify({"erreur": str(e)}), 503
        if isinstance(e, DonneesInvalides):
            sys.stderr.write(f"[données invalides] {e}\n")
            return jsonify({"erreur": f"Données invalides : {e}"}), 500
        app.logger.exception("Erreur non gérée")
        return jsonify({"erreur": "Erreur interne : voir les journaux du serveur."}), 500

    @app.after_request
    def entetes(resp):
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    # ------------------------------------------------------------------ #
    # Connexion
    @app.get("/health")
    def sante():
        """Santé réelle : configuration et données lisibles, dossier des données inscriptible."""
        try:
            charger_reglages(ch)
            charger_equipe(ch)
            charger_absences(ch)
            with tempfile.TemporaryFile(dir=ch.donnees):
                pass
        except (DonneesInvalides, OSError) as e:
            return jsonify({"statut": "erreur", "detail": str(e), "version": __version__}), 503
        return jsonify({"statut": "ok", "version": __version__})

    @app.get("/login")
    def page_login():
        return send_from_directory(STATIC, "login.html")

    @app.post("/login")
    def login():
        if request.headers.get(EN_TETE_CSRF) != VALEUR_CSRF:
            return jsonify({"erreur": "Requête refusée."}), 403
        d = request.get_json(silent=True) or {}
        ident = str(d.get("login", "")).strip().lower()[:64]
        ip = request.remote_addr or "?"
        cles = (f"ip:{ip}", f"compte:{ident}|{ip}")
        if limiteur.bloque(*cles) or limiteur_compte.bloque(f"compte:{ident}"):
            securite.auditer(ch, ident, "connexion_bloquee", ip=ip)
            return jsonify({"erreur": "Trop de tentatives : réessayez dans 15 minutes."}), 429
        if not securite.verifier_identifiants(ch, ident, str(d.get("mdp", ""))):
            limiteur.echec(*cles)
            limiteur_compte.echec(f"compte:{ident}")
            securite.auditer(ch, ident, "connexion_echec", ip=ip)
            return jsonify({"erreur": "Identifiant ou mot de passe incorrect."}), 401
        limiteur.succes(*cles)
        session.clear()
        session.permanent = True
        session["utilisateur"] = ident
        session["connecte_le"] = time.time()
        securite.auditer(ch, ident, "connexion", ip=ip)
        return jsonify({"ok": True})

    @app.post("/logout")
    def logout():
        if utilisateur():
            audit("deconnexion")
            securite.fermer_sessions(ch, utilisateur())  # le cookie, même copié, ne sert plus
        session.clear()
        return jsonify({"ok": True})

    @app.get("/api/moi")
    def api_moi():
        return jsonify({"utilisateur": utilisateur()})

    def lundi_de(sid: str) -> date:
        if sid == "prochaine":
            return stockage.semaine_prochaine(aujourdhui())
        if sid == "courante":
            return stockage.lundi_de(aujourdhui())
        try:
            return stockage.lundi_depuis_id(sid)
        except (ValueError, TypeError):
            abort(400, "Semaine invalide")

    # ------------------------------------------------------------------ #
    def etat(lundi: date) -> dict:
        ctx = contexte(ch, lundi)
        planning = stockage.charger(ch, lundi)
        jours = ctx.jours_semaine()
        actifs = ctx.actifs
        par_jour = {d["date"]: d for d in (planning or {}).get("jours", [])}

        # En-têtes de colonnes
        cols = []
        for j in jours:
            fer = ctx.ferie(j)
            jd = par_jour.get(j.isoformat(), {})
            manque = [] if fer else [r for r in ROLES if not jd.get(r)]
            cols.append({"date": j.isoformat(), "court": _jour_court(j), "ferie": fer,
                         "manque": manque, "aujourdhui": j == aujourdhui(),
                         "nb_dispo": len(ctx.disponibles(j))})

        # Cases
        cellules = {}
        for nom in actifs:
            ligne = {}
            for j in jours:
                iso = j.isoformat()
                jd = par_jour.get(iso, {})
                absence = next((a for a in ctx.absences if a.nom == nom and a.couvre(j)), None)
                if ctx.ferie(j):
                    c = {"etat": "ferie"}
                elif absence:
                    c = {"etat": "absent", "motif": absence.motif or "Absent",
                         "du": absence.du.isoformat(), "au": absence.au.isoformat(),
                         "source": absence.source}
                elif ctx.raison_indispo(nom, j):
                    c = {"etat": "off"}
                elif jd.get("SOC") == nom:
                    c = {"etat": "SOC"}
                elif jd.get("BAL") == nom:
                    c = {"etat": "BAL"}
                else:
                    c = {"etat": "libre"}
                # Signale une attribution incohérente (absent mais attribué)
                if c["etat"] in ("absent", "off") and nom in (jd.get("SOC"), jd.get("BAL")):
                    c["conflit"] = "SOC" if jd.get("SOC") == nom else "BAL"
                ligne[iso] = c
            cellules[nom] = ligne

        ch_sem = charges_semaine(planning) if planning else {r: {} for r in ROLES}
        compteurs = {n: {"S": ch_sem["SOC"].get(n, 0), "B": ch_sem["BAL"].get(n, 0),
                         "hS": ctx.historique["SOC"][n], "hB": ctx.historique["BAL"][n]}
                     for n in actifs}

        alertes = verifier(planning, ctx) if planning else []
        envoi = {"mode": ctx.reglages.messagerie.get("mode", "dossier"),
                 "changements": diffusion.changements(planning),
                 "diffuse_le": ((planning or {}).get("diffuse") or {}).get("le")}

        # Bandeau « aujourd'hui » : jour ouvré courant, ou prochain jour ouvré (week-end, férié)
        auj = aujourdhui()
        bandeau, j = None, auj
        for _ in range(10):
            info = sekoia.construire(ch, j, j)["jours"]
            if info and info[0]["statut"] != "ferie":
                info = info[0]
                quand = "Aujourd'hui" if j == auj else f"{JOURS[j.weekday()].capitalize()} {j:%d/%m}"
                if info["statut"] == "non_planifie":
                    bandeau = {"libelle": f"{quand} : pas de planning"}
                else:
                    nom = lambda r: (info[r] or {}).get("nom") or ("⚠ à remplacer" if r in info["a_repourvoir"] else None)
                    bandeau = {"libelle": quand, "SOC": nom("soc"), "BAL": nom("bal")}
                break
            j += timedelta(days=1)

        prefs = {m.nom: [{"type": p.type, "role": p.role, "jour": p.jour} for p in m.preferences]
                 for m in ctx.membres}
        return {
            "semaine": stockage.id_semaine(lundi),
            "numero": int(stockage.id_semaine(lundi)[-2:]),
            "periode": f"{_date_longue(lundi)} → {_date_longue(lundi + timedelta(days=4))} {lundi.year}",
            "precedente": stockage.id_semaine(lundi - timedelta(weeks=1)),
            "suivante": stockage.id_semaine(lundi + timedelta(weeks=1)),
            "prochaine": stockage.id_semaine(stockage.semaine_prochaine(auj)),
            "courante": stockage.id_semaine(stockage.lundi_de(auj)),
            "aujourdhui": bandeau,
            "colonnes": cols,
            "equipe": actifs,
            "preferences": prefs,
            "cellules": cellules,
            "compteurs": compteurs,
            "semaines_historique": ctx.reglages.semaines_historique,
            "max_semaine": ctx.reglages.max_creneaux_semaine,
            "planning": None if planning is None else {
                "statut": diffusion.statut(planning), "modifie_le": planning.get("modifie_le")},
            "mois": diffusion.periode(lundi, "mois")[0],
            "alertes": alertes,
            "envoi": envoi,
            "motifs": MOTIFS,
            "horaires": f"{ctx.reglages.heure_debut}–{ctx.reglages.heure_fin}",
        }

    # ------------------------------------------------------------------ #
    # Annuler la dernière action (case, proposition, import) : on photographie les fichiers concernés
    # avant et après ; l'annulation n'est possible que si personne n'a rien changé entre-temps.
    def _lire(fichiers) -> dict:
        return {f: (Path(f).read_text(encoding="utf-8") if Path(f).exists() else None) for f in fichiers}

    def _photo(lundis) -> dict:
        return _lire([str(ch.absences)] + [str(ch.plannings / f"{stockage.id_semaine(l)}.json") for l in lundis])

    def memoriser_annulation(libelle: str, avant: dict, lundi: date) -> None:
        annulations[utilisateur()] = {"libelle": libelle, "avant": avant, "apres": _lire(avant),
                                      "semaine": stockage.id_semaine(lundi)}

    @app.post("/api/annuler")
    def api_annuler():
        a = annulations.pop(utilisateur(), None)
        if a is None:
            return jsonify({"erreur": "Rien à annuler."}), 400
        if _lire(a["avant"]) != a["apres"]:
            return jsonify({"erreur": "Impossible d'annuler : le planning a été modifié entre-temps."}), 409
        for f, contenu in a["avant"].items():
            if contenu is None:
                Path(f).unlink(missing_ok=True)
            else:
                ecrire_atomique(Path(f), contenu)
        audit("annulation", libelle=a["libelle"])
        return jsonify({"message": f"Annulé : {a['libelle']}", "semaine": a["semaine"]})

    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/api/semaine/<sid>")
    def api_semaine(sid):
        return jsonify(etat(lundi_de(sid)))

    @app.post("/api/semaine/<sid>/proposer")
    def api_proposer(sid):
        lundi = lundi_de(sid)
        completer = (request.get_json(silent=True) or {}).get("mode") == "completer"
        avant = _photo([lundi])
        generer_semaine(ch, lundi, completer=completer)
        memoriser_annulation("proposition du planning", avant, lundi)
        audit("proposer", semaine=sid, mode="completer" if completer else "tout")
        return jsonify({"message": "Cases vides complétées" if completer else "Nouveau planning proposé",
                        "etat": etat(lundi)})

    @app.post("/api/semaine/<sid>/cellule")
    def api_cellule(sid):
        lundi = lundi_de(sid)
        d = request.get_json(force=True)
        try:
            jusquau = date.fromisoformat(d["jusquau"]) if d.get("jusquau") else None
            jour = date.fromisoformat(d["date"])
            avant = _photo(sorted({lundi, stockage.lundi_de(jour)}))
            msg = modifier_cellule(ch, lundi, d["nom"], date.fromisoformat(d["date"]), d["action"],
                                   motif=d.get("motif", ""), jusquau=jusquau)
            memoriser_annulation(msg, avant, lundi)
            audit("case", semaine=sid, nom=d["nom"], date=d["date"], choix=d["action"])
        except (KeyError, ValueError) as e:
            return jsonify({"erreur": str(e)}), 400
        return jsonify({"message": msg, "etat": etat(lundi)})

    # ------------------------------------------------------------------ #
    # Export pour Sekoia
    def _export_sekoia(sid):
        lundi = lundi_de(sid)
        portee = "mois" if request.args.get("portee") == "mois" else "semaine"
        du, au, suffixe = sekoia.bornes(lundi, portee)
        return sekoia.construire(ch, du, au), suffixe

    @app.get("/api/semaine/<sid>/sekoia")
    def api_sekoia_resume(sid):
        exp, suffixe = _export_sekoia(sid)
        return jsonify({
            "periode": f"du {date.fromisoformat(exp['periode']['du']):%d/%m/%Y} au "
                       f"{date.fromisoformat(exp['periode']['au']):%d/%m/%Y}",
            "jours": [{"date": j["date"], "statut": j["statut"], "ferie": j["ferie"],
                       "soc": (j["soc"] or {}).get("nom"), "bal": (j["bal"] or {}).get("nom"),
                       "nb_dispo": len(j["disponibles"]), "absents": [a["nom"] for a in j["absents"]]}
                      for j in exp["jours"]],
            "manques": sekoia.manques(exp), "fichier": f"orgassi_planning_{suffixe}",
        })

    @app.get("/api/semaine/<sid>/sekoia.<fmt>")
    def api_sekoia_fichier(sid, fmt):
        if fmt not in ("json", "csv"):
            abort(404)
        exp, suffixe = _export_sekoia(sid)
        data = sekoia.en_json(exp) if fmt == "json" else sekoia.en_csv(exp)
        nom = f"orgassi_planning_{suffixe}.{fmt}"
        mime = "application/json" if fmt == "json" else "text/csv"
        return Response(data, mimetype=mime, headers={"Content-Disposition": f'attachment; filename="{nom}"'})

    # API en lecture seule pour la custom app Sekoia (jeton ORGASSI_SEKOIA_TOKEN)
    @app.get("/api/sekoia/v1/planning", endpoint="sekoia_v1_planning")
    def api_sekoia_v1_planning():
        try:
            du = date.fromisoformat(request.args.get("du") or date.today().isoformat())
            au = date.fromisoformat(request.args.get("au") or (du + timedelta(days=30)).isoformat())
        except (ValueError, OverflowError):
            return jsonify({"erreur": "Dates invalides (AAAA-MM-JJ)."}), 400
        if au < du or (au - du).days > 93:
            return jsonify({"erreur": "Période invalide (93 jours maximum)."}), 400
        return jsonify(sekoia.construire(ch, du, au))

    @app.get("/api/sekoia/v1/aujourdhui", endpoint="sekoia_v1_aujourdhui")
    def api_sekoia_v1_aujourdhui():
        auj = aujourdhui()
        j = sekoia.construire(ch, auj, auj)["jours"]
        return jsonify(j[0] if j else {"date": auj.isoformat(), "statut": "week-end"})

    @app.get("/api/sekoia/v1/maintenant", endpoint="sekoia_v1_maintenant")
    def api_sekoia_v1_maintenant():
        instant = None
        if request.args.get("a"):
            try:
                # « + » non encodé dans l'URL devient une espace : on le restitue
                instant = datetime.fromisoformat(request.args["a"].strip().replace(" ", "+"))
            except ValueError:
                return jsonify({"erreur": "Instant invalide (ISO 8601, ex. 2026-12-08T10:30:00+01:00)."}), 400
            if instant.tzinfo is None:
                return jsonify({"erreur": "Préciser le fuseau (ex. +01:00 ou Z)."}), 400
        return jsonify(sekoia.maintenant(ch, instant))

    # ------------------------------------------------------------------ #
    # Boîte à idées
    def _idees_json():
        moi = utilisateur()
        return {"idees": [{**i, "nb_votes": len(i.get("votes", [])), "ai_vote": moi in i.get("votes", []),
                           "a_moi": i["auteur"] == moi} for i in idees.lister(ch)],
                "categories": idees.CATEGORIES, "statuts": idees.STATUTS}

    @app.get("/api/idees")
    def api_idees():
        return jsonify(_idees_json())

    @app.post("/api/idees")
    def api_idee_ajout():
        d = request.get_json(silent=True) or {}
        try:
            i = idees.ajouter(ch, utilisateur(), d.get("titre"), d.get("description"),
                              d.get("categorie") or "amelioration")
        except ValueError as e:
            return jsonify({"erreur": str(e)}), 400
        audit("idee_ajoutee", idee=i["id"])
        return jsonify({**_idees_json(), "message": "Merci, idée enregistrée."})

    @app.post("/api/idees/<int:ident>/vote")
    def api_idee_vote(ident):
        try:
            idees.voter(ch, ident, utilisateur())
        except KeyError:
            return jsonify({"erreur": "Idée introuvable."}), 404
        return jsonify(_idees_json())

    @app.put("/api/idees/<int:ident>")
    def api_idee_maj(ident):
        d = request.get_json(silent=True) or {}
        try:
            idees.modifier(ch, ident, utilisateur(), d.get("statut"), d.get("reponse"))
        except KeyError:
            return jsonify({"erreur": "Idée introuvable."}), 404
        except ValueError as e:
            return jsonify({"erreur": str(e)}), 400
        audit("idee_modifiee", idee=ident, statut=d.get("statut"))
        return jsonify({**_idees_json(), "message": "Idée mise à jour."})

    @app.delete("/api/idees/<int:ident>")
    def api_idee_suppr(ident):
        try:
            idees.supprimer(ch, ident, utilisateur())
        except KeyError:
            return jsonify({"erreur": "Idée introuvable."}), 404
        except PermissionError as e:
            return jsonify({"erreur": str(e)}), 403
        audit("idee_supprimee", idee=ident)
        return jsonify({**_idees_json(), "message": "Idée supprimée."})

    # ------------------------------------------------------------------ #
    # Mail d'organisation à l'équipe
    @app.get("/api/semaine/<sid>/diffusion")
    def api_diffusion_apercu(sid):
        lundi = lundi_de(sid)
        portee = "mois" if request.args.get("portee") == "mois" else "semaine"
        m = diffusion.construire(ch, lundi, portee)
        reg = contexte(ch, lundi).reglages
        return jsonify({"sujet": m["sujet"], "html": m["html"], "titre": m["titre"],
                        "destinataires": diffusion.destinataires_par_defaut(ch),
                        "mode": reg.messagerie.get("mode", "dossier"),
                        "invitations": bool(reg.messagerie.get("invitations", False))})

    @app.post("/api/semaine/<sid>/diffusion")
    def api_diffusion_envoyer(sid):
        lundi = lundi_de(sid)
        d = request.get_json(force=True) or {}
        portee = "mois" if d.get("portee") == "mois" else "semaine"
        dest = diffusion.analyser_destinataires(d.get("destinataires", ""))
        if not any(stockage.charger(ch, l) for l in diffusion.periode(lundi, portee)[1]):
            return jsonify({"erreur": "Aucun planning sur cette période : proposez-en un avant d'envoyer."}), 400
        try:
            msg = diffusion.envoyer(ch, lundi, portee, dest)
            audit("mail_equipe", semaine=sid, portee=portee, destinataires=len(dest))
            ctx = contexte(ch, lundi)
            if ctx.reglages.messagerie.get("invitations", False):  # option : invitations Outlook
                with verrou_donnees(ch):
                    for l in diffusion.periode(lundi, portee)[1]:
                        p = stockage.charger(ch, l)
                        if p:
                            c = contexte(ch, l)
                            actions = [a for a in preparer_envoi(p, c.membres, c.reglages, [])[0]
                                       if a.type != "recap"]
                            executer_envoi(p, actions, messagerie(c.reglages, ch))
                            stockage.sauver(ch, p)
        except ValueError as e:
            return jsonify({"erreur": str(e)}), 400
        except Exception as e:  # noqa: BLE001 — remonté tel quel à l'utilisateur
            return jsonify({"erreur": f"Échec de l'envoi : {e}"}), 500
        return jsonify({"message": msg, "etat": etat(lundi)})

    # ------------------------------------------------------------------ #
    # Indisponibilité soudaine
    def _params_ratt(d):
        du = date.fromisoformat(d["du"])
        au = date.fromisoformat(d.get("au") or d["du"])
        return d["nom"], du, au, d.get("motif") or "Imprévu"

    @app.post("/api/rattrapage/apercu")
    def api_ratt_apercu():
        try:
            nom, du, au, motif = _params_ratt(request.get_json(force=True))
            return jsonify(rattrapage.apercu(ch, nom, du, au, motif))
        except (KeyError, ValueError) as e:
            return jsonify({"erreur": str(e)}), 400

    @app.post("/api/rattrapage/appliquer")
    def api_ratt_appliquer():
        d = request.get_json(force=True)
        try:
            nom, du, au, motif = _params_ratt(d)
            dest = diffusion.analyser_destinataires(d.get("destinataires") or diffusion.destinataires_par_defaut(ch))
            res = rattrapage.appliquer(ch, nom, du, au, motif, d.get("choix", {}), bool(d.get("prevenir")), dest)
            audit("indispo_soudaine", nom=nom, du=du, au=au, remplacements=d.get("choix", {}))
        except (KeyError, ValueError) as e:
            return jsonify({"erreur": str(e)}), 400
        except Exception as e:  # noqa: BLE001
            return jsonify({"erreur": f"Échec : {e}"}), 500
        return jsonify(res)

    @app.get("/api/semaine/<sid>/export.<fmt>")
    def api_export(sid, fmt):
        lundi = lundi_de(sid)
        planning = stockage.charger(ch, lundi)
        if planning is None:
            abort(404)
        nom = f"planning_{planning['semaine']}.{fmt}"
        if fmt == "xlsx":
            data = en_excel(planning, verifier(planning, contexte(ch, lundi)))
            mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        elif fmt == "csv":
            data, mime = en_csv(planning), "text/csv"
        else:
            abort(404)
        return Response(data, mimetype=mime, headers={"Content-Disposition": f'attachment; filename="{nom}"'})

    # ------------------------------------------------------------------ #
    @app.get("/api/equipe")
    def api_equipe():
        return jsonify({
            "membres": [{"nom": m.nom, "email": m.email, "actif": m.actif, "jours_off": m.jours_off,
                         "horoquartz": m.horoquartz, "sekoia_id": m.sekoia_id,
                         "preferences": [{"type": p.type, "role": p.role, "jour": p.jour} for p in m.preferences]}
                        for m in charger_equipe(ch)],
            "jours": JOURS[:5], "roles": list(ROLES), "types": list(TYPES_PREFERENCE),
        })

    @app.put("/api/equipe")
    def api_equipe_maj():
        avant = {m.nom: m for m in charger_equipe(ch)}
        membres, vus, renommages = [], set(), []
        for m in (request.get_json(force=True) or {}).get("membres", []):
            nom = str(m.get("nom") or "").strip()
            if not nom:
                continue
            if nom in vus:
                return jsonify({"erreur": f"Nom en double : {nom}"}), 400
            email = str(m.get("email") or "").strip()
            sekoia_id = str(m.get("sekoia_id") or "").strip()
            horoquartz = str(m.get("horoquartz") or "").strip()
            if len(nom) > 80 or RE_CONTROLE.search(nom + horoquartz) or nom[0] in "=+-@":
                return jsonify({"erreur": f"Nom invalide : {nom!r}"}), 400
            if email and not RE_EMAIL.match(email):
                return jsonify({"erreur": f"Email invalide pour {nom} : {email!r}"}), 400
            if sekoia_id and not RE_UUID.match(sekoia_id):
                return jsonify({"erreur": f"Identifiant Sekoia invalide pour {nom} : UUID attendu "
                                          "(ex. 3f2b8c1e-…), visible dans Sekoia › Paramètres › Utilisateurs."}), 400
            ancien = str(m.get("ancien_nom") or "").strip()
            if ancien and ancien != nom and ancien in avant and nom not in avant:
                renommages.append((ancien, nom))
            vus.add(nom)
            prefs = [Preference(p["type"], p.get("role") or None, (p.get("jour") or "").lower() or None)
                     for p in m.get("preferences", []) if p.get("type") in TYPES_PREFERENCE]
            membres.append(Membre(nom, email, bool(m.get("actif", True)),
                                  [j for j in m.get("jours_off", []) if j in JOURS], prefs,
                                  horoquartz, sekoia_id))
        if not membres:
            return jsonify({"erreur": "L'équipe ne peut pas être vide."}), 400
        sauver_equipe(ch, membres)
        for ancien, nouveau in renommages:
            renommer_membre(ch, ancien, nouveau)
        # Journal détaillé des champs qui pilotent l'attribution des alertes et les envois
        avant_renomme = {dict(renommages).get(n, n): m for n, m in avant.items()}
        diffs = {}
        for m in membres:
            a = avant_renomme.get(m.nom)
            champs = {k: [getattr(a, k) if a else None, getattr(m, k)]
                      for k in ("email", "sekoia_id", "actif") if not a or getattr(a, k) != getattr(m, k)}
            if champs:
                diffs[m.nom] = champs
        retires = sorted(set(avant_renomme) - {m.nom for m in membres})
        audit("equipe", modifications=diffs, retires=retires, renommages=renommages)
        # Personne désactivée ou retirée : ses créneaux à venir sont libérés
        auj = aujourdhui()
        liberes = liberer_indisponibles(ch, auj, auj + timedelta(days=93))
        msg = "Équipe enregistrée"
        if renommages:
            msg += " ; renommage(s) reporté(s) dans les plannings et absences"
        if liberes:
            msg += f" ; {len(liberes)} créneau(x) à venir libéré(s), à compléter"
        return jsonify({"message": msg, "liberes": liberes})

    # ------------------------------------------------------------------ #
    @app.post("/api/horoquartz/analyser")
    def api_hq_analyser():
        f = request.files.get("fichier")
        if f is None or not f.filename:
            return jsonify({"erreur": "Aucun fichier reçu."}), 400
        try:
            export = lire_pdf(f.read())
        except FormatInconnu as e:
            return jsonify({"erreur": str(e)}), 400
        jeton = secrets.token_hex(8)
        imports_en_attente.clear()  # un seul import en attente à la fois
        imports_en_attente[jeton] = export
        return jsonify({"jeton": jeton, "apercu": en_dict(apercu(ch, export))})

    @app.post("/api/horoquartz/appliquer")
    def api_hq_appliquer():
        d = request.get_json(force=True) or {}
        export = imports_en_attente.get(d.get("jeton"))
        if export is None:
            return jsonify({"erreur": "Import expiré : redéposez le fichier."}), 400
        crees = []
        if d.get("ajouter_non_reconnus"):
            crees = ajouter_membres(ch, apercu(ch, export).non_reconnus)
        ap = apercu(ch, export)
        lundis, l = [], stockage.lundi_de(export.debut)
        while l <= export.fin:
            lundis.append(l)
            l += timedelta(weeks=1)
        avant = _photo(lundis)
        appliquer(ch, ap)
        liberes = liberer_indisponibles(ch, export.debut, export.fin)
        memoriser_annulation("import Horoquartz", avant, lundis[0])
        imports_en_attente.pop(d.get("jeton"), None)
        audit("import_horoquartz", changements=ap.nb_changements, equipiers_ajoutes=len(crees),
              creneaux_liberes=len(liberes))
        msg = f"Import Horoquartz appliqué : {ap.nb_changements} changement(s)"
        if crees:
            msg += f", {len(crees)} équipier(s) ajouté(s)"
        if liberes:
            msg += f" ; {len(liberes)} créneau(x) libéré(s) car la personne est absente : à compléter"
        return jsonify({"message": msg, "conflits": ap.conflits, "liberes": liberes})

    return app


def main():
    import argparse
    p = argparse.ArgumentParser(description="Interface web OrgaSSI")
    p.add_argument("--hote", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8501)
    a = p.parse_args()
    print(f"OrgaSSI (développement) : http://localhost:{a.port}")
    creer_app(cookie_secure=_env_bool("ORGASSI_COOKIE_SECURE", False)).run(host=a.hote, port=a.port, threaded=False)


if __name__ == "__main__":
    main()

"""Non-régression des défauts relevés par la revue multi-agents (v1.3.0)."""
import threading
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from orgassi import diffusion, rattrapage, securite, sekoia, service, stockage
from orgassi.config import (Absence, Chemins, DonneesInvalides, Membre, charger_absences, charger_equipe,
                            charger_reglages, sauver_absences, sauver_equipe)
from orgassi.export import en_csv, en_excel
from orgassi.web import creer_app

NOMS = ["A", "B", "C", "D", "E", "F"]
LUNDI = date(2027, 1, 11)  # semaine 2027-W02, sans férié
PARIS = ZoneInfo("Europe/Paris")


@pytest.fixture
def ch(tmp_path):
    c = Chemins(tmp_path)
    c.preparer()
    (tmp_path / "config.yaml").write_text("messagerie: {mode: dossier, expediteur: o@x.fr}\n"
                                          "regles: {brouillon_automatique: false}\n")
    sauver_equipe(c, [Membre(n, f"{n.lower()}@x.fr") for n in NOMS])
    return c


def soc_du(ch, jour):
    p = stockage.charger(ch, stockage.lundi_de(jour))
    return next(j["SOC"] for j in p["jours"] if j["date"] == jour.isoformat())


# --------------------------------------------------------------------------- #
# Sekoia : jamais un SOC absent ou désactivé
# --------------------------------------------------------------------------- #
def test_api_sekoia_n_expose_jamais_un_soc_absent(ch):
    service.generer_semaine(ch, LUNDI)
    mardi = LUNDI + timedelta(days=1)
    soc = soc_du(ch, mardi)
    # absence importée APRÈS le planning (cas Horoquartz) : le planning n'est pas modifié…
    sauver_absences(ch, charger_absences(ch) + [Absence(soc, mardi, mardi, "Congé", "horoquartz")])
    assert soc_du(ch, mardi) == soc
    # … mais l'API ne désigne pas la personne absente
    r = sekoia.maintenant(ch, datetime(2027, 1, 12, 10, 0, tzinfo=PARIS))
    assert r["en_service"] is False and r["raison"] == "soc_indisponible" and r["soc"] is None
    assert r["jour"]["a_repourvoir"] == ["soc"] and soc not in [d["nom"] for d in r["jour"]["disponibles"]]
    assert {"nom": soc} in r["jour"]["absents"]                         # sans motif (minimisation)
    assert any("absente" in m for m in sekoia.manques(sekoia.construire(ch, mardi, mardi)))
    # Libération puis complétion : un remplaçant est en service
    assert service.liberer_indisponibles(ch, mardi, mardi)
    service.generer_semaine(ch, LUNDI, completer=True)
    r = sekoia.maintenant(ch, datetime(2027, 1, 12, 10, 0, tzinfo=PARIS))
    assert r["en_service"] and r["soc"]["nom"] != soc


def test_membre_desactive_n_est_plus_expose(ch):
    service.generer_semaine(ch, LUNDI)
    soc = soc_du(ch, LUNDI)
    sauver_equipe(ch, [Membre(n, actif=(n != soc)) for n in NOMS])
    r = sekoia.maintenant(ch, datetime(2027, 1, 11, 9, 0, tzinfo=PARIS))
    assert r["raison"] == "soc_indisponible"
    assert soc not in [m["nom"] for m in sekoia.construire(ch, LUNDI, LUNDI)["equipe"]]


# --------------------------------------------------------------------------- #
# Suivi de diffusion conservé par « Compléter » / « Proposer »
# --------------------------------------------------------------------------- #
def test_completer_conserve_le_suivi_de_diffusion(ch):
    p, _ = service.generer_semaine(ch, LUNDI)
    diffusion.envoyer(ch, LUNDI, "semaine", ["x@x.fr"])
    mercredi = LUNDI + timedelta(days=2)
    service.modifier_cellule(ch, LUNDI, soc_du(ch, mercredi), mercredi, "ABSENT")
    service.generer_semaine(ch, LUNDI, completer=True)
    planning = stockage.charger(ch, LUNDI)
    assert diffusion.statut(planning) == "modifie" and diffusion.changements(planning)
    assert diffusion.construire(ch, LUNDI, "semaine")["sujet"].startswith("[Mise à jour]")


# --------------------------------------------------------------------------- #
# Écritures atomiques
# --------------------------------------------------------------------------- #
def test_lecture_concurrente_jamais_vide(ch):
    membres = charger_equipe(ch)
    stop, vides, erreurs = threading.Event(), [], []

    def ecrire():
        while not stop.is_set():
            sauver_equipe(ch, membres)

    def lire():
        for _ in range(400):
            try:
                if len(charger_equipe(ch)) != len(NOMS):
                    vides.append(1)
            except Exception as e:  # noqa: BLE001
                erreurs.append(e)

    t = threading.Thread(target=ecrire)
    t.start()
    lire()
    stop.set()
    t.join()
    assert not vides and not erreurs


def test_sauvegardes_simultanees_d_une_semaine(ch):
    p, _ = service.generer_semaine(ch, LUNDI)
    erreurs = []

    def boucle():
        for _ in range(100):
            try:
                stockage.sauver(ch, dict(p))
            except Exception as e:  # noqa: BLE001
                erreurs.append(e)

    ts = [threading.Thread(target=boucle) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not erreurs and not list(ch.plannings.glob("*.tmp")) and not list(ch.plannings.glob(".*"))


# --------------------------------------------------------------------------- #
# Indisponibilité soudaine transactionnelle, noms validés
# --------------------------------------------------------------------------- #
def test_rattrapage_invalide_ne_modifie_rien(ch):
    service.generer_semaine(ch, LUNDI)
    mardi = LUNDI + timedelta(days=1)
    soc = soc_du(ch, mardi)
    bal = next(j["BAL"] for j in stockage.charger(ch, LUNDI)["jours"] if j["date"] == mardi.isoformat())
    for _ in range(2):  # et pas de doublon au nouvel essai
        with pytest.raises(ValueError):
            rattrapage.appliquer(ch, soc, mardi, mardi, "Imprévu", {f"{mardi}|SOC": bal}, False, [])
    assert charger_absences(ch) == [] and soc_du(ch, mardi) == soc
    with pytest.raises(ValueError, match="membre actif"):
        rattrapage.appliquer(ch, "Fantôme", mardi, mardi, "", {}, False, [])
    with pytest.raises(ValueError, match="trop longue"):
        rattrapage.apercu(ch, soc, date(1, 1, 1), date(9999, 12, 31), "")
    # Succès répété : une seule absence
    for _ in range(2):
        rattrapage.appliquer(ch, soc, mardi, mardi, "Imprévu", {}, False, [])
    assert len(charger_absences(ch)) == 1


def test_grille_refuse_un_nom_inconnu(ch):
    with pytest.raises(ValueError, match="membre actif"):
        service.modifier_cellule(ch, LUNDI, "Inconnu", LUNDI, "SOC")
    with pytest.raises(ValueError, match="membre actif"):
        service.modifier_cellule(ch, LUNDI, "<b>x</b>", LUNDI, "ABSENT")


def test_renommage_conserve_historique_et_absences(ch):
    service.generer_semaine(ch, LUNDI)
    diffusion.envoyer(ch, LUNDI, "semaine", ["x@x.fr"])
    soc = soc_du(ch, LUNDI)
    service.modifier_cellule(ch, LUNDI, soc, LUNDI + timedelta(days=7), "ABSENT")
    sauver_equipe(ch, [Membre("Nouveau" if n == soc else n) for n in NOMS])
    service.renommer_membre(ch, soc, "Nouveau")
    assert soc_du(ch, LUNDI) == "Nouveau"
    assert diffusion.statut(stockage.charger(ch, LUNDI)) == "envoye"   # suivi renommé aussi
    assert [a.nom for a in charger_absences(ch)] == ["Nouveau"]
    hist = stockage.compteurs_historique(ch, LUNDI + timedelta(weeks=1), 4)
    assert hist["SOC"]["Nouveau"] >= 1 and hist["SOC"][soc] == 0


# --------------------------------------------------------------------------- #
# Fichiers abîmés : messages clairs, /health en erreur, JSON sur l'API
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("fichier,contenu,attendu", [
    ("config.yaml", "horaires:\n\tdebut: '07:00'\n", "config.yaml illisible"),
    ("config.yaml", "horaires: {fuseau: Europe/Pari}\n", "fuseau"),
    ("config.yaml", "regles: {max_creneaux_semaine: deux}\n", "nombre"),
    ("donnees/equipe.yaml", "- a\n- b\n", "contenu inattendu"),
    ("donnees/equipe.yaml", "equipe: [{email: x@x.fr}]\n", "sans nom"),
    ("donnees/equipe.yaml", "equipe: [{nom: A, preferences: [{type: préfère, jour: Lundi}]}]\n", "préférence"),
    ("donnees/absences.yaml", "absences: [{nom: A, du: 2027-02-30}]\n", "invalide"),
    ("donnees/absences.yaml", "absences: [{nom: A, du: \"30/02/2027\"}]\n", "date invalide"),
])
def test_fichier_abime(ch, fichier, contenu, attendu):
    (ch.base / fichier).write_text(contenu, encoding="utf-8")
    with pytest.raises(DonneesInvalides, match=attendu):
        charger_reglages(ch), charger_equipe(ch), charger_absences(ch)
    app = creer_app(ch, cookie_secure=False)
    r = app.test_client().get("/health")
    assert r.status_code == 503 and r.get_json()["statut"] == "erreur"


def test_heure_sans_guillemets_et_preference_en_majuscules(ch):
    (ch.base / "config.yaml").write_text("horaires: {debut: 7:00, fin: 19:00}\n")
    assert (charger_reglages(ch).heure_debut, charger_reglages(ch).heure_fin) == ("07:00", "19:00")
    (ch.base / "donnees/equipe.yaml").write_text(
        "equipe: [{nom: A, preferences: [{type: evite, role: soc, jour: Lundi}]}]\n")
    p = charger_equipe(ch)[0].preferences[0]
    assert (p.type, p.role, p.jour) == ("evite", "SOC", "lundi")


def test_planning_abime_signale_et_ignore_pour_l_equite(ch):
    service.generer_semaine(ch, LUNDI)
    (ch.plannings / "2027-W01.json").write_text('{"semaine": "2027-W01"}')  # sans « lundi »
    erreurs = []
    stockage.lister(ch, erreurs)
    assert erreurs == ["2027-W01.json"]
    service.generer_semaine(ch, LUNDI + timedelta(weeks=1))  # ne plante plus


# --------------------------------------------------------------------------- #
# Exports : pas d'injection de formule
# --------------------------------------------------------------------------- #
def test_exports_sans_formule(ch):
    from openpyxl import load_workbook
    import io
    p = {"semaine": "2027-W02", "lundi": "2027-01-11",
         "jours": [{"date": "2027-01-11", "ferie": None, "SOC": '=HYPERLINK("http://x")', "BAL": "+cmd"}]}
    assert b"'=HYPERLINK" in en_csv(p) and b"'+cmd" in en_csv(p)
    ws = load_workbook(io.BytesIO(en_excel(p))).active
    cellules = [c for row in ws.iter_rows() for c in row if c.value and "HYPERLINK" in str(c.value)]
    assert cellules and all(c.data_type == "s" for c in cellules)


# --------------------------------------------------------------------------- #
# Web : sessions révocables, annulation, validation de l'équipe, rotation du jeton
# --------------------------------------------------------------------------- #
@pytest.fixture
def web(ch):
    securite.definir_compte(ch, "alice", "motdepasse-solide")
    app = creer_app(ch, cookie_secure=False)
    app.testing = True

    def client():
        c = app.test_client()
        c.environ_base["HTTP_X_REQUESTED_WITH"] = "OrgaSSI"
        assert c.post("/login", json={"login": "alice", "mdp": "motdepasse-solide"}).status_code == 200
        return c
    return app, client


def test_sessions_revocables(ch, web):
    app, client = web
    c1, c2 = client(), client()
    copie = c1.get_cookie("orgassi_session").value
    c1.post("/logout")
    pirate = app.test_client()
    pirate.set_cookie("orgassi_session", copie)
    assert pirate.get("/api/moi").status_code == 401           # cookie rejoué après déconnexion
    assert c2.get("/api/moi").status_code == 401               # déconnexion = toutes les sessions
    c3 = client()
    securite.supprimer_compte(ch, "alice")
    assert c3.get("/api/moi").status_code == 401               # compte supprimé


def test_annuler_la_derniere_action(ch, web):
    _, client = web
    c = client()
    sid = stockage.id_semaine(LUNDI)
    c.post(f"/api/semaine/{sid}/proposer", json={"mode": "tout"})
    avant = stockage.charger(ch, LUNDI)["jours"]
    soc = avant[0]["SOC"]
    c.post(f"/api/semaine/{sid}/cellule", json={"nom": soc, "date": LUNDI.isoformat(), "action": "ABSENT"})
    assert charger_absences(ch) and stockage.charger(ch, LUNDI)["jours"][0]["SOC"] is None
    r = c.post("/api/annuler")
    assert r.status_code == 200 and r.get_json()["semaine"] == sid
    assert charger_absences(ch) == [] and stockage.charger(ch, LUNDI)["jours"] == avant
    assert c.post("/api/annuler").status_code == 400            # rien de plus à annuler
    # Pas d'annulation si quelqu'un a modifié entre-temps
    c.post(f"/api/semaine/{sid}/cellule", json={"nom": soc, "date": LUNDI.isoformat(), "action": "LIBRE"})
    service.modifier_cellule(ch, LUNDI, "F", LUNDI + timedelta(days=4), "ABSENT")
    assert c.post("/api/annuler").status_code == 409


def test_equipe_validee_renommage_et_audit(ch, web):
    _, client = web
    c = client()
    service.generer_semaine(ch, LUNDI)
    soc = soc_du(ch, LUNDI)
    membres = c.get("/api/equipe").get_json()["membres"]
    for m in membres:
        m["ancien_nom"] = m["nom"]
    def put(**modif):
        ms = [dict(m) for m in membres]
        ms[0].update(modif)
        return c.put("/api/equipe", json={"membres": ms})
    assert put(email="a@x.fr\r\nBcc: espion@evil").status_code == 400
    assert put(sekoia_id="pas-un-uuid").status_code == 400
    assert put(nom='=HYPERLINK("x")').status_code == 400
    ms = [dict(m) for m in membres]
    i = NOMS.index(soc)
    ms[i]["nom"] = "Renommé"
    ms[i]["sekoia_id"] = "3f2b8c1e-0000-4000-8000-000000000000"
    assert c.put("/api/equipe", json={"membres": ms}).status_code == 200
    assert soc_du(ch, LUNDI) == "Renommé"
    ligne = [l for l in (ch.donnees / "audit.log").read_text().splitlines() if '"equipe"' in l][-1]
    assert "3f2b8c1e" in ligne and "Renommé" in ligne


def test_rotation_du_jeton_sekoia(ch, monkeypatch):
    monkeypatch.setenv("ORGASSI_SEKOIA_TOKEN", "n" * 40)
    monkeypatch.setenv("ORGASSI_SEKOIA_TOKEN_PRECEDENT", "a" * 40)
    c = creer_app(ch, cookie_secure=False).test_client()
    for jeton, code in (("n" * 40, 200), ("a" * 40, 200), ("z" * 40, 401)):
        assert c.get("/api/sekoia/v1/aujourdhui", headers={"Authorization": f"Bearer {jeton}"}).status_code == code
    assert c.get("/api/sekoia/v1/planning?du=9999-12-31",
                 headers={"Authorization": "Bearer " + "n" * 40}).status_code == 400
    assert '"api_sekoia"' in (ch.donnees / "audit.log").read_text()


def test_mail_refuse_sans_planning(ch, web):
    _, client = web
    r = client().post(f"/api/semaine/{stockage.id_semaine(LUNDI)}/diffusion", json={"destinataires": "e@x.fr"})
    assert r.status_code == 400 and "Aucun planning" in r.get_json()["erreur"]

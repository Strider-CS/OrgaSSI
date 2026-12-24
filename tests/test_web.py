from datetime import date

import pytest

from orgassi.config import Chemins, Membre, charger_absences, sauver_equipe
from orgassi.securite import definir_compte
from orgassi.web import creer_app

SID = "2026-W49"  # lundi 30/11/2026
NOMS = ["A", "B", "C", "D", "E", "F"]


@pytest.fixture
def client(tmp_path):
    ch = Chemins(tmp_path)
    ch.preparer()
    (tmp_path / "config.yaml").write_text("messagerie: {mode: dossier, expediteur: o@x.fr}\n"
                                          "regles: {brouillon_automatique: false}\n")
    sauver_equipe(ch, [Membre(n, f"{n.lower()}@x.fr") for n in NOMS])
    definir_compte(ch, "testeur", "motdepasse-solide")
    app = creer_app(ch, cookie_secure=False)
    app.testing = True
    c = app.test_client()
    c.environ_base["HTTP_X_REQUESTED_WITH"] = "OrgaSSI"
    assert c.post("/login", json={"login": "testeur", "mdp": "motdepasse-solide"}).status_code == 200
    c.ch = ch
    return c


def cellule(client, nom, jour, action, **extra):
    r = client.post(f"/api/semaine/{SID}/cellule", json={"nom": nom, "date": jour, "action": action, **extra})
    return r.status_code, r.get_json()


def test_page_et_etat_initial(client):
    assert client.get("/").status_code == 200
    e = client.get(f"/api/semaine/{SID}").get_json()
    assert e["planning"] is None and e["equipe"] == NOMS
    assert [c["court"] for c in e["colonnes"]] == ["Lun 30", "Mar 01", "Mer 02", "Jeu 03", "Ven 04"]
    assert client.get("/api/semaine/prochaine").status_code == 200


def test_parcours_complet(client):
    # 1. Absence saisie dans la grille avant de proposer
    code, d = cellule(client, "A", "2026-12-01", "ABSENT", motif="Congés", jusquau="2026-12-03")
    assert code == 200 and d["etat"]["cellules"]["A"]["2026-12-02"]["etat"] == "absent"

    # 2. Proposition
    e = client.post(f"/api/semaine/{SID}/proposer", json={"mode": "tout"}).get_json()["etat"]
    assert e["alertes"] == [] and e["planning"]["statut"] == "brouillon"

    # 3. Attribution manuelle : la personne remplace l'ancien titulaire
    lundi = "2026-11-30"
    soc = next(n for n in NOMS if e["cellules"][n][lundi]["etat"] == "SOC")
    autre = next(n for n in NOMS if n != "A" and e["cellules"][n][lundi]["etat"] == "libre")
    code, d = cellule(client, autre, lundi, "SOC")
    assert code == 200 and f"à la place de {soc}" in d["message"]
    assert d["etat"]["cellules"][soc][lundi]["etat"] == "libre"

    # 4. Impossible d'attribuer quelqu'un d'absent
    code, d = cellule(client, "A", "2026-12-01", "BAL")
    assert code == 400 and "indisponible" in d["erreur"]

    # 5. Marquer absente une personne attribuée → trou, puis compléter
    code, d = cellule(client, autre, lundi, "ABSENT", motif="Maladie")
    assert "à repourvoir" in d["message"]
    assert any(c["manque"] for c in d["etat"]["colonnes"])
    e = client.post(f"/api/semaine/{SID}/proposer", json={"mode": "completer"}).get_json()["etat"]
    assert not any(c["manque"] for c in e["colonnes"])

    # 6. Présent ce jour : découpe l'absence
    cellule(client, "A", "2026-12-02", "PRESENT")
    periodes = sorted((a.du, a.au) for a in charger_absences(client.ch) if a.nom == "A")
    assert periodes == [(date(2026, 12, 1), date(2026, 12, 1)), (date(2026, 12, 3), date(2026, 12, 3))]

    # 7. Mail d'organisation (un seul mail, pas d'invitations par défaut)
    ap = client.get(f"/api/semaine/{SID}/diffusion?portee=semaine").get_json()
    assert ap["sujet"].startswith("Organisation SOC / BAL – semaine 49") and ap["invitations"] is False
    assert sorted(ap["destinataires"]) == sorted(f"{n.lower()}@x.fr" for n in NOMS)
    r = client.post(f"/api/semaine/{SID}/diffusion", json={"portee": "semaine", "destinataires": "equipe@x.fr"})
    assert r.status_code == 200
    e = r.get_json()["etat"]
    assert e["planning"]["statut"] == "envoye" and e["envoi"]["changements"] == []
    assert len(list((client.ch.base / "sortie" / "mails").glob("*.eml"))) == 1
    # destinataires mémorisés
    assert client.get(f"/api/semaine/{SID}/diffusion").get_json()["destinataires"] == ["equipe@x.fr"]

    # 8. Export
    assert client.get(f"/api/semaine/{SID}/export.xlsx").status_code == 200
    assert client.get(f"/api/semaine/{SID}/export.csv").data.startswith("﻿".encode())


def test_completer_garde_les_choix(client):
    client.post(f"/api/semaine/{SID}/proposer", json={"mode": "tout"})
    cellule(client, "F", "2026-11-30", "SOC")
    cellule(client, "F", "2026-12-04", "BAL")
    e = client.post(f"/api/semaine/{SID}/proposer", json={"mode": "completer"}).get_json()["etat"]
    assert e["cellules"]["F"]["2026-11-30"]["etat"] == "SOC"
    assert e["cellules"]["F"]["2026-12-04"]["etat"] == "BAL"


def test_equipe(client):
    d = client.get("/api/equipe").get_json()
    membres = d["membres"]
    membres[0]["jours_off"] = ["mercredi"]
    membres[0]["preferences"] = [{"type": "prefere", "role": "BAL", "jour": "lundi"}]
    membres.append({"nom": "G", "email": "g@x.fr", "actif": True, "jours_off": [], "preferences": []})
    assert client.put("/api/equipe", json={"membres": membres}).status_code == 200
    e = client.get(f"/api/semaine/{SID}").get_json()
    assert "G" in e["equipe"] and e["cellules"]["A"]["2026-12-02"]["etat"] == "off"
    membres.append({"nom": "G"})
    assert client.put("/api/equipe", json={"membres": membres}).status_code == 400


def test_mail_du_mois_et_mise_a_jour(client):
    client.post(f"/api/semaine/{SID}/proposer", json={"mode": "tout"})
    ap = client.get(f"/api/semaine/{SID}/diffusion?portee=mois").get_json()
    assert ap["sujet"] == "Organisation SOC / BAL – décembre 2026"
    assert ap["html"].count("Pas encore planifiée") == 4  # S50 à S53 non planifiées
    assert "30/11" not in ap["html"]                         # lundi 30/11 hors du mois
    client.post(f"/api/semaine/{SID}/diffusion", json={"portee": "mois", "destinataires": ["e@x.fr"]})
    # Modification après envoi → statut « modifié » et mail de mise à jour
    e = client.get(f"/api/semaine/{SID}").get_json()
    jour = "2026-12-02"
    soc = next(n for n in NOMS if e["cellules"][n][jour]["etat"] == "SOC")
    autre = next(n for n in NOMS if e["cellules"][n][jour]["etat"] == "libre")
    e = cellule(client, autre, jour, "SOC")[1]["etat"]
    assert e["planning"]["statut"] == "modifie"
    assert e["envoi"]["changements"] == [f"Mercredi 02/12 – SOC : {soc} → {autre}"]
    ap = client.get(f"/api/semaine/{SID}/diffusion?portee=semaine").get_json()
    assert ap["sujet"].startswith("[Mise à jour]") and "✎" in ap["html"]


def test_indisponibilite_soudaine(client):
    client.post(f"/api/semaine/{SID}/proposer", json={"mode": "tout"})
    client.post(f"/api/semaine/{SID}/diffusion", json={"destinataires": "e@x.fr"})
    e = client.get(f"/api/semaine/{SID}").get_json()
    jour = "2026-12-01"
    soc = next(n for n in NOMS if e["cellules"][n][jour]["etat"] == "SOC")
    avant = {(n, j): e["cellules"][n][j]["etat"] for n in NOMS for j in e["cellules"][n]}

    ap = client.post("/api/rattrapage/apercu", json={"nom": soc, "du": jour, "motif": "Maladie"}).get_json()
    assert len(ap["remplacements"]) == 1
    r = ap["remplacements"][0]
    assert r["role"] == "SOC" and r["propose"] and r["propose"] != soc
    assert soc not in [o["nom"] for o in r["options"]]

    # On choisit un autre remplaçant que celui proposé
    choix = next(o["nom"] for o in r["options"] if o["nom"] != r["propose"])
    res = client.post("/api/rattrapage/appliquer", json={
        "nom": soc, "du": jour, "motif": "Maladie", "choix": {f"{jour}|SOC": choix}, "prevenir": True}).get_json()
    assert res["nb"] == 1 and "équipe prévenue" in res["message"]

    e = client.get(f"/api/semaine/{SID}").get_json()
    assert e["cellules"][soc][jour]["etat"] == "absent"
    assert e["cellules"][choix][jour]["etat"] == "SOC"
    # Le reste du planning n'a pas bougé, et l'équipe est déjà prévenue
    apres = {(n, j): e["cellules"][n][j]["etat"] for n in NOMS for j in e["cellules"][n]}
    diff = {k for k in avant if avant[k] != apres[k]}
    assert diff <= {(soc, jour), (choix, jour)}
    assert e["planning"]["statut"] == "envoye"
    mails = list((client.ch.base / "sortie" / "mails").glob("*.eml"))
    assert len(mails) == 2 and any("indisponible" in m.read_text(errors="ignore") for m in mails)


def test_export_sekoia(client):
    import json
    membres = client.get("/api/equipe").get_json()["membres"]
    for m in membres:
        m["sekoia_id"] = f"00000000-0000-4000-8000-00000000000{NOMS.index(m['nom'])}"
    client.put("/api/equipe", json={"membres": membres})
    cellule(client, "A", "2026-12-02", "ABSENT", motif="Congés")
    client.post(f"/api/semaine/{SID}/proposer", json={"mode": "tout"})

    r = client.get(f"/api/semaine/{SID}/sekoia.json?portee=semaine")
    assert r.status_code == 200 and "orgassi_planning_2026-W49.json" in r.headers["Content-Disposition"]
    exp = json.loads(r.data)
    assert exp["format"] == "orgassi-planning" and exp["version"] == 1
    assert [j["date"] for j in exp["jours"]] == ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
    mer = exp["jours"][2]
    assert mer["statut"] == "planifie" and mer["soc"]["sekoia_id"].startswith("00000000-")
    assert {"nom": "A"} in mer["absents"]  # sans motif (minimisation)
    assert "A" not in [d["nom"] for d in mer["disponibles"]]

    # Mois : seuls les jours ouvrés de décembre, férié et semaines non planifiées signalés
    res = client.get(f"/api/semaine/{SID}/sekoia?portee=mois").get_json()
    assert res["jours"][0]["date"] == "2026-12-01" and res["jours"][-1]["date"] == "2026-12-31"
    assert len(res["jours"]) == 23
    noel = next(j for j in res["jours"] if j["date"] == "2026-12-25")
    assert noel["statut"] == "ferie"
    assert any("sans planning" in m for m in res["manques"])
    csv = client.get(f"/api/semaine/{SID}/sekoia.csv?portee=mois").data.decode("utf-8-sig")
    assert csv.splitlines()[0] == "date;statut;role;nom;email;sekoia_id;absents"


def test_api_local_runner(client, monkeypatch):
    jeton = "j" * 40
    monkeypatch.setenv("ORGASSI_SEKOIA_TOKEN", jeton)
    client.post(f"/api/semaine/{SID}/proposer", json={"mode": "tout"})
    runner = client.application.test_client()  # pas de session : uniquement le jeton
    auth = {"Authorization": f"Bearer {jeton}"}

    assert runner.get("/api/sekoia/v1/maintenant").status_code == 401
    r = runner.get("/api/sekoia/v1/maintenant?a=2026-12-01T10:30:00+01:00", headers=auth).get_json()
    assert r["format"] == "orgassi-maintenant" and r["en_service"] is True and r["raison"] is None
    assert r["soc"]["nom"] in NOMS and r["soc"]["email"].endswith("@x.fr")
    assert r["jour"]["creneau"] == {"debut": "2026-12-01T07:00:00+01:00", "fin": "2026-12-01T19:00:00+01:00"}

    def raison(instant):
        return runner.get(f"/api/sekoia/v1/maintenant?a={instant}", headers=auth).get_json()["raison"]
    assert raison("2026-12-01T19:00:00%2B01:00") == "hors_horaires"
    assert raison("2026-12-01T05:59:00Z") == "hors_horaires"      # 06:59 à Paris
    assert raison("2026-12-05T10:00:00%2B01:00") == "week-end"
    assert raison("2026-12-25T10:00:00%2B01:00") == "ferie"
    assert raison("2026-12-08T10:00:00%2B01:00") == "non_planifie"
    assert runner.get("/api/sekoia/v1/maintenant?a=2026-12-01T10:30", headers=auth).status_code == 400

    # Filtrage par adresse (adresse du local runner)
    monkeypatch.setenv("ORGASSI_SEKOIA_IPS", "10.1.2.3, 192.168.50.0/24")
    assert runner.get("/api/sekoia/v1/maintenant", headers=auth).status_code == 403  # 127.0.0.1
    ok = runner.get("/api/sekoia/v1/maintenant", headers=auth, environ_base={"REMOTE_ADDR": "192.168.50.7"})
    assert ok.status_code == 200


def test_boite_a_idees(client):
    d = client.get("/api/idees").get_json()
    assert d["idees"] == [] and "bug" in d["categories"]
    assert client.post("/api/idees", json={"titre": "x"}).status_code == 400
    d = client.post("/api/idees", json={"titre": "Vue mensuelle", "description": "Voir le mois", "categorie": "fonctionnalite"}).get_json()
    i = d["idees"][0]
    assert i["auteur"] == "testeur" and i["nb_votes"] == 1 and i["ai_vote"] and i["a_moi"]
    client.post("/api/idees", json={"titre": "Autre idée"})
    # retirer son vote : l'idée la plus soutenue passe en tête
    d = client.post(f"/api/idees/{i['id']}/vote").get_json()
    assert [x["titre"] for x in d["idees"]] == ["Autre idée", "Vue mensuelle"]
    d = client.put(f"/api/idees/{i['id']}", json={"statut": "fait", "reponse": "Livré en 1.2"}).get_json()
    fait = next(x for x in d["idees"] if x["id"] == i["id"])
    assert fait["statut"] == "fait" and fait["reponse"] == "Livré en 1.2" and d["idees"][-1]["id"] == i["id"]
    assert client.put(f"/api/idees/{i['id']}", json={"statut": "?"}).status_code == 400
    assert client.post("/api/idees/999/vote").status_code == 404

    # seul l'auteur supprime
    from orgassi import idees
    autre = idees.ajouter(client.ch, "quelqu_un", "Son idée")
    assert client.delete(f"/api/idees/{autre['id']}").status_code == 403
    assert client.delete(f"/api/idees/{i['id']}").status_code == 200
    assert "idee_supprimee" in (client.ch.donnees / "audit.log").read_text()

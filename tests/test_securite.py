import json
from datetime import date, timedelta

import pytest

from orgassi.config import Absence, Chemins, Membre, charger_absences, sauver_absences, sauver_equipe
from orgassi.securite import definir_compte, purger, verifier_identifiants
from orgassi.web import creer_app


@pytest.fixture
def app_ch(tmp_path, monkeypatch):
    monkeypatch.setenv("ORGASSI_SEKOIA_TOKEN", "x" * 40)
    ch = Chemins(tmp_path)
    ch.preparer()
    (tmp_path / "config.yaml").write_text("regles: {brouillon_automatique: false}\n")
    sauver_equipe(ch, [Membre(n, sekoia_id=f"id-{n}") for n in "ABCDEF"])
    definir_compte(ch, "alice", "un-mot-de-passe-long")
    app = creer_app(ch, cookie_secure=False)
    app.testing = True
    return app, ch


def connecter(c, mdp="un-mot-de-passe-long"):
    return c.post("/login", json={"login": "alice", "mdp": mdp}, headers={"X-Requested-With": "OrgaSSI"})


def test_acces_refuse_sans_session(app_ch):
    c = app_ch[0].test_client()
    assert c.get("/").status_code == 302 and c.get("/").headers["Location"].endswith("/login")
    assert c.get("/api/semaine/prochaine").status_code == 401
    assert c.get("/login").status_code == 200 and c.get("/health").status_code == 200


def test_connexion_et_csrf(app_ch):
    c = app_ch[0].test_client()
    assert c.post("/login", json={"login": "alice", "mdp": "un-mot-de-passe-long"}).status_code == 403  # sans en-tête
    assert connecter(c, "mauvais").status_code == 401
    assert connecter(c).status_code == 200
    assert c.get("/api/semaine/prochaine").status_code == 200
    # Écriture sans l'en-tête anti-CSRF ou depuis une autre origine : refusée
    assert c.post("/api/semaine/prochaine/proposer", json={}).status_code == 403
    r = c.post("/api/semaine/prochaine/proposer", json={},
               headers={"X-Requested-With": "OrgaSSI", "Origin": "https://evil.example"})
    assert r.status_code == 403
    assert c.post("/api/semaine/prochaine/proposer", json={}, headers={"X-Requested-With": "OrgaSSI"}).status_code == 200
    # En-têtes de sécurité
    r = c.get("/")
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    # Journal d'audit
    actions = [json.loads(l)["action"] for l in (app_ch[1].donnees / "audit.log").read_text().splitlines()]
    assert actions == ["connexion_echec", "connexion", "proposer"]
    # Déconnexion
    c.post("/logout", headers={"X-Requested-With": "OrgaSSI"})
    assert c.get("/api/semaine/prochaine").status_code == 401


def test_limitation_tentatives(app_ch):
    c = app_ch[0].test_client()
    for _ in range(5):
        assert connecter(c, "mauvais").status_code == 401
    assert connecter(c).status_code == 429  # même le bon mot de passe est bloqué


def test_cookie_de_session(tmp_path):
    ch = Chemins(tmp_path)
    ch.preparer()
    definir_compte(ch, "bob", "un-mot-de-passe-long")
    c = creer_app(ch, cookie_secure=True).test_client()
    r = c.post("https://localhost/login", json={"login": "bob", "mdp": "un-mot-de-passe-long"},
               headers={"X-Requested-With": "OrgaSSI"})
    cookie = r.headers["Set-Cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie


def test_api_sekoia_par_jeton(app_ch):
    c = app_ch[0].test_client()
    assert c.get("/api/sekoia/v1/aujourdhui").status_code == 401
    assert c.get("/api/sekoia/v1/aujourdhui", headers={"Authorization": "Bearer faux"}).status_code == 401
    r = c.get("/api/sekoia/v1/planning?du=2026-12-01&au=2026-12-04", headers={"Authorization": "Bearer " + "x" * 40})
    assert r.status_code == 200 and len(r.get_json()["jours"]) == 4
    # le jeton Sekoia ne donne accès à rien d'autre
    assert c.get("/api/semaine/prochaine", headers={"Authorization": "Bearer " + "x" * 40}).status_code == 401


def test_mots_de_passe(tmp_path):
    ch = Chemins(tmp_path)
    with pytest.raises(ValueError):
        definir_compte(ch, "court", "trop-court")
    definir_compte(ch, "Carol", "un-mot-de-passe-long")
    assert verifier_identifiants(ch, "carol", "un-mot-de-passe-long")
    assert not verifier_identifiants(ch, "carol", "autre-mot-de-passe")
    assert "un-mot-de-passe-long" not in (ch.donnees / "utilisateurs.yaml").read_text()


def test_minimisation_et_purge(tmp_path):
    ch = Chemins(tmp_path)
    ch.preparer()
    auj = date(2026, 12, 1)
    sauver_absences(ch, [Absence("A", date(2025, 6, 1), date(2025, 6, 2), "Congés"),     # > 12 mois
                         Absence("B", date(2026, 11, 3), date(2026, 11, 3), "Maladie")])  # motif sensible
    abs_ = charger_absences(ch)
    assert abs_[1].motif == "Indisponible"  # neutralisé dès l'enregistrement
    bilan = purger(ch, 12, aujourd_hui=auj)
    assert bilan["absences"] == 1 and [a.nom for a in charger_absences(ch)] == ["B"]

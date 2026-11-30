from collections import Counter
from datetime import date, timedelta
from email import message_from_bytes
from email import policy

import pytest

from orgassi import stockage
from orgassi.config import Absence, Chemins, Membre, Preference, Reglages, sauver_absences, sauver_equipe
from orgassi.jours_feries import ferie, paques
from orgassi.notification import MessagerieDossier, executer_envoi, preparer_envoi
from orgassi.planificateur import Contexte, charges_semaine, generer, verifier
from orgassi.service import generer_semaine

LUNDI = date(2026, 11, 30)
NOMS = ["A", "B", "C", "D", "E", "F"]


def ctx(absences=(), membres=None, historique=None, lundi=LUNDI, reglages=None):
    membres = membres or [Membre(n, f"{n.lower()}@x.fr") for n in NOMS]
    return Contexte(lundi, membres, list(absences), reglages or Reglages(),
                    historique or {"SOC": Counter(), "BAL": Counter()})


def test_paques_et_feries():
    assert paques(2026) == date(2026, 4, 5)
    assert paques(2027) == date(2027, 3, 28)
    assert ferie(date(2026, 5, 14)) == "Ascension"
    assert ferie(date(2026, 5, 25)) == "Lundi de Pentecôte"
    assert ferie(date(2026, 5, 25), ignores=["Lundi de Pentecôte"]) is None
    assert ferie(date(2026, 12, 24), supplementaires=[date(2026, 12, 24)])
    assert ferie(date(2026, 12, 2)) is None


def test_regles_de_base():
    c = ctx()
    p = generer(c)
    assert verifier(p, c) == []
    for j in p["jours"]:
        assert j["SOC"] and j["BAL"] and j["SOC"] != j["BAL"]
    charge = Counter(j[r] for j in p["jours"] for r in ("SOC", "BAL"))
    assert max(charge.values()) <= 2 and len(charge) == 6


def test_absences_et_jours_off_respectes():
    membres = [Membre(n) for n in NOMS]
    membres[2].jours_off = ["mercredi"]
    c = ctx(absences=[Absence("A", LUNDI, LUNDI + timedelta(days=4))], membres=membres)
    p = generer(c)
    assert verifier(p, c) == []
    assert all("A" not in (j["SOC"], j["BAL"]) for j in p["jours"])
    assert "C" not in (p["jours"][2]["SOC"], p["jours"][2]["BAL"])


def test_preferences():
    membres = [Membre(n) for n in NOMS]
    membres[0].preferences = [Preference("prefere", "BAL", "lundi")]
    membres[1].preferences = [Preference("evite", "SOC")]
    c = ctx(membres=membres)
    p = generer(c)
    assert p["jours"][0]["BAL"] == "A"
    assert all(j["SOC"] != "B" for j in p["jours"])


def test_ferie_sans_attribution():
    c = ctx(lundi=date(2026, 5, 11))  # jeudi 14/05 = Ascension
    p = generer(c)
    jeudi = p["jours"][3]
    assert jeudi["ferie"] == "Ascension" and jeudi["SOC"] is None and jeudi["BAL"] is None
    assert verifier(p, c) == []


def test_alerte_si_moins_de_deux_dispos():
    abs_ = [Absence(n, LUNDI, LUNDI) for n in NOMS[:5]]
    c = ctx(absences=abs_)
    p = generer(c)
    assert p["jours"][0]["SOC"] == "F" and p["jours"][0]["BAL"] is None
    assert any(a["niveau"] == "erreur" and "1 personne" in a["message"] for a in verifier(p, c))


def test_verifier_correction_manuelle():
    c = ctx(absences=[Absence("A", LUNDI, LUNDI)])
    p = generer(c)
    p["jours"][0]["SOC"] = "A"
    p["jours"][1]["BAL"] = p["jours"][1]["SOC"]
    msgs = " ".join(a["message"] for a in verifier(p, c))
    assert "indisponible" in msgs and "à la fois SOC et BAL" in msgs


def test_equite_sur_plusieurs_semaines(tmp_path):
    ch = Chemins(tmp_path)
    ch.preparer()
    (tmp_path / "config.yaml").write_text("regles: {semaines_historique: 52}\n")
    sauver_equipe(ch, [Membre(n) for n in NOMS])
    sauver_absences(ch, [Absence("A", date(2027, 1, 4), date(2027, 1, 15))])
    lundi = date(2027, 1, 4)
    for _ in range(12):
        generer_semaine(ch, lundi)
        lundi += timedelta(weeks=1)
    h = stockage.compteurs_historique(ch, lundi, 52)
    for r in ("SOC", "BAL"):
        assert max(h[r].values()) - min(h[r][n] for n in NOMS) <= 2, h


def test_envoi_differentiel(tmp_path):
    c = ctx()
    p = generer(c)
    reg = Reglages(messagerie={"expediteur": "orga@x.fr"})
    actions, avert = preparer_envoi(p, c.membres, reg, [])
    assert not avert
    assert [a.type for a in actions].count("invitation") == 10
    assert actions[0].type == "recap"
    transport = MessagerieDossier(tmp_path)
    executer_envoi(p, actions, transport)
    assert len(list(tmp_path.glob("*.eml"))) == 11

    # Rien n'a changé : rien à envoyer
    assert preparer_envoi(p, c.membres, reg, [])[0] == []

    # Réattribution manuelle : annulation + nouvelle invitation + récap de mise à jour
    ancien = p["jours"][0]["SOC"]
    nouveau = next(n for n in NOMS if n not in (ancien, p["jours"][0]["BAL"]))
    p["jours"][0]["SOC"] = nouveau
    actions, _ = preparer_envoi(p, c.membres, reg, [])
    assert [a.type for a in actions] == ["recap", "annulation", "invitation"]
    inv = message_from_bytes(bytes(actions[2].message), policy=policy.default)
    ics = next(part for part in inv.walk() if part.get_content_type() == "text/calendar").get_content()
    assert "METHOD:REQUEST" in ics and "SEQUENCE:1" in ics
    assert "DTSTART:20261130T060000Z" in ics  # 7h Paris = 6h UTC en hiver
    assert "[Mise à jour]" in actions[0].message["Subject"]

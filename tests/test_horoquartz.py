from datetime import date
from pathlib import Path

import pytest

from orgassi.config import Absence, Chemins, Membre, charger_absences, charger_equipe, sauver_absences, sauver_equipe
from orgassi.horoquartz import Evenement, Export, est_disponible, jetons, lire_pdf, nom_affichage
from orgassi.import_absences import apercu, appliquer, ajouter_membres, correspondre

D = lambda j: date(2026, 12, j)  # noqa: E731
PDF_EXEMPLE = Path(__file__).resolve().parent.parent / "Planning équipe-2.pdf"


@pytest.fixture
def ch(tmp_path):
    c = Chemins(tmp_path)
    c.preparer()
    sauver_equipe(c, [Membre("Jean Dupont"), Membre("Marie Durand"), Membre("Paul Martin", horoquartz="MARTIN P.")])
    return c


def export(*evts, personnes=("DUPONT JEAN", "DURAND MARIE", "MARTIN P.")):
    return Export(D(1), D(31), "DUPONT JEAN", list(personnes), list(evts))


def test_libelles():
    dispo = ["TÉLÉTRAVAIL", "CONSIGNE", "FÉRIÉ"]
    assert est_disponible("TÉLÉTRAVAIL RÉG...", dispo)
    assert est_disponible("CONSIGNE", dispo)
    assert not est_disponible("CONGÉ PAYÉ", dispo)
    assert not est_disponible("JFO", dispo)
    assert not est_disponible("ABSENCE", dispo)
    assert jetons("DUPONT JEAN") == jetons("Jean Dupont")
    assert nom_affichage("LE GALL ANNE") == "Anne Le Gall"


def test_correspondance(ch):
    corr = correspondre(["DUPONT JEAN", "MARTIN P.", "INCONNU BOB"], charger_equipe(ch))
    assert corr == {"DUPONT JEAN": "Jean Dupont", "MARTIN P.": "Paul Martin", "INCONNU BOB": None}


def test_import_puis_reimport(ch):
    # Une absence manuelle ne doit jamais être touchée
    sauver_absences(ch, [Absence("Marie Durand", D(10), D(10), "Formation")])
    e1 = export(
        Evenement("DUPONT JEAN", "CONGÉ PAYÉ", [D(4)]),
        Evenement("DUPONT JEAN", "CONGÉ PAYÉ", [D(7), D(8)]),           # enjambe le week-end
        Evenement("DUPONT JEAN", "TÉLÉTRAVAIL RÉG...", [D(9)]),          # disponible
        Evenement("DURAND MARIE", "ABSENCE", [D(21), D(22)]),
    )
    ap = apercu(ch, e1)
    assert ap.non_reconnus == []
    assert {c["nom"]: c["ajouts"] for c in ap.changements} == {
        "Jean Dupont": ["04/12 → 08/12"], "Marie Durand": ["21/12 → 22/12"]}
    appliquer(ch, ap)
    abs_ = charger_absences(ch)
    assert Absence("Jean Dupont", D(4), D(8), "Congé payé", "horoquartz") in abs_
    assert Absence("Marie Durand", D(10), D(10), "Formation") in abs_

    # Réimport : le congé du 07-08 a été annulé dans Horoquartz
    e2 = export(Evenement("DUPONT JEAN", "CONGÉ PAYÉ", [D(4)]),
                Evenement("DURAND MARIE", "ABSENCE", [D(21), D(22)]))
    ap = apercu(ch, e2)
    assert ap.changements == [{"nom": "Jean Dupont", "ajouts": [], "retraits": ["07/12 → 08/12"]}]
    appliquer(ch, ap)
    abs_ = charger_absences(ch)
    assert [a for a in abs_ if a.nom == "Jean Dupont"] == [Absence("Jean Dupont", D(4), D(4), "Congé payé", "horoquartz")]
    assert Absence("Marie Durand", D(10), D(10), "Formation") in abs_

    # Troisième import identique : rien à faire
    assert apercu(ch, e2).changements == []


def test_non_reconnus_ajoutes(ch):
    e = export(Evenement("NOUVEAU LUC", "ABSENCE", [D(3)]), personnes=["NOUVEAU LUC"])
    assert apercu(ch, e).non_reconnus == ["NOUVEAU LUC"]
    assert ajouter_membres(ch, ["NOUVEAU LUC"]) == ["Luc Nouveau"]
    ap = apercu(ch, e)
    assert ap.non_reconnus == [] and ap.changements[0]["nom"] == "Luc Nouveau"


@pytest.mark.skipif(not PDF_EXEMPLE.exists(), reason="export d'exemple absent")
def test_lecture_pdf_exemple():
    e = lire_pdf(PDF_EXEMPLE.read_bytes())
    assert (e.debut, e.fin) == (D(1), D(31)) and len(e.personnes) == 6
    conges = [v for v in e.evenements if v.libelle == "CONGÉ PAYÉ"]
    assert len(conges) == 1 and conges[0].jours == [D(28), D(29), D(30), D(31)]
    assert any(v.signale for v in e.evenements)
    assert all(not v.demi_journee for v in e.evenements)


def test_absence_annulee_ignoree(ch):
    e = export(Evenement("DUPONT JEAN", "ABSENCE", [D(1)], signale=True),
               Evenement("DURAND MARIE", "ABSENCE", [D(2)], signale=True),
               Evenement("DURAND MARIE", "ABSENCE", [D(2)]))
    ap = apercu(ch, e)
    assert {c["nom"]: c["ajouts"] for c in ap.changements} == {"Marie Durand": ["02/12"]}
    assert any("annulée" in v for v in ap.a_verifier)

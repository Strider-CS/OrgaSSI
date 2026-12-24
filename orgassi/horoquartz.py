"""Lecture de l'export PDF « Édition du planning d'équipe » d'eTemptation (Horoquartz).

Le PDF est une grille : une ligne par personne, une colonne par jour. Chaque
événement (absence, congé, télétravail…) est une barre colorée portant un
libellé ; l'étendue horizontale de la barre donne les jours couverts.

Selon qui imprime, les libellés diffèrent : l'auteur voit le détail de ses
propres événements (CONGÉ PAYÉ, JFO, TÉLÉTRAVAIL…), les collègues apparaissent
avec des libellés génériques (ABSENCE, CONSIGNE). La classification
absent / disponible est donc configurable (config.yaml → horoquartz).
"""
from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

MOIS = {"janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
        "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
        "décembre": 12, "decembre": 12}

# Libellés qui n'empêchent pas de tenir SOC / BAL (comparaison par préfixe, sans accents)
DISPONIBLES_DEFAUT = ["TELETRAVAIL", "CONSIGNE", "FORFAIT JOUR", "REPOS WEEK-END", "REPOS WEEK END",
                      "FERIE", "PRESENCE"]


def normaliser(texte: str) -> str:
    t = unicodedata.normalize("NFKD", texte)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip().upper()


def _icone(c: str) -> bool:
    return 0xE000 <= ord(c) <= 0xF8FF or ord(c) >= 0xF0000


@dataclass
class Evenement:
    personne: str          # nom tel qu'écrit dans Horoquartz (ex. « DUPONT JEAN »)
    libelle: str           # ex. « ABSENCE », « CONGÉ PAYÉ »
    jours: list[date]
    demi_journee: bool = False
    signale: bool = False  # libellé accompagné d'une icône (demande annulée / refusée…)


@dataclass
class Export:
    debut: date
    fin: date
    imprime_par: str | None
    personnes: list[str]
    evenements: list[Evenement] = field(default_factory=list)


class FormatInconnu(ValueError):
    pass


def _couleur_utile(o) -> bool:
    c = tuple(o.get("non_stroking_color") or ())
    return bool(o.get("fill")) and c not in ((0, 0, 0), (0.0, 0.0, 0.0), (0,), (0.0,))


PAGES_MAX = 20
TAILLE_MAX = 10 * 1024 * 1024


def lire_pdf(source) -> Export:
    import pdfplumber  # import local : dépendance chargée seulement si on importe

    if isinstance(source, (bytes, bytearray)):
        if len(source) > TAILLE_MAX:
            raise FormatInconnu("PDF trop volumineux (10 Mo maximum).")
        source = io.BytesIO(source)
    try:
        pdf = pdfplumber.open(source)
    except Exception as e:  # noqa: BLE001
        raise FormatInconnu(f"PDF illisible : {e}") from e

    with pdf:
        if not pdf.pages or len(pdf.pages) > PAGES_MAX:
            raise FormatInconnu(f"PDF inattendu : {len(pdf.pages)} page(s) (un planning d'équipe en compte "
                                f"quelques-unes, {PAGES_MAX} au maximum).")
        texte_p1 = pdf.pages[0].extract_text() or ""
        if "planning d'équipe" not in texte_p1.lower() and "planning d’équipe" not in texte_p1.lower():
            raise FormatInconnu("Ce PDF ne ressemble pas à une « Édition du planning d'équipe » eTemptation.")
        m = re.search(r"(" + "|".join(MOIS) + r")\s+(\d{4})", texte_p1, re.IGNORECASE)
        if not m:
            raise FormatInconnu("Mois de l'export introuvable dans l'en-tête.")
        mois, annee = MOIS[m.group(1).lower()], int(m.group(2))
        auteur = re.search(r"imprimé par\s+(.+)", texte_p1)
        imprime_par = auteur.group(1).strip() if auteur else None

        personnes, evenements, tous_jours = [], [], []
        for page in pdf.pages:
            p_pers, p_evts, p_jours = _lire_page(page, mois, annee, imprime_par)
            personnes += [p for p in p_pers if p not in personnes]
            evenements += p_evts
            tous_jours += p_jours
    if not tous_jours or not personnes:
        raise FormatInconnu("Aucune personne ou aucun jour trouvé dans le PDF.")
    return Export(min(tous_jours), max(tous_jours), imprime_par, personnes, evenements)


def _lire_page(page, mois, annee, imprime_par):
    mots = page.extract_words(keep_blank_chars=True, extra_attrs=["size"])

    # 1. Colonnes : numéros de jour (01..31) alignés sur une même ligne, suivis de LUN./MAR./…
    abrev = {"LUN.", "MAR.", "MER.", "JEU.", "VEN.", "SAM.", "DIM."}
    lignes_abrev = [w for w in mots if w["text"].strip() in abrev]
    if not lignes_abrev:
        return [], [], []
    y_abrev = min(w["top"] for w in lignes_abrev)
    nums = sorted((w for w in mots if re.fullmatch(r"\d{2}", w["text"].strip())
                   and 0 < y_abrev - w["top"] < 8), key=lambda w: w["x0"])
    colonnes, m, a, prec = [], mois, annee, 0
    for w in nums:
        n = int(w["text"])
        if n < prec:  # passage au mois suivant
            m, a = (1, a + 1) if m == 12 else (m + 1, a)
        prec = n
        colonnes.append(((w["x0"] + w["x1"]) / 2, date(a, m, n)))
    if not colonnes:
        return [], [], []
    largeur_col = (colonnes[-1][0] - colonnes[0][0]) / max(1, len(colonnes) - 1)
    x_grille = colonnes[0][0] - largeur_col / 2
    haut_grille = y_abrev + 4

    # 2. Lignes : noms à gauche de la grille
    lignes = []
    for w in mots:
        if w["x1"] < x_grille and w["top"] > haut_grille and w["text"].strip():
            t = w["text"].strip()
            if t == "(moi)":
                continue
            if "(" in t and imprime_par:  # « (moi) » superposé au nom de l'auteur
                t = imprime_par
            if re.search(r"[A-Za-zÀ-ÿ]{2,}", t):
                lignes.append((w["top"], t))
    lignes.sort()
    if not lignes:
        return [], [], [c[1] for c in colonnes]
    pied = next((w["top"] for w in mots if w["text"].startswith("eTemptation")), page.height)

    def personne_de(y):
        cand = [n for top, n in lignes if top - 3 <= y]
        return cand[-1] if cand else None

    # 3. Événements : libellés en majuscules posés sur une barre colorée
    formes = [o for o in list(page.rects) + list(page.curves)
              if (o["x1"] - o["x0"]) >= 4 and (o["x1"] - o["x0"]) < (page.width * 0.6)]
    icones = [w for w in mots if w["text"].strip() and all(_icone(c) for c in w["text"].strip())]

    def icone_devant(w) -> bool:
        cy = (w["top"] + w["bottom"]) / 2
        return any(abs((i["top"] + i["bottom"]) / 2 - cy) < 1.5 and -0.5 <= w["x0"] - i["x1"] < 3 for i in icones)

    evenements = []
    for w in mots:
        brut = w["text"].strip()
        if w["x0"] < x_grille or not (haut_grille < w["top"] < pied):
            continue
        signale = any(_icone(c) for c in brut) or icone_devant(w)
        libelle = "".join(c for c in brut if not _icone(c)).strip()
        if not libelle or libelle != libelle.upper() or not re.search(r"[A-ZÀ-Ý]{2,}", libelle):
            continue
        cx, cy = (w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2
        conteneurs = [o for o in formes
                      if o["x0"] - .2 <= cx <= o["x1"] + .2 and o["top"] - .2 <= cy <= o["bottom"] + .2
                      and (_couleur_utile(o) or signale)]
        if not conteneurs:
            continue
        barre = min(conteneurs, key=lambda o: (o["x1"] - o["x0"]) * (o["bottom"] - o["top"]))
        jours = [d for x, d in colonnes if barre["x0"] - 1 <= x <= barre["x1"] + 1]
        nom = personne_de(cy)
        if not jours or not nom:
            continue
        evenements.append(Evenement(
            personne=nom, libelle=libelle, jours=jours,
            demi_journee=(barre["x1"] - barre["x0"]) < 0.6 * largeur_col, signale=signale))
    return [n for _, n in lignes], evenements, [c[1] for c in colonnes]


# --------------------------------------------------------------------------- #
# Classification et correspondance des noms
# --------------------------------------------------------------------------- #
def est_disponible(libelle: str, disponibles: list[str]) -> bool:
    n = normaliser(libelle).rstrip(".").rstrip()
    return any(n.startswith(normaliser(d)) for d in disponibles)


def jetons(nom: str) -> frozenset[str]:
    return frozenset(t for t in re.split(r"[\s\-']+", normaliser(nom)) if t)


def nom_affichage(nom_hq: str) -> str:
    """« DUPONT JEAN » → « Jean Dupont » (dernier mot = prénom)."""
    parts = nom_hq.split()
    if len(parts) < 2:
        return nom_hq.title()
    return f"{parts[-1].title()} {' '.join(parts[:-1]).title()}"


def libelle_affichage(libelle: str) -> str:
    t = libelle.rstrip(".").strip()
    return t if len(t) <= 4 else t.capitalize()

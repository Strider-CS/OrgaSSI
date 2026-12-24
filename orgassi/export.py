"""Export du planning en Excel et CSV."""
from __future__ import annotations

import csv
import io
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from .config import JOURS, ROLES
from .planificateur import charges_semaine


def neutraliser(v):
    """Empêche l'interprétation d'une valeur comme formule par Excel / LibreOffice (« CSV injection »)."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def lignes(planning: dict) -> list[dict]:
    res = []
    for j in planning["jours"]:
        d = date.fromisoformat(j["date"])
        res.append({
            "Date": d.strftime("%d/%m/%Y"),
            "Jour": JOURS[d.weekday()].capitalize(),
            "SOC": neutraliser(j.get("SOC") or ""),
            "BAL": neutraliser(j.get("BAL") or ""),
            "Remarque": f"Férié : {j['ferie']}" if j.get("ferie") else "",
        })
    return res


def en_csv(planning: dict) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["Date", "Jour", "SOC", "BAL", "Remarque"], delimiter=";")
    w.writeheader()
    w.writerows(lignes(planning))
    return buf.getvalue().encode("utf-8-sig")  # BOM : ouverture correcte dans Excel


def en_excel(planning: dict, alertes: list[dict] = ()) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = planning["semaine"]
    entete_fill = PatternFill("solid", fgColor="1F3A5F")
    ferie_fill = PatternFill("solid", fgColor="E7E6E6")
    vide_fill = PatternFill("solid", fgColor="F8D7DA")
    fin = Side(style="thin", color="BFBFBF")
    bord = Border(left=fin, right=fin, top=fin, bottom=fin)

    ws["A1"] = f"Planning SOC / BAL — semaine {planning['semaine']}"
    ws["A1"].font = Font(bold=True, size=14)
    cols = ["Date", "Jour", "SOC", "BAL", "Remarque"]
    for i, c in enumerate(cols, 1):
        cell = ws.cell(row=3, column=i, value=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = entete_fill
        cell.alignment = Alignment(horizontal="center")
        cell.border = bord
    for r, l in enumerate(lignes(planning), 4):
        for i, c in enumerate(cols, 1):
            cell = ws.cell(row=r, column=i, value=l[c])
            cell.data_type = "s"  # jamais une formule
            cell.border = bord
            if l["Remarque"]:
                cell.fill = ferie_fill
            elif c in ROLES and not l[c]:
                cell.fill = vide_fill
    for col, larg in zip("ABCDE", (12, 11, 22, 22, 30)):
        ws.column_dimensions[col].width = larg

    # Récap charges
    ligne = 4 + len(planning["jours"]) + 1
    ws.cell(row=ligne, column=1, value="Charge de la semaine").font = Font(bold=True)
    ch = charges_semaine(planning)
    noms = sorted(set(ch["SOC"]) | set(ch["BAL"]))
    for k, nom in enumerate(noms, ligne + 1):
        ws.cell(row=k, column=1, value=neutraliser(nom)).data_type = "s"
        ws.cell(row=k, column=3, value=f"SOC : {ch['SOC'][nom]}")
        ws.cell(row=k, column=4, value=f"BAL : {ch['BAL'][nom]}")

    if alertes:
        ws2 = wb.create_sheet("Alertes")
        ws2.append(["Niveau", "Message"])
        for a in alertes:
            ws2.append([a["niveau"], a["message"]])
        ws2.column_dimensions["B"].width = 90

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

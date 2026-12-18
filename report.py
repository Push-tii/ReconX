"""Writes the reconciliation report as a formatted Excel workbook (formulas, not pasted totals)."""
from __future__ import annotations

import io
from datetime import datetime

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from .engine import (STATUS_DUPLICATE, STATUS_MATCHED, STATUS_MISMATCH, STATUS_MISSING_2B,
                     STATUS_MISSING_PR, STATUS_MULTI, ReconResult)

FONT = "Arial"
INK = "1C2A44"
STATUS_FILL = {
    STATUS_MATCHED: "DCEFE4", STATUS_MISMATCH: "FBEBCB", STATUS_MULTI: "F6D3B5",
    STATUS_MISSING_PR: "F4D2D2", STATUS_MISSING_2B: "F4D2D2", STATUS_DUPLICATE: "E3DAF0",
}
THIN = Side(style="thin", color="C9D2DE")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor=INK)
HEAD_FONT = Font(name=FONT, bold=True, color="FFFFFF", size=10)
BODY = Font(name=FONT, size=10)
INR = '₹#,##0.00;[Red]-₹#,##0.00;"-"'

DETAIL_COLS = [
    ("Status", "status", 26), ("Mismatch Fields", "fields", 26), ("Reason", "reason", 70),
    ("Vendor", "vendor", 26), ("GSTIN (2B)", "gstin_2b", 18), ("GSTIN (Books)", "gstin_pr", 18),
    ("Invoice No (2B)", "invoice_2b", 16), ("Invoice No (Books)", "invoice_pr", 16),
    ("Invoice Date (2B)", "date_2b", 13), ("Invoice Date (Books)", "date_pr", 13),
    ("GST Amount (2B) ₹", "gst_2b", 15), ("GST Amount (Books) ₹", "gst_pr", 15),
    ("GST Difference ₹", None, 15), ("Match Method", "match_type", 26),
    ("2B Row", "row_2b", 8), ("Books Row", "row_pr", 9),
]


def _header(ws, row, labels, widths=None):
    for c, lab in enumerate(labels, 1):
        cell = ws.cell(row=row, column=c, value=lab)
        cell.fill, cell.font, cell.border = HEAD_FILL, HEAD_FONT, BOX
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        if widths:
            ws.column_dimensions[cell.column_letter].width = widths[c - 1]


def build_report(res: ReconResult, cycle_label: str = "") -> bytes:
    d = res.df.copy()
    d["vendor"] = d["vendor_2b"].where(d["vendor_2b"] != "", d["vendor_pr"])
    d["fields"] = d["mismatch_fields"].map(lambda f: ", ".join(f) if f else "")
    wb = Workbook()

    # ---------------- Details ----------------
    det = wb.active
    det.title = "Details"
    _header(det, 1, [c[0] for c in DETAIL_COLS], [c[2] for c in DETAIL_COLS])
    det.row_dimensions[1].height = 30
    n = len(d)
    for r, rec in enumerate(d.itertuples(index=False), start=2):
        rec = rec._asdict()
        for c, (_, key, _) in enumerate(DETAIL_COLS, 1):
            if key is None:   # GST difference formula
                v = f'=IF(AND(ISNUMBER(K{r}),ISNUMBER(L{r})),L{r}-K{r},"")'
            else:
                v = rec.get(key)
                if isinstance(v, float) and pd.isna(v):
                    v = None
                if isinstance(v, pd.Timestamp):
                    v = None if pd.isna(v) else v.to_pydatetime()
                if v is pd.NaT:
                    v = None
            cell = det.cell(row=r, column=c, value=v)
            cell.font, cell.border = BODY, BOX
            cell.alignment = Alignment(vertical="top", wrap_text=(c == 3))
            if c in (9, 10):
                cell.number_format = "DD-MM-YYYY"
            if c in (11, 12, 13):
                cell.number_format = INR
            if c in (15, 16):
                cell.number_format = "0"
    last = n + 1
    for status, color in STATUS_FILL.items():
        det.conditional_formatting.add(
            f"A2:A{last}", FormulaRule(formula=[f'$A2="{status}"'], fill=PatternFill("solid", fgColor=color)))
    det.freeze_panes = "B2"
    det.auto_filter.ref = f"A1:{det.cell(row=1, column=len(DETAIL_COLS)).column_letter}{last}"

    # ---------------- Summary ----------------
    sm = wb.create_sheet("Summary", 0)
    sm.column_dimensions["A"].width = 38
    sm.column_dimensions["B"].width = 18
    sm.column_dimensions["C"].width = 14
    sm["A1"] = "ReconX — GST Reconciliation Report"
    sm["A1"].font = Font(name=FONT, size=16, bold=True, color=INK)
    sm["A2"] = f"{cycle_label}  |  Generated {datetime.now():%d-%m-%Y %H:%M}".strip(" |")
    sm["A2"].font = Font(name=FONT, size=10, color="5A6B82")

    sm["A4"], sm["B4"] = "Records in GSTR-2B", int(len(res.gov))
    sm["A5"], sm["B5"] = "Records in Purchase Register", int(len(res.pur))
    for r in (4, 5):
        sm[f"A{r}"].font = sm[f"B{r}"].font = BODY
        sm[f"B{r}"].font = Font(name=FONT, size=10, color="0000FF")   # hardcoded input
    sm["C4"] = "From upload"
    sm["C4"].font = Font(name=FONT, size=8, italic=True, color="5A6B82")

    _header(sm, 7, ["Status", "Records", "% of 2B"])
    statuses = [STATUS_MATCHED, STATUS_MISMATCH, STATUS_MULTI, STATUS_MISSING_PR, STATUS_MISSING_2B, STATUS_DUPLICATE]
    for i, s in enumerate(statuses, start=8):
        sm[f"A{i}"] = s
        sm[f"B{i}"] = f"=COUNTIF(Details!$A$2:$A${last},A{i})"
        sm[f"C{i}"] = f"=IF($B$4=0,0,B{i}/$B$4)"
        sm[f"A{i}"].fill = PatternFill("solid", fgColor=STATUS_FILL[s])
        for col in "ABC":
            sm[f"{col}{i}"].font, sm[f"{col}{i}"].border = BODY, BOX
        sm[f"C{i}"].number_format = "0.0%"
    tot = 8 + len(statuses)
    sm[f"A{tot}"], sm[f"B{tot}"] = "Total result rows", f"=SUM(B8:B{tot - 1})"
    sm[f"A{tot}"].font = sm[f"B{tot}"].font = Font(name=FONT, size=10, bold=True)

    r0 = tot + 2
    _header(sm, r0, ["Field-level mismatch", "Occurrences", ""])
    for j, f in enumerate(["GSTIN", "Invoice Number", "Invoice Date", "GST Amount", "Vendor Name"], start=r0 + 1):
        sm[f"A{j}"] = f
        sm[f"B{j}"] = f'=COUNTIF(Details!$B$2:$B${last},"*"&A{j}&"*")'
        for col in "AB":
            sm[f"{col}{j}"].font, sm[f"{col}{j}"].border = BODY, BOX

    g0 = r0 + 7
    _header(sm, g0, ["GST / ITC position", "Amount ₹", ""])
    rows = [
        ("Total GST as per GSTR-2B", f"=SUMIF(Details!$G$2:$G${last},\"<>\",Details!$K$2:$K${last})"),
        ("Total GST as per Books (excl. duplicates)",
         f"=SUMIF(Details!$A$2:$A${last},\"<>{STATUS_DUPLICATE}\",Details!$L$2:$L${last})"),
        ("Net difference (Books − 2B)", f"=B{g0 + 2}-B{g0 + 1}"),
        ("ITC on bills missing in GSTR-2B", f"=SUMIF(Details!$A$2:$A${last},\"{STATUS_MISSING_2B}\",Details!$L$2:$L${last})"),
        ("ITC on bills missing in Books", f"=SUMIF(Details!$A$2:$A${last},\"{STATUS_MISSING_PR}\",Details!$K$2:$K${last})"),
        ("Excess GST booked on mismatched invoices", f"=SUMIFS(Details!$M$2:$M${last},Details!$M$2:$M${last},\">0\",Details!$A$2:$A${last},\"<>{STATUS_MATCHED}\")"),
    ]
    for j, (lab, f) in enumerate(rows, start=g0 + 1):
        sm[f"A{j}"], sm[f"B{j}"] = lab, f
        sm[f"B{j}"].number_format = INR
        for col in "AB":
            sm[f"{col}{j}"].font, sm[f"{col}{j}"].border = BODY, BOX
    note = g0 + len(rows) + 2
    sm[f"A{note}"] = ("Notes: GST amounts within ±₹1 are treated as equal (portal rounding). Invoice numbers are compared "
                      "after removing spaces, slashes, hyphens and case. Dates are read day-first (DD-MM-YYYY); "
                      "ambiguous dates are flagged, not guessed.")
    sm[f"A{note}"].font = Font(name=FONT, size=8, italic=True, color="5A6B82")
    sm[f"A{note}"].alignment = Alignment(wrap_text=True, vertical="top")
    sm.merge_cells(f"A{note}:C{note + 2}")

    ch = BarChart()
    ch.type = "bar"
    ch.title = "Records by status"
    ch.add_data(Reference(sm, min_col=2, min_row=7, max_row=tot - 1), titles_from_data=True)
    ch.set_categories(Reference(sm, min_col=1, min_row=8, max_row=tot - 1))
    ch.legend = None
    ch.roundedCorners = False
    ch.title.overlay = False
    ch.x_axis.delete = False
    ch.y_axis.delete = False
    ch.height, ch.width = 7.5, 14
    sm.add_chart(ch, "E4")

    # ---------------- Vendor summary ----------------
    vs = wb.create_sheet("Vendor Summary")
    vend = sorted(set(d["vendor"]) - {""})
    labels = ["Vendor", "Total", "Matched", "Mismatched", "Multiple", "Missing in Books", "Missing in 2B",
              "Duplicates", "Issues", "Issue Rate"]
    _header(vs, 1, labels, [30, 9, 10, 12, 10, 16, 14, 11, 9, 11])
    keys = [STATUS_MATCHED, STATUS_MISMATCH, STATUS_MULTI, STATUS_MISSING_PR, STATUS_MISSING_2B, STATUS_DUPLICATE]
    for i, v in enumerate(vend, start=2):
        vs[f"A{i}"] = v
        vs[f"B{i}"] = f"=COUNTIF(Details!$D$2:$D${last},A{i})"
        for k, col in zip(keys, "CDEFGH"):
            vs[f"{col}{i}"] = f'=COUNTIFS(Details!$D$2:$D${last},$A{i},Details!$A$2:$A${last},"{k}")'
        vs[f"I{i}"] = f"=B{i}-C{i}"
        vs[f"J{i}"] = f"=IF(B{i}=0,0,I{i}/B{i})"
        vs[f"J{i}"].number_format = "0.0%"
        for col in "ABCDEFGHIJ":
            vs[f"{col}{i}"].font, vs[f"{col}{i}"].border = BODY, BOX
    vs.freeze_panes = "B2"

    for ws in wb.worksheets:
        ws.sheet_view.showGridLines = ws.title == "Details"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

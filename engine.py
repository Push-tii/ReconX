"""
ReconX reconciliation engine.

Pipeline:  load -> map columns -> preprocess -> match (4 passes) -> classify -> results

Matching passes (each pass only sees records still unmatched):
  1. Exact key       : GSTIN + normalised invoice number
  2. GSTIN mismatch  : same invoice number, different GSTIN, and date or amount agrees
  3. Invoice mismatch: same GSTIN, invoice numbers similar (fuzzy), and date or amount agrees
  4. Leftovers       : Missing in Purchase Register / Missing in GSTR-2B

Every matched pair is then compared field by field (GSTIN, invoice no, date,
GST amount, vendor name) and given a status plus human-readable reasons.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import pandas as pd

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
COLUMN_ALIASES = {
    "gstin": ["gstin", "supplier gstin", "gstin of supplier", "vendor gstin", "party gstin", "gst no", "gst number"],
    "vendor": ["vendor name", "supplier name", "trade/legal name", "trade name", "legal name", "party name", "vendor"],
    "invoice_no": ["invoice number", "invoice no", "invoice no.", "bill no", "bill number", "document number", "inv no"],
    "invoice_date": ["invoice date", "bill date", "document date", "inv date", "date"],
    "taxable_value": ["taxable value", "taxable amount", "assessable value"],
    "igst": ["igst", "integrated tax"],
    "cgst": ["cgst", "central tax"],
    "sgst": ["sgst", "state tax", "sgst/utgst"],
    "gst_amount": ["total gst", "gst amount", "total tax", "tax amount", "total tax amount"],
    "invoice_value": ["invoice value", "total invoice value", "bill amount", "invoice amount"],
}
REQUIRED = ["gstin", "invoice_no", "invoice_date"]

AMOUNT_TOLERANCE = 1.00        # rupees; GST portal rounds, so allow ±₹1
INVOICE_SIMILARITY = 0.85      # fuzzy threshold for invoice-number mismatch pass
VENDOR_SIMILARITY = 0.80       # below this, vendor names are flagged
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
LEGAL_SUFFIXES = re.compile(r"\b(PVT|PRIVATE|LTD|LIMITED|LLP|CO|COMPANY|INC|AND|&)\b\.?")

STATUS_MATCHED = "Matched"
STATUS_MISMATCH = "Mismatched"
STATUS_MULTI = "Multiple Mismatches"
STATUS_MISSING_PR = "Missing in Purchase Register"
STATUS_MISSING_2B = "Missing in GSTR-2B"
STATUS_DUPLICATE = "Duplicate in Purchase Register"


# --------------------------------------------------------------------------- #
# Loading and preprocessing
# --------------------------------------------------------------------------- #
def _norm_header(h) -> str:
    return re.sub(r"\s+", " ", str(h).strip().lower().replace("_", " "))


def map_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Rename source columns to canonical names using COLUMN_ALIASES."""
    lookup = {_norm_header(c): c for c in df.columns}
    rename = {}
    for canon, aliases in COLUMN_ALIASES.items():
        for a in aliases:
            if a in lookup and lookup[a] not in rename:
                rename[lookup[a]] = canon
                break
    out = df.rename(columns=rename)
    missing = [c for c in REQUIRED if c not in out.columns]
    if missing:
        raise ValueError(f"Required column(s) not found: {', '.join(missing)}. "
                         f"Columns present: {', '.join(map(str, df.columns))}")
    if "gst_amount" not in out.columns:
        parts = [c for c in ("igst", "cgst", "sgst") if c in out.columns]
        if not parts:
            raise ValueError("Need a GST amount column, or IGST/CGST/SGST columns.")
        out["gst_amount"] = out[parts].apply(pd.to_numeric, errors="coerce").fillna(0).sum(axis=1)
    if "vendor" not in out.columns:
        out["vendor"] = ""
    return out


def norm_gstin(v) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(v).upper()) if pd.notna(v) else ""


def norm_invoice(v) -> str:
    """'inv/2026/0005 ' -> 'INV20260005'. Keeps leading zeros (they are meaningful)."""
    if pd.isna(v):
        return ""
    s = str(v).strip().upper()
    if re.fullmatch(r"\d+\.0", s):          # Excel turned 1234 into 1234.0
        s = s[:-2]
    return re.sub(r"[^0-9A-Z]", "", s)


def norm_vendor(v) -> str:
    if pd.isna(v):
        return ""
    s = re.sub(r"[^A-Z0-9& ]", " ", str(v).upper())
    s = LEGAL_SUFFIXES.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


DATE_FORMATS = ["%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y",
                "%d-%b-%Y", "%d %b %Y", "%d-%m-%y", "%d/%m/%y"]


def parse_date(v):
    """Strict, Indian day-first parsing. Ambiguous/invalid strings become NaT rather than
    being silently 'fixed' (e.g. 07-22-2026 is NOT guessed as 22 July)."""
    if v is None or (not isinstance(v, str) and pd.isna(v)) or str(v).strip() == "":
        return pd.NaT
    if hasattr(v, "year"):
        return pd.Timestamp(v).normalize()
    s = str(v).strip()
    for f in DATE_FORMATS:
        try:
            return pd.Timestamp(pd.to_datetime(s, format=f)).normalize()
        except (ValueError, TypeError):
            continue
    return pd.NaT


def parse_amount(v) -> float:
    if pd.isna(v):
        return float("nan")
    s = re.sub(r"[^\d.\-]", "", str(v))
    try:
        return round(float(s), 2)
    except ValueError:
        return float("nan")


def preprocess(df: pd.DataFrame, source: str) -> pd.DataFrame:
    df = map_columns(df.copy())
    df = df.dropna(how="all")
    df = df[df["invoice_no"].notna() & (df["invoice_no"].astype(str).str.strip() != "")]
    out = pd.DataFrame({
        "row": df.index + 2,                       # Excel row number (header = row 1)
        "gstin_raw": df["gstin"].astype(str).str.strip(),
        "gstin": df["gstin"].map(norm_gstin),
        "vendor_raw": df["vendor"].fillna("").astype(str).str.strip(),
        "vendor": df["vendor"].map(norm_vendor),
        "invoice_raw": df["invoice_no"].astype(str).str.strip(),
        "invoice": df["invoice_no"].map(norm_invoice),
        "date": df["invoice_date"].map(parse_date),
        "gst_amount": df["gst_amount"].map(parse_amount),
        "taxable_value": df["taxable_value"].map(parse_amount) if "taxable_value" in df else float("nan"),
    }).reset_index(drop=True)
    out["gstin_valid"] = out["gstin"].map(lambda g: bool(GSTIN_RE.match(g)))
    out["source"] = source
    return out


# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #
def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s).lstrip("0")


def _serial(raw: str) -> str:
    """Last group of digits in an invoice number: 'PUN/25-26/0187' -> '187'."""
    groups = re.findall(r"\d+", str(raw))
    return groups[-1].lstrip("0") if groups else ""


def _amount_eq(a, b) -> bool:
    return pd.notna(a) and pd.notna(b) and abs(a - b) <= AMOUNT_TOLERANCE


def _date_eq(a, b) -> bool:
    return pd.notna(a) and pd.notna(b) and a == b


@dataclass
class ReconResult:
    rows: list[dict] = field(default_factory=list)
    gov: pd.DataFrame | None = None
    pur: pd.DataFrame | None = None

    @property
    def df(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows)

    def summary(self) -> dict:
        d = self.df
        counts = d["status"].value_counts().to_dict()
        reason_counts: dict[str, int] = {}
        for rs in d["mismatch_fields"]:
            for r in rs:
                reason_counts[r] = reason_counts.get(r, 0) + 1
        problem = d[d["status"] != STATUS_MATCHED]
        vend = (problem.assign(v=problem["vendor_2b"].where(problem["vendor_2b"] != "", problem["vendor_pr"]))
                .groupby("v").size().sort_values(ascending=False))
        itc_at_risk = float(d.loc[d["status"] == STATUS_MISSING_2B, "gst_pr"].fillna(0).sum()
                            + d.loc[d["status"].isin([STATUS_MISMATCH, STATUS_MULTI]), "gst_diff"].clip(lower=0).fillna(0).sum())
        return {
            "total_2b": int(len(self.gov)),
            "total_pr": int(len(self.pur)),
            "total_rows": int(len(d)),
            "status_counts": counts,
            "matched": int(counts.get(STATUS_MATCHED, 0)),
            "match_rate": round(100 * counts.get(STATUS_MATCHED, 0) / max(len(self.gov), 1), 1),
            "field_mismatch_counts": dict(sorted(reason_counts.items(), key=lambda x: -x[1])),
            "vendors_with_issues": {k: int(v) for k, v in vend.items()},
            "gst_2b_total": round(float(self.gov["gst_amount"].sum()), 2),
            "gst_pr_total": round(float(self.pur["gst_amount"].sum()), 2),
            "itc_at_risk": round(itc_at_risk, 2),
        }


def _compare(g: pd.Series | None, p: pd.Series | None, match_type: str) -> dict:
    """Field-by-field comparison of a pair (either side may be None)."""
    def val(s, k):
        return None if s is None else s[k]

    row = {
        "match_type": match_type,
        "gstin_2b": val(g, "gstin_raw") or "", "gstin_pr": val(p, "gstin_raw") or "",
        "vendor_2b": val(g, "vendor_raw") or "", "vendor_pr": val(p, "vendor_raw") or "",
        "invoice_2b": val(g, "invoice_raw") or "", "invoice_pr": val(p, "invoice_raw") or "",
        "date_2b": val(g, "date"), "date_pr": val(p, "date"),
        "gst_2b": val(g, "gst_amount"), "gst_pr": val(p, "gst_amount"),
        "row_2b": val(g, "row"), "row_pr": val(p, "row"),
    }
    row["gst_diff"] = (round(row["gst_pr"] - row["gst_2b"], 2)
                       if g is not None and p is not None else None)
    fields, reasons = [], []

    if g is None:
        row.update(status=STATUS_MISSING_2B, mismatch_fields=["Missing in GSTR-2B"],
                   reason="Invoice is booked in the purchase register but the supplier has not reported it "
                          "in GSTR-2B. ITC cannot be claimed until the supplier files it.")
        return row
    if p is None:
        row.update(status=STATUS_MISSING_PR, mismatch_fields=["Missing in Purchase Register"],
                   reason="Supplier reported this invoice in GSTR-2B but it is not booked in the purchase "
                          "register. Check whether the bill was received, or is unbooked or wrongly booked.")
        return row

    if g["gstin"] != p["gstin"]:
        fields.append("GSTIN")
        extra = "" if p["gstin_valid"] else " (purchase-register GSTIN fails format check — likely a typo)"
        reasons.append(f"GSTIN differs: 2B {g['gstin_raw']} vs books {p['gstin_raw']}{extra}")
    if g["invoice"] != p["invoice"]:
        fields.append("Invoice Number")
        reasons.append(f"Invoice number differs: 2B {g['invoice_raw']} vs books {p['invoice_raw']}")
    if not _date_eq(g["date"], p["date"]):
        fields.append("Invoice Date")
        dd = (p["date"] - g["date"]).days if pd.notna(g["date"]) and pd.notna(p["date"]) else None
        fmt = lambda d: d.strftime("%d-%m-%Y") if pd.notna(d) else "invalid/blank"
        reasons.append(f"Invoice date differs: 2B {fmt(g['date'])} vs books {fmt(p['date'])}"
                       + (f" ({dd:+d} days)" if dd is not None else ""))
    if not _amount_eq(g["gst_amount"], p["gst_amount"]):
        fields.append("GST Amount")
        reasons.append(f"GST amount differs: 2B ₹{g['gst_amount']:,.2f} vs books ₹{p['gst_amount']:,.2f} "
                       f"(difference ₹{row['gst_diff']:+,.2f})")
    vsim = _sim(g["vendor"], p["vendor"])
    if g["vendor"] and p["vendor"] and vsim < VENDOR_SIMILARITY:
        fields.append("Vendor Name")
        reasons.append(f"Vendor name differs: 2B '{g['vendor_raw']}' vs books '{p['vendor_raw']}'")

    if not fields:
        status = STATUS_MATCHED
        note = "All fields agree."
        if g["invoice_raw"] != p["invoice_raw"]:
            note += f" Invoice number formatting differed ({g['invoice_raw']} vs {p['invoice_raw']}) but is the same after cleaning."
        reasons.append(note)
    else:
        status = STATUS_MISMATCH if len(fields) == 1 else STATUS_MULTI
    row.update(status=status, mismatch_fields=fields, reason="; ".join(reasons))
    return row


def reconcile(gov_df: pd.DataFrame, pur_df: pd.DataFrame) -> ReconResult:
    gov = preprocess(gov_df, "GSTR-2B")
    pur = preprocess(pur_df, "Purchase Register")
    res = ReconResult(gov=gov, pur=pur)

    g_left = set(gov.index)
    p_left = set(pur.index)
    pairs: list[tuple[int | None, int | None, str]] = []

    # Duplicates in purchase register (same GSTIN + invoice booked twice): keep first
    dup_mask = pur.duplicated(subset=["gstin", "invoice"], keep="first")
    for pi in pur.index[dup_mask]:
        p_left.discard(pi)
        r = _compare(None, pur.loc[pi], "Duplicate")
        r.update(status=STATUS_DUPLICATE, mismatch_fields=["Duplicate Entry"],
                 reason=f"Invoice {pur.loc[pi, 'invoice_raw']} for GSTIN {pur.loc[pi, 'gstin_raw']} is booked more "
                        f"than once in the purchase register. Risk of double ITC claim — remove the extra entry.")
        res.rows.append(r)

    # Pass 1: exact key
    p_key = {(pur.at[i, "gstin"], pur.at[i, "invoice"]): i for i in p_left}
    for gi in list(g_left):
        k = (gov.at[gi, "gstin"], gov.at[gi, "invoice"])
        pi = p_key.get(k)
        if pi is not None and pi in p_left:
            pairs.append((gi, pi, "Exact (GSTIN + Invoice)"))
            g_left.discard(gi); p_left.discard(pi)

    def best_candidate(gi, candidates, scorer):
        best, best_score = None, 0.0
        for pi in candidates:
            s = scorer(gi, pi)
            if s > best_score:
                best, best_score = pi, s
        return best

    # Pass 2: same invoice number, GSTIN differs; require date or amount agreement
    def score_gstin(gi, pi):
        g, p = gov.loc[gi], pur.loc[pi]
        if g["invoice"] != p["invoice"]:
            return 0
        support = int(_date_eq(g["date"], p["date"])) + int(_amount_eq(g["gst_amount"], p["gst_amount"]))
        return 0 if support == 0 else support + _sim(g["gstin"], p["gstin"])
    for gi in sorted(g_left):
        pi = best_candidate(gi, p_left, score_gstin)
        if pi is not None:
            pairs.append((gi, pi, "Invoice match, GSTIN differs"))
            g_left.discard(gi); p_left.discard(pi)

    # Pass 3: same GSTIN, similar invoice number; require date or amount agreement
    def score_inv(gi, pi):
        g, p = gov.loc[gi], pur.loc[pi]
        if g["gstin"] != p["gstin"]:
            return 0
        sim = _sim(g["invoice"], p["invoice"])
        same_digits = _digits(g["invoice"]) and _digits(g["invoice"]) == _digits(p["invoice"])
        support = int(_date_eq(g["date"], p["date"])) + int(_amount_eq(g["gst_amount"], p["gst_amount"]))
        # Same running serial (e.g. .../0187) with a different prefix or year: accept only
        # when BOTH date and amount agree, since the invoice text itself is weak evidence.
        same_serial = _serial(g["invoice_raw"]) and _serial(g["invoice_raw"]) == _serial(p["invoice_raw"])
        if sim < INVOICE_SIMILARITY and not same_digits and not (same_serial and support == 2):
            return 0
        return 0 if support == 0 else support + sim
    for gi in sorted(g_left):
        pi = best_candidate(gi, p_left, score_inv)
        if pi is not None:
            pairs.append((gi, pi, "GSTIN match, Invoice similar"))
            g_left.discard(gi); p_left.discard(pi)

    for gi, pi, mt in pairs:
        res.rows.append(_compare(gov.loc[gi], pur.loc[pi], mt))
    for gi in sorted(g_left):
        res.rows.append(_compare(gov.loc[gi], None, "Unmatched"))
    for pi in sorted(p_left):
        res.rows.append(_compare(None, pur.loc[pi], "Unmatched"))

    order = {STATUS_MULTI: 0, STATUS_MISMATCH: 1, STATUS_MISSING_2B: 2, STATUS_MISSING_PR: 3,
             STATUS_DUPLICATE: 4, STATUS_MATCHED: 5}
    res.rows.sort(key=lambda r: (order[r["status"]], r["invoice_2b"] or r["invoice_pr"]))
    return res


def reconcile_files(gov_path, pur_path) -> ReconResult:
    return reconcile(_read(gov_path), _read(pur_path))


def _read(path_or_buf) -> pd.DataFrame:
    name = getattr(path_or_buf, "filename", None) or getattr(path_or_buf, "name", None) or str(path_or_buf)
    if str(name).lower().endswith(".csv"):
        return pd.read_csv(path_or_buf, dtype=str)
    return pd.read_excel(path_or_buf, dtype={"Invoice Number": str, "Bill No": str})

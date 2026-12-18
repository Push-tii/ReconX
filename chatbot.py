"""
ReconX assistant.

The LLM never sees raw files. It gets a compact, grounded context built from the
reconciliation results (summary + the rows relevant to the question) and is told to
answer only from that. Provider is chosen by LLM_PROVIDER = groq | gemini | openai.
With no API key configured, a rule-based responder answers the common questions so
the demo still works offline.
"""
from __future__ import annotations

import json
import os
import re

import pandas as pd
import requests

SYSTEM_PROMPT = """You are ReconX Assistant, helping an Indian accounts team understand a GST
reconciliation between GSTR-2B (supplier-reported data) and their Purchase Register (books).

Rules:
- Answer ONLY from the JSON context provided. If the context doesn't contain the answer, say so.
- Quote invoice numbers, GSTINs and ₹ amounts exactly as given.
- When explaining a mismatch, state what differs, the likely cause, and the fix
  (e.g. correct the entry in books, or ask the supplier to amend GSTR-1).
- ITC can be claimed only on invoices present in GSTR-2B (Sec 16(2)(aa), CGST Act).
- Be concise: short paragraphs or a short list. Use ₹ and Indian number formatting."""

INVOICE_RE = re.compile(r"[A-Z]{2,}[\s/\-]*\d{2,}[A-Z0-9/\-]*|\b\d{2,}\b", re.I)
INVOICE_WORDS = re.compile(r"\b(invoice|inv|bill|no\.?|number|#)\b", re.I)
GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]{2,3}\b", re.I)
NOT_MATCHED = "status != 'Matched'"


def _norm(s: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(s).upper())


def _row_brief(r: dict) -> dict:
    keep = ["status", "mismatch_fields", "reason", "vendor_2b", "vendor_pr", "gstin_2b", "gstin_pr",
            "invoice_2b", "invoice_pr", "date_2b", "date_pr", "gst_2b", "gst_pr", "gst_diff"]
    out = {}
    for k in keep:
        v = r.get(k)
        if v is None or (isinstance(v, float) and pd.isna(v)) or v == "" or v is pd.NaT:
            continue
        if hasattr(v, "strftime"):
            v = v.strftime("%d-%m-%Y")
        out[k] = v
    return out


def find_rows(question: str, df: pd.DataFrame, include_vendor: bool = True) -> pd.DataFrame:
    """Rows the question refers to: by invoice number, GSTIN, or vendor name."""
    q = question.upper()
    mask = pd.Series(False, index=df.index)
    for tok in INVOICE_RE.findall(question) + re.findall(r"\b\d{2,}\b", question):
        t = _norm(tok)
        if len(t) < 2 or (t.isdigit() and not INVOICE_WORDS.search(question)):
            continue
        inv2 = df["invoice_2b"].fillna("").map(_norm)
        invp = df["invoice_pr"].fillna("").map(_norm)
        exact = (inv2 == t) | (invp == t)
        mask |= exact if exact.any() else (inv2.str.endswith(t) & (t.isdigit())) | (invp.str.endswith(t) & t.isdigit())
    for g in GSTIN_RE.findall(question):
        g = _norm(g)
        mask |= (df["gstin_2b"].fillna("").map(_norm) == g) | (df["gstin_pr"].fillna("").map(_norm) == g)
    vendors = (set(df["vendor_2b"].dropna()) | set(df["vendor_pr"].dropna())) if include_vendor else set()
    for v in vendors:
        if v and (v.upper() in q or v.split()[0].upper() in q.split()):
            mask |= (df["vendor_2b"] == v) | (df["vendor_pr"] == v)
    return df[mask]


def build_context(question: str, summary: dict, df: pd.DataFrame, max_rows: int = 120) -> dict:
    specific = find_rows(question, df)
    problems = df.query(NOT_MATCHED)
    ctx = {"summary": summary, "rows_referenced_in_question": [_row_brief(r) for r in specific.to_dict("records")]}
    if len(problems) <= max_rows:
        ctx["all_unmatched_or_mismatched_rows"] = [_row_brief(r) for r in problems.to_dict("records")]
    else:
        ctx["sample_of_unmatched_rows"] = [_row_brief(r) for r in problems.head(max_rows).to_dict("records")]
        ctx["note"] = f"Only {max_rows} of {len(problems)} problem rows included; totals are in summary."
    return ctx


# --------------------------------------------------------------------------- #
# LLM providers
# --------------------------------------------------------------------------- #
def _call_llm(question: str, context: dict, history: list[dict]) -> str | None:
    provider = os.getenv("LLM_PROVIDER", "groq").lower()
    ctx = json.dumps(context, default=str, ensure_ascii=False)
    user_msg = f"Reconciliation context (JSON):\n{ctx}\n\nQuestion: {question}"
    msgs = [{"role": "system", "content": SYSTEM_PROMPT}] + history[-6:] + [{"role": "user", "content": user_msg}]

    if provider in ("groq", "openai"):
        key = os.getenv("GROQ_API_KEY" if provider == "groq" else "OPENAI_API_KEY")
        if not key:
            return None
        url = ("https://api.groq.com/openai/v1/chat/completions" if provider == "groq"
               else "https://api.openai.com/v1/chat/completions")
        model = os.getenv("LLM_MODEL", "llama-3.3-70b-versatile" if provider == "groq" else "gpt-4o-mini")
        r = requests.post(url, headers={"Authorization": f"Bearer {key}"}, timeout=60,
                          json={"model": model, "messages": msgs, "temperature": 0.2})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]

    if provider == "gemini":
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            return None
        model = os.getenv("LLM_MODEL", "gemini-1.5-flash")
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in msgs[1:]]
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
            timeout=60, json={"systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]}, "contents": contents,
                              "generationConfig": {"temperature": 0.2}})
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]
    return None


# --------------------------------------------------------------------------- #
# Offline, rule-based fallback
# --------------------------------------------------------------------------- #
FIX_HINT = {
    "GSTIN": "Verify the supplier GSTIN on the physical invoice / GST portal and correct the books (or ask the supplier to amend GSTR-1 if their filing is wrong).",
    "Invoice Number": "Compare with the physical invoice; correct the bill number in books, or ask the supplier to amend it in GSTR-1.",
    "Invoice Date": "Check the date on the invoice copy and correct the booking date.",
    "GST Amount": "Recheck the tax rate and taxable value on the invoice; claim ITC only up to the amount in GSTR-2B.",
    "Vendor Name": "Usually cosmetic — standardise the vendor master name.",
    "Missing in GSTR-2B": "Follow up with the supplier to file/report this invoice in GSTR-1; hold the ITC until it appears in 2B.",
    "Missing in Purchase Register": "Check whether the bill was received; book it if valid, or raise it with the supplier if not your purchase.",
    "Duplicate Entry": "Delete the duplicate booking to avoid a double ITC claim.",
}


def _fmt(n) -> str:
    return f"₹{n:,.2f}"


def rule_based(question: str, summary: dict, df: pd.DataFrame) -> str:
    q = question.lower()
    inv_rows = find_rows(question, df, include_vendor=False)
    if len(inv_rows):
        out = []
        for r in inv_rows.to_dict("records")[:5]:
            inv = r.get("invoice_2b") or r.get("invoice_pr")
            fixes = " ".join(FIX_HINT.get(f, "") for f in r.get("mismatch_fields") or [])
            out.append(f"**{inv}** ({r.get('vendor_2b') or r.get('vendor_pr')}) — **{r['status']}**.\n{r['reason']}"
                       + (f"\n*What to do:* {fixes}" if fixes else ""))
        return "\n\n".join(out)

    rows = find_rows(question, df)
    if len(rows) or any(w in q for w in ("vendor", "supplier", "frequent", "most", "worst")):
        v = summary.get("vendors_with_issues", {})
        if len(rows):
            name = rows.iloc[0]["vendor_2b"] or rows.iloc[0]["vendor_pr"]
            sub = rows.query(NOT_MATCHED)
            lines = [f"- {r['invoice_2b'] or r['invoice_pr']}: {r['status']} — {', '.join(r['mismatch_fields'])}"
                     for r in sub.to_dict("records")]
            return f"**{name}** has {len(sub)} issue(s) across {len(rows)} records:\n" + "\n".join(lines or ["- none"])
        if not v:
            return "No vendor has any discrepancy in this cycle."
        top = list(v.items())[:5]
        return "Vendors with the most discrepancies:\n" + "\n".join(f"- {k}: {n}" for k, n in top)

    for field, words in [("GSTIN", ["gstin"]), ("Invoice Number", ["invoice number", "invoice no", "bill no"]),
                         ("Invoice Date", ["date"]), ("GST Amount", ["amount", "tax", "gst diff"]),
                         ("Missing in GSTR-2B", ["missing in 2b", "missing in gstr", "not in 2b", "not in gstr"]),
                         ("Missing in Purchase Register", ["missing in books", "missing in purchase", "not booked", "not in books"]),
                         ("Duplicate Entry", ["duplicate"])]:
        if any(w in q for w in words):
            sub = df[df["mismatch_fields"].map(lambda f: field in (f or []))]
            if not len(sub):
                return f"No {field.lower()} issues in this cycle."
            lines = [f"- {r['invoice_2b'] or r['invoice_pr']} ({r['vendor_2b'] or r['vendor_pr']}): {r['reason']}"
                     for r in sub.to_dict("records")[:15]]
            return f"{len(sub)} record(s) with **{field}** issues:\n" + "\n".join(lines) + f"\n\n*What to do:* {FIX_HINT[field]}"

    s = summary
    sc = s["status_counts"]
    common = ", ".join(f"{k} ({v})" for k, v in list(s["field_mismatch_counts"].items())[:3]) or "none"
    return (f"GSTR-2B has {s['total_2b']} invoices and the books have {s['total_pr']}. "
            f"**{s['matched']} matched ({s['match_rate']}%)**, {sc.get('Mismatched', 0)} have a single-field mismatch, "
            f"{sc.get('Multiple Mismatches', 0)} have multiple mismatches, {sc.get('Missing in Purchase Register', 0)} "
            f"are missing in books, {sc.get('Missing in GSTR-2B', 0)} are missing in 2B and "
            f"{sc.get('Duplicate in Purchase Register', 0)} are duplicates.\n\n"
            f"Most common issues: {common}. ITC at risk: about {_fmt(s['itc_at_risk'])}.\n\n"
            f"Try asking: *why is INV-2026-0013 mismatched?*, *which vendors have the most issues?*, "
            f"*show GST amount mismatches*.")


def answer(question: str, summary: dict, df: pd.DataFrame, history: list[dict] | None = None) -> dict:
    context = build_context(question, summary, df)
    try:
        text = _call_llm(question, context, history or [])
        if text:
            return {"answer": text, "mode": os.getenv("LLM_PROVIDER", "groq")}
    except Exception as e:  # network / quota errors fall back gracefully
        fb = rule_based(question, summary, df)
        return {"answer": fb, "mode": "offline", "warning": f"LLM unavailable ({type(e).__name__}); answered offline."}
    return {"answer": rule_based(question, summary, df), "mode": "offline"}

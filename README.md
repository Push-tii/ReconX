# ReconX — Automated GST Reconciliation with AI Chatbot

Compares **GSTR-2B** (what suppliers reported) with your **Purchase Register** (what you booked),
classifies every invoice, explains *why* it doesn't match, and lets you ask questions in plain English.

## Quick start (5 minutes, no Atlas or API key needed)

```bash
python -m venv venv
venv\Scripts\activate            # Windows   |   source venv/bin/activate  (Mac/Linux)
pip install -r requirements.txt
python app.py
```
Open http://127.0.0.1:5000 → create an account → **Run the July 2026 sample data**.

Without `MONGODB_URI` the app uses an in-memory database; without an LLM key the chatbot answers
with built-in rules. Add both to `.env` (copy `.env.example`) for the full setup.

Run the tests: `python -m pytest -q`

## How the reconciliation works (`reconx/engine.py`)

**1. Column mapping.** Headers are matched against aliases, so `Bill No`, `Invoice No.` and
`Invoice Number` all work. If there is no total-GST column, IGST + CGST + SGST is used.

**2. Preprocessing**

| Field | Cleaning |
|---|---|
| GSTIN | Uppercase, strip spaces/symbols, validate 15-character format |
| Invoice no | Uppercase, remove spaces `/ - .` so `inv/2026/0005` equals `INV-2026-0005`. Leading zeros are kept (they matter) |
| Date | Strict day-first formats (DD-MM-YYYY, DD/MM/YYYY, …). Ambiguous values like `07-22-2026` are **flagged, not guessed** |
| GST amount | Strip ₹ and commas; differences ≤ ₹1 treated as equal (portal rounding) |
| Vendor | Drop Pvt/Ltd/LLP etc. before comparing |

**3. Matching in four passes**, each only on records still unpaired:

1. **Exact key**: GSTIN + invoice number
2. **GSTIN mismatch**: same invoice number, different GSTIN, *and* date or amount agrees
3. **Invoice-number mismatch**: same GSTIN, similar invoice number (≥85% similarity or same digits), *and* date or amount agrees
4. Leftovers become **Missing in Purchase Register** or **Missing in GSTR-2B**

The "date or amount agrees" requirement stops two unrelated invoices being paired just because their
numbers look alike. Duplicates in the purchase register are caught before matching (double-ITC risk).

**4. Classification.** Each pair is compared field by field (GSTIN, invoice no, date, GST, vendor):
`Matched`, `Mismatched` (one field), `Multiple Mismatches`, `Missing in Purchase Register`,
`Missing in GSTR-2B`, `Duplicate in Purchase Register`, each with a plain-English reason.

Performance: 5,000 records reconcile in about 4 seconds.

## Chatbot (`reconx/chatbot.py`)

The LLM never sees the raw files. For every question ReconX builds a small JSON context (the summary,
the rows the question mentions, detected by invoice no, GSTIN or vendor name, and the list of problem
rows) and instructs the model to answer only from it. This keeps answers grounded and token use low
even at 5,000 records. Supports Groq, Gemini and OpenAI via `LLM_PROVIDER`. If the API fails or no key
is set, it falls back to the offline answerer automatically.

Try: *Why is INV-2026-0013 mismatched?*, *explain invoice 42*, *Which vendors have the most issues?*,
*show GSTIN mismatches*, *which bills are missing in 2B*, *any duplicates?*

## Excel report (`reconx/report.py`)

- **Summary**: counts by status, field-level mismatch counts, GST/ITC position, chart. All live formulas.
- **Details**: every record with both sides, reason and GST difference; colour-coded and filterable.
- **Vendor Summary**: per-vendor breakdown and issue rate.

## MongoDB collections (`reconx/db.py`)

`users` (bcrypt-hashed passwords), `uploads` (one per reconciliation cycle, with summary),
`government_data`, `purchase_data`, `reconciliation_results`.
Atlas connections use TLS; credentials live only in `.env`.

## Project layout
```
app.py                  Flask routes: auth, upload, dashboard, report, chat API
reconx/engine.py        preprocessing, matching, classification
reconx/report.py        Excel report
reconx/chatbot.py       LLM + offline assistant
reconx/db.py            MongoDB Atlas / in-memory fallback
templates/, static/     Bootstrap + Chart.js UI (assets bundled locally, works offline)
sample_data/            GSTR-2B (given), generated purchase register, answer key
tests/                  engine accuracy vs answer key + end-to-end app test
```

## Sample data

`GSTR_2B_July_2026.xlsx` is the 50-record file provided. `Purchase_Register_July_2026.xlsx` was
generated from it by `make_purchase_register.py`, with 25 seeded cases listed in `answer_key.csv`:
cosmetic differences that must still match, 3 GSTIN errors, 3 invoice-number errors, 3 date errors,
4 GST-amount errors, 2 multi-field errors, 3 missing-in-books, 2 missing-in-2B and 1 duplicate.
The engine classifies all 25 correctly (`tests/test_engine.py`).

## Tuning (top of `reconx/engine.py`)
`AMOUNT_TOLERANCE` (₹1), `INVOICE_SIMILARITY` (0.85), `VENDOR_SIMILARITY` (0.80), `COLUMN_ALIASES`.

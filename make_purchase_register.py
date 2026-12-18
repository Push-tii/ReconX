"""Builds a dummy Purchase Register from the GSTR-2B file with known, seeded discrepancies."""
import pandas as pd
from pathlib import Path
here = Path(__file__).parent
g = pd.read_excel(here / "GSTR_2B_July_2026.xlsx", dtype={"Invoice Number": str})

pr = pd.DataFrame({
    "Supplier GSTIN": g["GSTIN"], "Supplier Name": g["Vendor Name"],
    "Bill No": g["Invoice Number"], "Bill Date": pd.to_datetime(g["Invoice Date"]).dt.strftime("%d-%m-%Y"),
    "Taxable Value": g["Taxable Value"], "CGST": g["CGST"], "SGST": g["SGST"], "IGST": g["IGST"],
    "GST Amount": g["Total GST"], "Bill Amount": g["Invoice Value"],
})
key = []
def by_inv(inv): return pr.index[pr["Bill No"] == inv][0]
def note(inv, expect, what): key.append({"Invoice (2B)": inv, "Expected Status": expect, "Seeded Change": what})

# Cosmetic differences — should still MATCH after preprocessing
pr.loc[by_inv("INV-2026-0005"), "Bill No"] = "inv/2026/0005"; note("INV-2026-0005", "Matched", "Bill no written as inv/2026/0005")
pr.loc[by_inv("INV-2026-0015"), "Bill No"] = " INV 2026 0015 "; note("INV-2026-0015", "Matched", "Spaces in bill no")
pr.loc[by_inv("INV-2026-0021"), "Supplier Name"] = "Shree Traders Pvt. Ltd."; note("INV-2026-0021", "Matched", "Vendor name with legal suffix")
pr.loc[by_inv("INV-2026-0027"), "GST Amount"] += 0.40; note("INV-2026-0027", "Matched", "GST off by ₹0.40 (rounding, within ±₹1)")

# GSTIN mismatches
pr.loc[by_inv("INV-2026-0003"), "Supplier GSTIN"] = "24AADCA3465C1Z3"; note("INV-2026-0003", "Mismatched", "GSTIN digits transposed")
pr.loc[by_inv("INV-2026-0018"), "Supplier GSTIN"] = "24AAJCP8901H1Z"; note("INV-2026-0018", "Mismatched", "GSTIN truncated (invalid)")
pr.loc[by_inv("INV-2026-0034"), "Supplier GSTIN"] = "27AAFCG4567D1Z2"; note("INV-2026-0034", "Mismatched", "Wrong state code 27")

# Invoice number mismatches
pr.loc[by_inv("INV-2026-0012"), "Bill No"] = "INV-2026-012"; note("INV-2026-0012", "Mismatched", "Leading zero dropped")
pr.loc[by_inv("INV-2026-0029"), "Bill No"] = "INV-2026-0092"; note("INV-2026-0029", "Mismatched", "Digits swapped 29→92")
pr.loc[by_inv("INV-2026-0044"), "Bill No"] = "INV-2025-0044"; note("INV-2026-0044", "Mismatched", "Wrong year in bill no")

# Date mismatches
for inv, d, w in [("INV-2026-0008", "28-07-2026", "Date booked 5 days late"),
                  ("INV-2026-0020", "07-22-2026", "Month/day order swapped (unparseable as dd-mm)"),
                  ("INV-2026-0039", "22-08-2026", "Wrong month (Aug)")]:
    pr.loc[by_inv(inv), "Bill Date"] = d; note(inv, "Mismatched", w)

# GST amount mismatches
for inv, delta, w in [("INV-2026-0010", 500, "GST booked ₹500 higher"),
                      ("INV-2026-0025", -1300.52, "GST booked as zero"),
                      ("INV-2026-0036", 1253.94, "GST doubled (tax rate error)"),
                      ("INV-2026-0047", -15.00, "GST ₹15 lower")]:
    pr.loc[by_inv(inv), "GST Amount"] = round(pr.loc[by_inv(inv), "GST Amount"] + delta, 2); note(inv, "Mismatched", w)

# Multiple-field mismatches
i = by_inv("INV-2026-0013"); pr.loc[i, "Bill Date"] = "20-07-2026"; pr.loc[i, "GST Amount"] = 1600.00
note("INV-2026-0013", "Multiple Mismatches", "Date + GST amount wrong")
i = by_inv("INV-2026-0042"); pr.loc[i, "Bill No"] = "INV-2026-0024"; pr.loc[i, "GST Amount"] = 9625.74
note("INV-2026-0042", "Multiple Mismatches", "Bill no digits swapped + GST ₹100 high")

# Missing in Purchase Register (dropped from books)
drop = ["INV-2026-0016", "INV-2026-0031", "INV-2026-0049"]
for inv in drop: note(inv, "Missing in Purchase Register", "Not booked")
pr = pr[~pr["Bill No"].isin(drop)]

# Missing in GSTR-2B (extra bills in books)
extra = pd.DataFrame([
    {"Supplier GSTIN": "24AAPCK1111L1Z4", "Supplier Name": "Kutch Logistics", "Bill No": "KL/26-27/118",
     "Bill Date": "15-07-2026", "Taxable Value": 24000, "CGST": 2160, "SGST": 2160, "IGST": 0, "GST Amount": 4320, "Bill Amount": 28320},
    {"Supplier GSTIN": "24AACCP2345B1Z4", "Supplier Name": "Patel Electricals", "Bill No": "INV-2026-0051",
     "Bill Date": "31-07-2026", "Taxable Value": 12500, "CGST": 1125, "SGST": 1125, "IGST": 0, "GST Amount": 2250, "Bill Amount": 14750},
])
note("KL/26-27/118", "Missing in GSTR-2B", "Extra bill in books"); note("INV-2026-0051", "Missing in GSTR-2B", "Extra bill in books")

# Duplicate booking
dup = pr[pr["Bill No"] == "INV-2026-0040"]
note("INV-2026-0040", "Matched + Duplicate in Purchase Register", "Booked twice")
pr = pd.concat([pr, extra, dup], ignore_index=True)

pr.to_excel(here / "Purchase_Register_July_2026.xlsx", index=False, sheet_name="Purchase Register")
pd.DataFrame(key).to_csv(here / "answer_key.csv", index=False)
print(len(pr), "purchase rows;", len(key), "seeded cases")

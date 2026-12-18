"""Checks the engine against the seeded answer key in sample_data/."""
from pathlib import Path
import pandas as pd
from reconx.engine import reconcile_files, norm_invoice, parse_date

D = Path(__file__).resolve().parents[1] / "sample_data"


def test_answer_key():
    res = reconcile_files(D / "GSTR_2B_July_2026.xlsx", D / "Purchase_Register_July_2026.xlsx").df
    key = pd.read_csv(D / "answer_key.csv")
    for _, k in key.iterrows():
        inv = k["Invoice (2B)"]
        hits = res[(res["invoice_2b"] == inv) | ((res["invoice_2b"] == "") & (res["invoice_pr"] == inv))]
        statuses = set(hits["status"])
        for expected in k["Expected Status"].split(" + "):
            assert expected in statuses, f"{inv}: expected {expected}, got {statuses}"


def test_counts():
    res = reconcile_files(D / "GSTR_2B_July_2026.xlsx", D / "Purchase_Register_July_2026.xlsx")
    s = res.summary()
    assert s["matched"] == 32 and s["status_counts"]["Mismatched"] == 13


def test_normalisers():
    assert norm_invoice(" inv/2026/0005 ") == "INV20260005"
    assert norm_invoice(1234.0) == "1234"
    assert pd.isna(parse_date("07-22-2026"))          # not silently guessed
    assert parse_date("05-07-2026") == pd.Timestamp("2026-07-05")

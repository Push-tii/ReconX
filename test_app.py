"""End-to-end: register -> upload -> results -> chat -> report (in-memory DB, offline chatbot)."""
import io, os
from pathlib import Path
os.environ.pop("MONGODB_URI", None); os.environ["LLM_PROVIDER"] = "none"
from app import app
D = Path(__file__).resolve().parents[1] / "sample_data"


def test_full_flow():
    app.config["TESTING"] = True
    c = app.test_client()
    assert c.get("/").status_code == 302                      # login required
    c.post("/register", data={"name": "Riya", "email": "r@x.in", "password": "secret123"})
    r = c.post("/reconcile", content_type="multipart/form-data", data={
        "cycle": "July 2026",
        "gov_file": (open(D / "GSTR_2B_July_2026.xlsx", "rb"), "2b.xlsx"),
        "pur_file": (open(D / "Purchase_Register_July_2026.xlsx", "rb"), "pr.xlsx")})
    assert r.status_code == 302 and "/runs/" in r.location
    uid = r.location.rsplit("/", 1)[-1]
    assert c.get(f"/runs/{uid}").status_code == 200
    j = c.get(f"/api/runs/{uid}/results").get_json()
    assert j["summary"]["matched"] == 32 and len(j["rows"]) == 53
    a = c.post(f"/api/runs/{uid}/chat", json={"question": "Why is INV-2026-0013 mismatched?"}).get_json()
    assert "Multiple Mismatches" in a["answer"]
    rep = c.get(f"/runs/{uid}/report.xlsx")
    assert rep.status_code == 200 and rep.data[:2] == b"PK"
    assert b"July 2026" in c.get("/").data                     # history lists the run
    c.get("/logout")
    assert c.get(f"/api/runs/{uid}/results").status_code == 302


def test_bad_file_rejected():
    c = app.test_client()
    c.post("/register", data={"email": "b@x.in", "password": "secret123"})
    r = c.post("/reconcile", content_type="multipart/form-data", follow_redirects=True, data={
        "gov_file": (io.BytesIO(b"x,y\n1,2"), "2b.csv"), "pur_file": (io.BytesIO(b"x,y\n1,2"), "pr.csv")})
    assert b"Required column" in r.data

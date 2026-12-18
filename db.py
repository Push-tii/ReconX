"""
MongoDB Atlas access. Collections (as per the synopsis):
  users, uploads, government_data, purchase_data, reconciliation_results

If MONGODB_URI is not set, an in-memory mongomock database is used so the app
runs locally with zero setup (data is lost on restart).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pandas as pd
from bson import ObjectId

_db = None


def get_db():
    global _db
    if _db is not None:
        return _db
    uri = os.getenv("MONGODB_URI")
    if uri:
        from pymongo import MongoClient
        client = MongoClient(uri, serverSelectionTimeoutMS=8000)
        _db = client[os.getenv("MONGODB_DB", "reconx")]
    else:
        import mongomock
        print("[ReconX] MONGODB_URI not set — using in-memory database (data resets on restart).")
        _db = mongomock.MongoClient()["reconx"]
    _db.users.create_index("email", unique=True)
    _db.reconciliation_results.create_index([("upload_id", 1), ("status", 1)])
    _db.government_data.create_index("upload_id")
    _db.purchase_data.create_index("upload_id")
    return _db


def _clean(v):
    """Make pandas/numpy values BSON-safe."""
    if v is None:
        return None
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.to_pydatetime()
    if v is pd.NaT:
        return None
    if isinstance(v, float) and pd.isna(v):
        return None
    if hasattr(v, "item"):          # numpy scalar
        return v.item()
    return v


def _records(df: pd.DataFrame, extra: dict) -> list[dict]:
    return [{**{k: _clean(v) for k, v in r.items()}, **extra} for r in df.to_dict("records")]


def save_run(user_id: str, gov_name: str, pur_name: str, cycle: str, result) -> str:
    db = get_db()
    summary = result.summary()
    up = db.uploads.insert_one({
        "user_id": user_id, "gov_file": gov_name, "purchase_file": pur_name, "cycle": cycle,
        "created_at": datetime.now(timezone.utc), "summary": summary,
    })
    uid = str(up.inserted_id)
    db.government_data.insert_many(_records(result.gov, {"upload_id": uid}))
    db.purchase_data.insert_many(_records(result.pur, {"upload_id": uid}))
    db.reconciliation_results.insert_many(_records(result.df, {"upload_id": uid}))
    return uid


def get_run(upload_id: str, user_id: str | None = None):
    q = {"_id": ObjectId(upload_id)}
    if user_id:
        q["user_id"] = user_id
    return get_db().uploads.find_one(q)


def list_runs(user_id: str):
    return list(get_db().uploads.find({"user_id": user_id}).sort("created_at", -1))


STATUS_ORDER = {"Multiple Mismatches": 0, "Mismatched": 1, "Missing in GSTR-2B": 2,
                "Missing in Purchase Register": 3, "Duplicate in Purchase Register": 4, "Matched": 5}


def get_results(upload_id: str) -> list[dict]:
    rows = list(get_db().reconciliation_results.find({"upload_id": upload_id}, {"_id": 0}))
    rows.sort(key=lambda r: (STATUS_ORDER.get(r.get("status"), 9),
                             r.get("invoice_2b") or r.get("invoice_pr") or ""))
    return rows


def results_frame(upload_id: str) -> pd.DataFrame:
    df = pd.DataFrame(get_results(upload_id))
    for c in ("date_2b", "date_pr"):
        if c in df:
            df[c] = pd.to_datetime(df[c])
    return df


def load_result(upload_id: str):
    """Rebuild a ReconResult from stored collections (used to regenerate the Excel report)."""
    from .engine import ReconResult
    db = get_db()
    strip = {"_id": 0, "upload_id": 0}
    res = ReconResult(
        rows=get_results(upload_id),
        gov=pd.DataFrame(list(db.government_data.find({"upload_id": upload_id}, strip))),
        pur=pd.DataFrame(list(db.purchase_data.find({"upload_id": upload_id}, strip))),
    )
    for r in res.rows:
        for c in ("date_2b", "date_pr"):
            r[c] = pd.Timestamp(r[c]) if r.get(c) else pd.NaT
        for c in ("gst_2b", "gst_pr", "gst_diff"):
            if r.get(c) is None:
                r[c] = float("nan")
    return res

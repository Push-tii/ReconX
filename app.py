"""ReconX — Flask entry point.  Run:  python app.py   then open http://127.0.0.1:5000"""
from __future__ import annotations

import io
import os
from datetime import datetime, timezone
from pathlib import Path

import bcrypt
import pandas as pd
from bson import ObjectId
from dotenv import load_dotenv
from flask import (Flask, abort, flash, jsonify, redirect, render_template, request, send_file, session,
                   url_for)
from flask_login import (LoginManager, UserMixin, current_user, login_required, login_user, logout_user)

from reconx import chatbot, db
from reconx.engine import reconcile, _read
from reconx.report import build_report

load_dotenv()
BASE = Path(__file__).parent
app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-only-change-me")
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
ALLOWED = {".xlsx", ".xls", ".csv"}

login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message_category = "info"


class User(UserMixin):
    def __init__(self, doc):
        self.id = str(doc["_id"])
        self.name = doc.get("name", "")
        self.email = doc["email"]


@login_manager.user_loader
def load_user(uid):
    doc = db.get_db().users.find_one({"_id": ObjectId(uid)})
    return User(doc) if doc else None


# ------------------------------------------------------------------ auth
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        if not email or len(pw) < 8:
            flash("Enter an email and a password of at least 8 characters.", "danger")
            return render_template("auth.html", mode="register")
        if db.get_db().users.find_one({"email": email}):
            flash("An account with this email already exists. Sign in instead.", "danger")
            return render_template("auth.html", mode="register")
        hashed = bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()
        res = db.get_db().users.insert_one({"name": name, "email": email, "password": hashed,
                                            "created_at": datetime.now(timezone.utc)})
        login_user(User({"_id": res.inserted_id, "name": name, "email": email}))
        return redirect(url_for("index"))
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        doc = db.get_db().users.find_one({"email": email})
        if doc and bcrypt.checkpw(request.form.get("password", "").encode(), doc["password"].encode()):
            login_user(User(doc))
            return redirect(request.args.get("next") or url_for("index"))
        flash("Email or password is incorrect.", "danger")
    return render_template("auth.html", mode="login")


@app.route("/logout")
def logout():
    logout_user()
    return redirect(url_for("login"))


# ------------------------------------------------------------------ pages
@app.route("/")
@login_required
def index():
    return render_template("index.html", runs=db.list_runs(current_user.id))


def _run_and_store(gov_df, pur_df, gov_name, pur_name, cycle):
    result = reconcile(gov_df, pur_df)
    return db.save_run(current_user.id, gov_name, pur_name, cycle, result)


@app.route("/reconcile", methods=["POST"])
@login_required
def run_reconcile():
    gov, pur = request.files.get("gov_file"), request.files.get("pur_file")
    cycle = request.form.get("cycle", "").strip()
    for f, label in ((gov, "GSTR-2B"), (pur, "Purchase Register")):
        if not f or not f.filename:
            flash(f"Choose a {label} file.", "danger")
            return redirect(url_for("index"))
        if Path(f.filename).suffix.lower() not in ALLOWED:
            flash(f"{label} file must be .xlsx, .xls or .csv.", "danger")
            return redirect(url_for("index"))
    try:
        uid = _run_and_store(_read(gov), _read(pur), gov.filename, pur.filename, cycle)
    except ValueError as e:
        flash(f"Could not read the files: {e}", "danger")
        return redirect(url_for("index"))
    return redirect(url_for("dashboard", upload_id=uid))


@app.route("/demo", methods=["POST"])
@login_required
def demo():
    d = BASE / "sample_data"
    uid = _run_and_store(_read(d / "GSTR_2B_July_2026.xlsx"), _read(d / "Purchase_Register_July_2026.xlsx"),
                         "GSTR_2B_July_2026.xlsx", "Purchase_Register_July_2026.xlsx", "July 2026 (sample)")
    return redirect(url_for("dashboard", upload_id=uid))


@app.route("/runs/<upload_id>")
@login_required
def dashboard(upload_id):
    run = db.get_run(upload_id, current_user.id) or abort(404)
    session.pop(f"chat_{upload_id}", None)
    return render_template("dashboard.html", run=run, upload_id=upload_id)


@app.route("/runs/<upload_id>/report.xlsx")
@login_required
def report(upload_id):
    run = db.get_run(upload_id, current_user.id) or abort(404)
    data = build_report(db.load_result(upload_id), run.get("cycle") or "")
    name = f"ReconX_Report_{(run.get('cycle') or upload_id).replace(' ', '_')}.xlsx"
    return send_file(io.BytesIO(data), as_attachment=True, download_name=name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ------------------------------------------------------------------ JSON API
@app.route("/api/runs/<upload_id>/results")
@login_required
def api_results(upload_id):
    run = db.get_run(upload_id, current_user.id) or abort(404)
    rows = db.get_results(upload_id)
    for r in rows:
        for k in ("date_2b", "date_pr"):
            r[k] = r[k].strftime("%d-%m-%Y") if r.get(k) else ""
    return jsonify({"summary": run["summary"], "rows": rows})


@app.route("/api/runs/<upload_id>/chat", methods=["POST"])
@login_required
def api_chat(upload_id):
    run = db.get_run(upload_id, current_user.id) or abort(404)
    q = (request.get_json(silent=True) or {}).get("question", "").strip()
    if not q:
        return jsonify({"error": "Type a question first."}), 400
    df = db.results_frame(upload_id)
    key = f"chat_{upload_id}"
    history = session.get(key, [])
    out = chatbot.answer(q, run["summary"], df, history)
    session[key] = (history + [{"role": "user", "content": q},
                               {"role": "assistant", "content": out["answer"]}])[-10:]
    return jsonify(out)


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG") == "1", port=int(os.getenv("PORT", 5000)))

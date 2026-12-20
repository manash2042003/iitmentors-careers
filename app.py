import json, os, re
from datetime import datetime, timezone
from functools import wraps
from dotenv import load_dotenv
from flask import Flask, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()
# Direct Tsenta API if a key is set, else Apify (or its offline mock). Both offer the same functions.
if os.environ.get("TSENTA_API_KEY", "").strip():
    import tsenta_client as apify  # noqa: E402
else:
    import apify_client as apify  # noqa: E402
import db as dbm  # noqa: E402
import resume  # noqa: E402
import security  # noqa: E402

app = Flask(__name__)
app.secret_key = security.secret_key()
app.config.update(MAX_CONTENT_LENGTH=6 * 1024 * 1024, SESSION_COOKIE_SAMESITE="Lax")
app.before_request(security.check_csrf)
app.jinja_env.globals["csrf_token"] = security.csrf_token
app.teardown_appcontext(dbm.close_db)
dbm.init_db()

FREE_CREDITS = int(os.environ.get("FREE_TRIAL_CREDITS", "3"))
PENDING = ("queued",)
FAILED_TERMINAL = ("failed", "refused", "rejected")


def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def dev(): return os.environ.get("DEV_MODE", "false").lower() == "true"
def live_allowed(): return os.environ.get("ALLOW_LIVE_APPLY", "false").lower() == "true" and not apify.is_mock()


@app.context_processor
def inject():
    u = None
    if "uid" in session:
        d = dbm.get_db()
        u = d.execute("SELECT * FROM users WHERE id=?", (session["uid"],)).fetchone()
        g.user_bal = dbm.balance(d, session["uid"]) if u else 0
    return dict(user=u, bal=getattr(g, "user_bal", 0), mock=apify.is_mock(), live=live_allowed(), dev=dev())


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if "uid" not in session:
            return redirect(url_for("auth"))
        return f(*a, **k)
    return w


def uid(): return session["uid"]


# ---------- credits (append-only ledger) ----------
def add_ledger(d, user_id, amount, reason, ref=None):
    d.execute("INSERT INTO ledger(user_id,amount,reason,ref) VALUES(?,?,?,?)", (user_id, amount, reason, ref))


def refund_once(d, app_row, reason):
    """Idempotent: the 'refunded' flag guarantees one refund per application."""
    cur = d.execute("UPDATE applications SET refunded=1 WHERE id=? AND refunded=0", (app_row["id"],))
    if cur.rowcount:
        add_ledger(d, app_row["user_id"], 1, reason, f"app:{app_row['id']}")


# ---------- auth ----------
@app.route("/", methods=["GET", "POST"])
@app.route("/auth", methods=["GET", "POST"])
def auth():
    if request.method == "POST":
        d = dbm.get_db()
        email, pw = request.form["email"].strip().lower(), request.form["password"]
        row = d.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        key = (request.remote_addr, email)
        if request.form["action"] == "signup":
            if row or len(pw) < 6 or "@" not in email:
                flash("Use a new email and a password of 6+ characters.", "error")
                return redirect(url_for("auth"))
            cur = d.execute("INSERT INTO users(email,pw_hash) VALUES(?,?)", (email, generate_password_hash(pw)))
            add_ledger(d, cur.lastrowid, FREE_CREDITS, "free_trial")
            d.commit(); session.clear(); session["uid"] = cur.lastrowid
            return redirect(url_for("profile"))
        if security.too_many_attempts(key):
            flash("Too many failed attempts. Try again in 15 minutes.", "error"); return redirect(url_for("auth"))
        if not row or not check_password_hash(row["pw_hash"], pw):
            security.record_fail(key)
            flash("Wrong email or password.", "error"); return redirect(url_for("auth"))
        security.clear_fails(key)
        session.clear(); session["uid"] = row["id"]
        return redirect(url_for("jobs"))
    return render_template("auth.html")


@app.get("/logout")
def logout():
    session.clear(); return redirect(url_for("auth"))


# ---------- profile ----------
@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    d = dbm.get_db()
    if request.method == "POST":
        f = {k: request.form.get(k, "").strip() for k in ("first_name", "last_name", "phone", "zip", "city", "state", "resume_url", "auth_us", "needs_sponsor")}
        if not re.fullmatch(r"\d{5}", f["zip"]):
            flash("Enter a 5-digit US ZIP code. Tsenta only supports US addresses.", "error")
            return redirect(url_for("profile"))
        for k in ("auth_us", "needs_sponsor"):
            if f[k] not in ("yes", "no"): f[k] = ""
        d.execute("UPDATE users SET first_name=?,last_name=?,phone=?,zip=?,city=?,state=?,resume_url=?,auth_us=?,needs_sponsor=? WHERE id=?",
                  (*f.values(), uid()))
        d.commit(); flash("Profile saved.", "ok")
        if "drive.google.com" in f["resume_url"]:
            flash("Saved, but a Google Drive link won't work for real applications: it opens a viewer page, not the PDF file.", "error")
        return redirect(url_for("profile"))
    gmail = None
    if hasattr(apify, "gmail_status"):  # direct Tsenta API only
        try:
            gmail = apify.gmail_status(f"u{uid()}")
        except apify.ApifyError as e:
            gmail = {"error": str(e)}
    return render_template("profile.html", gmail=gmail, has_resume=resume.exists(uid()))


@app.post("/resume")
@login_required
def resume_upload():
    err = resume.save(uid(), request.files.get("resume"))
    flash(err or "Resume uploaded.", "error" if err else "ok")
    return redirect(url_for("profile"))


@app.get("/resume")
@login_required
def resume_download():  # only ever the signed-in user's own file
    if not resume.exists(uid()):
        return redirect(url_for("profile"))
    return send_file(resume.path_for(uid()), mimetype="application/pdf", as_attachment=True, download_name="resume.pdf")


@app.post("/resume/delete")
@login_required
def resume_delete():
    resume.delete(uid()); flash("Resume deleted.", "ok")
    return redirect(url_for("profile"))


@app.errorhandler(413)
def too_large(_):
    flash("The resume must be 5 MB or smaller.", "error")
    return redirect(url_for("profile"))


@app.post("/gmail/<action>")
@login_required
def gmail_action(action):
    if not hasattr(apify, "gmail_link") or action not in ("connect", "disconnect"):
        return redirect(url_for("profile"))
    u = dbm.get_db().execute("SELECT * FROM users WHERE id=?", (uid(),)).fetchone()
    try:
        if action == "connect":  # Tsenta refuses any Google account other than this email
            return redirect(apify.gmail_link(f"u{uid()}", u["email"]))
        apify.gmail_disconnect(f"u{uid()}")
        flash("Gmail disconnected.", "ok")
    except apify.ApifyError as e:
        flash(str(e), "error")
    return redirect(url_for("profile"))


def profile_problem(u):
    miss = [n for n, k in (("first name", "first_name"), ("last name", "last_name"), ("phone", "phone"), ("ZIP", "zip")) if not u[k]]
    return f"Complete your profile first (missing: {', '.join(miss)})." if miss else None


def candidate_of(u):
    c = {"firstName": u["first_name"], "lastName": u["last_name"], "email": u["email"], "phone": u["phone"], "zip": u["zip"]}
    if u["city"]: c["city"] = u["city"]
    if u["state"]: c["state"] = u["state"]
    if u["auth_us"]: c["authorizedToWorkInUS"] = u["auth_us"] == "yes"       # only sent when the user told us
    if u["needs_sponsor"]: c["needsSponsorship"] = u["needs_sponsor"] == "yes"
    return c


# ---------- jobs ----------
@app.get("/jobs")
@login_required
def jobs():
    q = {k: request.args.get(k, "").strip() for k in ("query", "country", "workplaceType", "sponsorship", "onlyH1b")}
    results, note = [], None
    if any(q.values()):
        if apify.is_mock():
            results, note = apify.demo_jobs(), "Mock mode: showing the actor's sample jobs."
        else:
            inp = {"maxJobs": 10, "postedWithinDays": 7, "onlyApplicable": True,
                   **{k: v for k, v in q.items() if v and k != "onlyH1b"}}
            if q["onlyH1b"]: inp["onlyH1bEmployers"] = True
            try:
                rows = apify.search_jobs(inp, float(os.environ.get("MAX_CHARGE_SEARCH_USD", "0.10")))
                results = [r for r in rows if r.get("url")]
                if not results and apify.__name__ == "tsenta_client":
                    note = "No jobs matched. Try fewer filters or different words."
                elif not results:
                    note = "Search returned no jobs (a free Apify plan returns none). Showing sample jobs instead."
                    results = apify.demo_jobs()
            except apify.ApifyError as e:
                note, results = f"Search unavailable ({e}). Showing sample jobs instead.", apify.demo_jobs()
    return render_template("jobs.html", q=q, results=results, note=note)


# ---------- apply ----------
@app.post("/apply")
@login_required
def apply():
    d = dbm.get_db()
    u = d.execute("SELECT * FROM users WHERE id=?", (uid(),)).fetchone()
    url = request.form["job_url"].strip()
    if not url.startswith("http"):
        flash("Enter a valid job URL.", "error"); return redirect(url_for("jobs"))
    if not request.form.get("consent"):
        flash("Please tick the consent box to apply to this employer.", "error"); return redirect(url_for("jobs"))
    if (p := profile_problem(u)):
        flash(p, "error"); return redirect(url_for("profile"))
    sandbox = not live_allowed()
    if not sandbox and not u["resume_url"]:
        flash("Add a public resume URL to your profile for live applications.", "error"); return redirect(url_for("profile"))
    if not sandbox and hasattr(apify, "gmail_status"):  # live applications need the verification codes
        try:
            connected = apify.gmail_status(f"u{uid()}")["connected"]
        except apify.ApifyError:
            connected = False
        if not connected:
            flash("Connect your Gmail on the profile page before applying.", "error")
            return redirect(url_for("profile"))
    d.execute("BEGIN IMMEDIATE")  # one apply at a time from the check until the credit is reserved
    if d.execute("SELECT 1 FROM applications WHERE user_id=? AND job_url=? AND status NOT IN ('failed','refused','rejected')",
                 (uid(), url)).fetchone():
        flash("You already applied to this job.", "error"); return redirect(url_for("applications"))
    if dbm.balance(d, uid()) < 1:
        flash("No credits left.", "error"); return redirect(url_for("credits"))

    cur = d.execute("INSERT INTO applications(user_id,job_url,job_title,company,sandbox,consent_at) VALUES(?,?,?,?,?,?)",
                    (uid(), url, request.form.get("title", ""), request.form.get("company", ""), int(sandbox), now()))
    app_id = cur.lastrowid
    add_ledger(d, uid(), -1, "apply_reserved", f"app:{app_id}")
    d.commit()
    run_input = {"mode": "apply", "sandbox": sandbox, "jobUrls": [url], "candidate": candidate_of(u),
                 "candidateId": f"u{uid()}", "reviewBeforeSubmit": True, "waitMinutes": 4}
    if not sandbox:
        run_input["resumeUrl"] = u["resume_url"]
    try:
        run = apify.start_run(run_input, float(os.environ.get("MAX_CHARGE_APPLY_USD", "0.50")))
        d.execute("UPDATE applications SET run_id=? WHERE id=?", (run["id"], app_id))
    except apify.ApifyError as e:
        d.execute("UPDATE applications SET status='failed', error=? WHERE id=?", (str(e), app_id))
        refund_once(d, d.execute("SELECT * FROM applications WHERE id=?", (app_id,)).fetchone(), "start_failed_refund")
        flash(f"Could not start application: {e}", "error")
    d.commit()
    return redirect(url_for("applications"))


def classify(item):
    s = (item or {}).get("status", "")
    return {"SUBMITTED": "submitted", "NEEDS_REVIEW": "needs_review", "QUEUED": "in_progress",
            "SUBMITTING": "in_progress", "WAITING_FOR_GMAIL": "gmail_required", "REJECTED": "rejected",
            "REFUSED": "refused"}.get(s, "failed")


def reconcile(d, row):
    """Look at the Apify run for this application and update status / refund credits."""
    if row["status"] not in PENDING or not row["run_id"]:
        return row
    run = apify.get_run(row["run_id"])
    if run["status"] not in apify.TERMINAL:
        return row
    item, status, err = None, "failed", None
    if run["status"] == "SUCCEEDED":
        items = apify.get_items(run["defaultDatasetId"])
        item = items[0] if items else None
        status = classify(item)
        e = (item or {}).get("error")
        msg = e.get("message") if isinstance(e, dict) else e
        err = msg or (item or {}).get("failureReason")
    else:
        err = f"Run {run['status']}"
    if status == "gmail_required":
        out = apify.get_output(run.get("defaultKeyValueStoreId", ""))
        item = {**(item or {}), "gmailConnectUrl": out.get("gmailConnectUrl")}
    d.execute("UPDATE applications SET status=?, detail=?, error=?, tsenta_application_id=COALESCE(?,tsenta_application_id), updated=? WHERE id=?",
              (status, json.dumps(item) if item else None, err, (item or {}).get("applicationId"), now(), row["id"]))
    row = d.execute("SELECT * FROM applications WHERE id=?", (row["id"],)).fetchone()
    if status in FAILED_TERMINAL:
        refund_once(d, row, "apply_failed_refund")
    d.commit()
    return d.execute("SELECT * FROM applications WHERE id=?", (row["id"],)).fetchone()


@app.get("/applications")
@login_required
def applications():
    d = dbm.get_db()
    rows = d.execute("SELECT * FROM applications WHERE user_id=? ORDER BY id DESC", (uid(),)).fetchall()
    rows = [reconcile(d, r) if r["status"] in PENDING else r for r in rows]
    return render_template("applications.html", rows=rows, detail=lambda r: json.loads(r["detail"]) if r["detail"] else {})


@app.get("/api/pending")
@login_required
def api_pending():
    d = dbm.get_db()
    n = 0
    for r in d.execute("SELECT * FROM applications WHERE user_id=? AND status='queued'", (uid(),)).fetchall():
        try:
            if reconcile(d, r)["status"] not in PENDING: n += 1
        except apify.ApifyError:
            pass
    still = d.execute("SELECT COUNT(*) FROM applications WHERE user_id=? AND status='queued'", (uid(),)).fetchone()[0]
    return jsonify(changed=n, pending=still)


@app.get("/applications/<int:aid>/review")
@login_required
def review_form(aid):
    d = dbm.get_db()
    r = d.execute("SELECT * FROM applications WHERE id=? AND user_id=?", (aid, uid())).fetchone()
    if not r or r["status"] != "needs_review":
        return redirect(url_for("applications"))
    det = json.loads(r["detail"] or "{}")
    rv = det.get("review") or {}
    fields = rv.get("fields") or []
    return render_template("review.html", r=r, fields=fields, review_id=rv.get("reviewId") or det.get("reviewId"))


@app.post("/applications/<int:aid>/review")
@login_required
def review_submit(aid):
    d = dbm.get_db()
    r = d.execute("SELECT * FROM applications WHERE id=? AND user_id=?", (aid, uid())).fetchone()
    if not r or r["status"] != "needs_review":
        return redirect(url_for("applications"))
    decision = request.form["decision"]
    if decision not in ("approve", "reject"):
        return redirect(url_for("applications"))
    if decision == "reject":
        # Rejected forms are never charged by Tsenta: end it and refund the credit.
        try:
            apify.start_run({"mode": "review", "sandbox": bool(r["sandbox"]), "candidate": candidate_of(
                d.execute("SELECT * FROM users WHERE id=?", (uid(),)).fetchone()), "candidateId": f"u{uid()}",
                "applicationId": r["tsenta_application_id"], "reviewId": request.form.get("review_id"),
                "decision": "reject"}, 0.10)
        except apify.ApifyError:
            pass
        d.execute("UPDATE applications SET status='rejected', updated=? WHERE id=?", (now(), aid))
        refund_once(d, d.execute("SELECT * FROM applications WHERE id=?", (aid,)).fetchone(), "rejected_refund")
        d.commit(); flash("Application cancelled. Credit refunded.", "ok")
        return redirect(url_for("applications"))
    edits = [{"fieldId": k[2:], "value": v} for k, v in request.form.items() if k.startswith("f_") and v.strip()]
    u = d.execute("SELECT * FROM users WHERE id=?", (uid(),)).fetchone()
    inp = {"mode": "review", "sandbox": bool(r["sandbox"]), "candidate": candidate_of(u), "candidateId": f"u{uid()}",
           "applicationId": r["tsenta_application_id"], "reviewId": request.form.get("review_id"),
           "decision": "approve", "edits": edits, "waitMinutes": 4}
    try:
        run = apify.start_run(inp, float(os.environ.get("MAX_CHARGE_APPLY_USD", "0.50")))
    except apify.ApifyError as e:
        flash(f"Could not submit: {e}", "error"); return redirect(url_for("applications"))
    d.execute("UPDATE applications SET status='queued', run_id=?, updated=? WHERE id=?", (run["id"], now(), aid))
    d.commit(); flash("Approved. Submitting…", "ok")
    return redirect(url_for("applications"))


# ---------- credits ----------
PACKS = [("Starter", 299, 25), ("Placement Pro", 699, 65), ("Career Max", 1499, 150)]  # example prices; set your own

@app.get("/credits")
@login_required
def credits():
    rows = dbm.get_db().execute("SELECT * FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT 50", (uid(),)).fetchall()
    return render_template("credits.html", rows=rows, packs=PACKS)


@app.post("/credits/test")
@login_required
def credits_test():
    if not dev(): return "Not allowed", 403
    d = dbm.get_db(); add_ledger(d, uid(), 10, "dev_test_credits"); d.commit()
    return redirect(url_for("credits"))


if __name__ == "__main__":
    app.run(debug=dev(), port=5000)  # the debugger must never be on in production

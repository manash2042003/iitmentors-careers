"""Tsenta partner API client (https://docs.tsenta.com/api/).
Exposes the same functions as apify_client, so app.py can use either one.
A "run" here is one application: run id = applicationId (+ '#review' / '#answers' after a decision)."""
import os
import uuid
import requests

from apify_client import ApifyError, TERMINAL, demo_jobs as _all_demo_jobs  # noqa: F401

LIVE = "https://api.tsenta.com/api/v1/partner"
SANDBOX = "https://api-staging.autojobs.me/api/v1/partner"  # documented sandbox host
# Sample jobs listed in the direct API docs (fewer than the Apify actor's).
SAMPLES = ("warehouse-associate-night", "forklift-operator-day", "delivery-driver",
           "cashier-part-time", "customer-service-representative")


def _key():
    return os.environ.get("TSENTA_API_KEY", "").strip()


def is_mock():
    return False


def demo_jobs():
    return [j for j in _all_demo_jobs() if any(s in j["url"] for s in SAMPLES)]


def _call(method, path, body=None, headers=None, tries=1):
    base = SANDBOX if _key().startswith("sk_test_") else LIVE
    h = {"Authorization": f"Bearer {_key()}", **(headers or {})}
    for attempt in range(tries):
        try:
            r = requests.request(method, base + path, json=body, headers=h, timeout=30)
            break
        except requests.RequestException as e:
            if attempt == tries - 1:
                raise ApifyError(f"Could not reach Tsenta: {type(e).__name__}")
    if not r.ok:
        try:
            err = r.json()
            err = err.get("error", err)
            msg = (err.get("message") or err.get("code")) if isinstance(err, dict) else str(err)
        except ValueError:
            msg = r.text[:200]
        raise ApifyError(f"Tsenta {r.status_code}: {msg}", r.status_code)
    return r.json() if r.content else None


def _get(app_id, member=None):
    return _call("GET", f"/applications/{app_id}", headers={"X-Tsenta-Member": member} if member else None)


def start_run(run_input, max_charge=None):
    sandbox = run_input.get("sandbox", True)
    # Safety: a live key sends real applications, so never use one for a sandbox request.
    if sandbox != _key().startswith("sk_test_"):
        raise ApifyError("API key does not match the mode: use sk_test_ for sandbox, sk_live_ for live.", 400)
    member = run_input["candidateId"]

    if run_input["mode"] == "apply":
        cand = dict(run_input["candidate"])
        if run_input.get("resumeUrl"):
            cand["resumeUrl"] = run_input["resumeUrl"]
        res = _call("POST", "/applications", tries=2,  # same key on retry: never applies twice
                    headers={"Idempotency-Key": str(uuid.uuid4())},
                    body={"externalUserId": member, "jobUrl": run_input["jobUrls"][0],
                          "candidate": cand, "reviewBeforeSubmit": True})
        run_id = res["applicationId"]
    else:  # decision on an application that is waiting
        app_id, head = run_input["applicationId"], {"X-Tsenta-Member": member}
        if run_input.get("reviewId") == "answers":
            run_id = app_id + "#answers"
            # Tsenta has no "reject" for questions; unanswered ones expire unpaid after 7 days.
            if run_input["decision"] == "approve":
                _call("POST", f"/applications/{app_id}/answers", headers=head, body={
                    "answers": [{"questionId": e["fieldId"], "value": e["value"]} for e in run_input["edits"]]})
        else:
            run_id = app_id + "#review"
            body = {"reviewId": run_input["reviewId"], "decision": run_input["decision"]}
            if run_input["decision"] == "approve":
                body["edits"] = run_input.get("edits", [])
            _call("POST", f"/applications/{app_id}/review", headers=head, body=body)
    return {"id": run_id, "status": "RUNNING"}


def get_run(run_id):
    app_id, _, stage = run_id.partition("#")
    try:
        status = _get(app_id)["status"]
    except ApifyError:
        return {"status": "RUNNING"}  # try again on the next poll
    waiting = {"QUEUED", "SUBMITTING"}
    if stage:  # just decided: the old waiting status may still show for a moment
        waiting.add("NEEDS_REVIEW" if stage == "review" else "NEEDS_ANSWERS")
    return {"status": "RUNNING" if status in waiting else "SUCCEEDED", "defaultDatasetId": app_id}


def get_items(app_id):
    a = _get(app_id)
    if a["status"] == "NEEDS_ANSWERS":  # show questions on the same screen as a review
        fields = [{"fieldId": q["questionId"], "label": q.get("label"), "value": None, "needsAnswer": True,
                   "options": q.get("choices") or [{"label": o, "value": o} for o in q.get("options") or []]}
                  for q in a.get("questions", [])]
        a = {**a, "status": "NEEDS_REVIEW", "review": {"reviewId": "answers", "fields": fields}}
    return [a]


def get_output(_):
    return {}


# ---------- job search (jobs database: every job returned uses 1 unit of a monthly quota) ----------
import time
_cache = {}
CACHE_SECONDS = 3600  # the same search within an hour costs nothing
MAX_PAGES = 8
MAX_PER_SEARCH = 10   # keep each search small: the trial quota is 500 jobs in total


def catalog_usage():
    return _call("GET", "/catalog/usage")


def search_jobs(run_input, max_charge=None):
    """Same input as the Apify search actor; returns a list of job dicts (title, companyName, url, ...)."""
    params = {"postedWithinDays": run_input.get("postedWithinDays", 7), "canApply": "true"}
    for ours, theirs in (("query", "q"), ("country", "country"), ("workplaceType", "workplaceType"),
                         ("sponsorship", "sponsorship")):
        if run_input.get(ours):
            params[theirs] = run_input[ours]
    if run_input.get("onlyH1bEmployers"):
        params["employerH1b"] = "true"
    key = tuple(sorted(params.items()))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    usage = catalog_usage()
    if not usage.get("enabled"):
        raise ApifyError("Tsenta has not switched on job database access for this account yet", 403)
    if usage["remaining"] < 1:
        raise ApifyError("The job search quota is used up", 429)
    want = min(MAX_PER_SEARCH, run_input.get("maxJobs", MAX_PER_SEARCH), usage["remaining"])
    jobs, cursor = [], None
    for _ in range(MAX_PAGES):  # a page covers one slice of the time window, so many pages are nearly empty
        page = dict(params, limit=want - len(jobs), **({"cursor": cursor} if cursor else {}))
        r = _call("GET", "/catalog/jobs?" + "&".join(f"{k}={requests.utils.quote(str(v))}" for k, v in page.items()))
        jobs += r.get("jobs", [])
        cursor = (r.get("pagination") or {}).get("nextCursor")
        if len(jobs) >= want or not cursor:
            break
    _cache[key] = (time.time(), jobs)
    return jobs


# ---------- member's Gmail (for employer verification codes) ----------
def _member_headers(member):
    return {"X-Tsenta-Member": member}


def gmail_status(member):
    """{'connected': bool, 'status': connected|expired|not_connected, 'emailAddress': ...}"""
    try:
        return _call("GET", f"/users/{member}/gmail", headers=_member_headers(member))
    except ApifyError as e:
        if e.status == 404:  # Tsenta doesn't know this member yet
            return {"connected": False, "status": "not_connected", "emailAddress": None}
        raise


def gmail_link(member, email):
    """One-time link (1 hour) where the member approves access on Google's consent screen."""
    return _call("POST", f"/users/{member}/gmail/connect-links", {"email": email}, _member_headers(member))["url"]


def gmail_disconnect(member):
    _call("DELETE", f"/users/{member}/gmail", headers=_member_headers(member))

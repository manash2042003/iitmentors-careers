"""Apify REST wrapper (https://docs.apify.com/api/v2) + a local MOCK mode.
Actor = program in the cloud; Run = one execution; Dataset = its output rows.
Actor ids use '~' in URLs: tsenta/job-search-api -> tsenta~job-search-api."""
import os, time, uuid
import requests

BASE = "https://api.apify.com/v2"
SEARCH_ACTOR = "tsenta~job-search-api"
APPLY_ACTOR = "tsenta~job-applications-api"
TERMINAL = ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT")

SAMPLE_JOBS = [  # the actor's own sandbox sample jobs
    ("warehouse-associate-night-oakland", "Warehouse Associate (Night)", "Oakland, CA"),
    ("forklift-operator-day-south-san-francisco", "Forklift Operator (Day)", "South San Francisco, CA"),
    ("forklift-driver-weekends-san-leandro", "Forklift Driver (Weekends)", "San Leandro, CA"),
    ("warehouse-order-picker-am-brisbane", "Warehouse Order Picker (AM)", "Brisbane, CA"),
    ("seasonal-package-handler-overnight-san-bruno", "Seasonal Package Handler", "San Bruno, CA"),
    ("delivery-driver-san-francisco", "Delivery Driver", "San Francisco, CA"),
    ("cashier-part-time-san-francisco", "Cashier (Part time)", "San Francisco, CA"),
    ("line-cook-evening-san-francisco", "Line Cook (Evening)", "San Francisco, CA"),
    ("security-officer-overnight-san-francisco", "Security Officer (Overnight)", "San Francisco, CA"),
    ("customer-service-representative-san-francisco", "Customer Service Rep", "San Francisco, CA"),
]


def demo_jobs():
    return [{"title": t, "companyName": "Tsenta Sandbox Co.", "locations": [loc],
             "workplaceType": "ONSITE", "url": f"https://jobs.example.com/tsenta-partner-sandbox/{slug}"}
            for slug, t, loc in SAMPLE_JOBS]


class ApifyError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message); self.status = status


def is_mock():
    return not os.environ.get("APIFY_TOKEN")


def _headers():
    return {"Authorization": f"Bearer {os.environ['APIFY_TOKEN']}"}  # header, not URL: stays out of logs


def _check(r):
    if r.ok:
        return r
    try:
        msg = r.json().get("error", {}).get("message", r.text)
    except ValueError:
        msg = r.text
    raise ApifyError(f"Apify {r.status_code}: {msg}", r.status_code)


# ---------------- MOCK (local dev, no token) ----------------
_MOCK = {}

def _mock_items(inp):
    mode, url = inp.get("mode"), (inp.get("jobUrls") or [""])[0]
    if mode == "review":
        ok = inp.get("decision") == "approve"
        return [{"status": "SUBMITTED" if ok else "REJECTED", "applicationId": inp.get("applicationId"),
                 "charged": ok, "submission": {"kind": "confirmation_page"} if ok else None}]
    if mode == "status":
        return [{"status": "SUBMITTED", "applicationId": (inp.get("applicationIds") or ["?"])[0], "charged": False}]
    if "forklift" in url:
        return [{"status": "REFUSED", "failureReason": "not_supported", "error": "Mock: this employer is not supported", "charged": False}]
    if "cashier" in url:
        return [{"status": "SUBMITTED", "applicationId": "mock_" + uuid.uuid4().hex[:8], "ats": "mock-ats", "charged": False}]
    return [{"status": "NEEDS_REVIEW", "applicationId": "mock_" + uuid.uuid4().hex[:8], "ats": "mock-ats", "charged": False,
             "review": {"reviewId": "rv_" + uuid.uuid4().hex[:6], "fields": [
                 {"fieldId": "name", "label": "Full name", "value": "(from profile)", "needsAnswer": False},
                 {"fieldId": "relocate", "label": "Are you willing to relocate?", "value": None, "needsAnswer": True}]}}]


# ---------------- REAL ----------------
def search_jobs(run_input, max_charge):
    if is_mock():
        raise ApifyError("Mock mode: no search (add APIFY_TOKEN, paid plan)", 400)
    r = requests.post(f"{BASE}/acts/{SEARCH_ACTOR}/run-sync-get-dataset-items", headers=_headers(),
                      params={"maxTotalChargeUsd": max_charge}, json=run_input, timeout=290)
    return _check(r).json()


def start_run(run_input, max_charge):
    if is_mock():
        rid = "mock_" + uuid.uuid4().hex[:10]
        _MOCK[rid] = run_input
        return {"id": rid, "status": "READY", "defaultDatasetId": rid}
    r = requests.post(f"{BASE}/acts/{APPLY_ACTOR}/runs", headers=_headers(),
                      params={"maxTotalChargeUsd": max_charge}, json=run_input, timeout=30)
    return _check(r).json()["data"]


def get_run(run_id):
    if run_id.startswith("mock_"):
        return {"id": run_id, "status": "SUCCEEDED", "defaultDatasetId": run_id, "defaultKeyValueStoreId": run_id}
    return _check(requests.get(f"{BASE}/actor-runs/{run_id}", headers=_headers(), timeout=30)).json()["data"]


def get_items(dataset_id):
    if dataset_id.startswith("mock_"):
        return _mock_items(_MOCK.get(dataset_id, {}))
    r = requests.get(f"{BASE}/datasets/{dataset_id}/items", headers=_headers(),
                     params={"format": "json", "clean": "true"}, timeout=60)
    return _check(r).json()


def get_output(store_id):
    """The run's OUTPUT record (holds e.g. gmailConnectUrl). Shape not verified: read defensively."""
    if store_id.startswith("mock_"):
        return {}
    r = requests.get(f"{BASE}/key-value-stores/{store_id}/records/OUTPUT", headers=_headers(), timeout=30)
    return r.json() if r.ok else {}


def wait_for_run(run_id, poll=3, timeout=600):
    end = time.time() + timeout
    while time.time() < end:
        run = get_run(run_id)
        if run["status"] in TERMINAL:
            return run
        time.sleep(poll)
    raise ApifyError("Timed out waiting for run", 504)

"""Step 1: prove your token + the apply Actor work, for free (sandbox).
Run:  python sandbox_test.py"""
import json
from dotenv import load_dotenv
load_dotenv()
import apify_client as apify

run_input = {
    "mode": "apply",
    "sandbox": True,  # nothing reaches an employer, nothing is charged
    "jobUrls": ["https://jobs.example.com/tsenta-partner-sandbox/warehouse-associate-night-oakland"],
    "candidate": {"firstName": "Sam", "lastName": "Sandbox",
                  "email": "sam.sandbox@example.com", "phone": "+1 415 555 0100", "zip": "94103"},
    "waitMinutes": 4,
}
run = apify.start_run(apify.APPLY_ACTOR, run_input, max_charge_usd=0.10)
print("started run", run["id"], run["status"])
run = apify.wait_for_run(run["id"])
print("finished:", run["status"])
for item in apify.get_items(run["defaultDatasetId"]):
    print(json.dumps(item, indent=2)[:1500])

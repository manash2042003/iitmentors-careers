# Run it locally (start here)
```bash
cd tsenta-platform
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python app.py            # http://localhost:5000
```
**Three modes, chosen by `.env`:**
| Mode | `.env` | What happens |
|---|---|---|
| Mock | `APIFY_TOKEN` empty | Fake Apify, fully offline. Job names decide the outcome: "forklift" -> refused (refund), "cashier" -> submitted, others -> needs your review |
| Sandbox | add `APIFY_TOKEN` | Real Tsenta actor, free, nothing reaches employers. Job search needs a paid Apify plan, so without it the Jobs page shows the 10 sample jobs |
| Live | + `ALLOW_LIVE_APPLY=true` | Real applications ($0.08 each). Needs paid plan, resume URL, Gmail connect |

**Files:** `app.py` routes and credit logic, `apify_client.py` Apify calls + mock, `db.py` SQLite (users, append-only credit ledger, applications), `templates/` + `static/style.css` IIT Mentors-style UI.
**Moving into the IIT Mentors repo later:** `apify_client.py` and the `reconcile`/`refund_once` logic in `app.py` are the reusable core; the rest is UI/auth you'd replace with theirs.
**Verified in sandbox (real actor):** apply -> NEEDS_REVIEW -> approve -> SUBMITTED works. The actor only accepts a 5-digit **US ZIP** (an Indian PIN gives invalid_candidate), so the product targets US jobs.
**Known gaps (to do before real users):** CSRF protection, Razorpay payments, Apify webhook instead of polling (needs a public URL), hosted resume upload, Gmail connect flow untested (OUTPUT record shape unverified), real job search untested (needs paid Apify plan).

---
# Job platform on Tsenta + Apify: a beginner's walkthrough

## 1. Concepts
| Term | Meaning |
|---|---|
| **Actor** | A program that runs on Apify's cloud. Yours: `tsenta/job-search-api`, `tsenta/job-applications-api`. |
| **Run** | One execution of an Actor with a JSON **input**. Has a status: READY, RUNNING, SUCCEEDED, FAILED, ABORTED, TIMED-OUT. |
| **Dataset** | The rows a run outputs (one row per job / application). |
| **Token** | Your password for the Apify API. Lives on the server only. |
| **Pay-per-event** | Search: $0.005 per job returned. Apply: $0.08 per application actually sent. Sandbox and failed applications are free. |
| **maxTotalChargeUsd** | A per-run spending cap. The backend always sets it. |

Why a backend? The browser must never hold your token. Flow:
`Browser -> your Flask server (has token) -> Apify -> Tsenta`.

## 2. Get a token
1. Sign up at https://console.apify.com (free).
2. Settings -> API & Integrations -> copy your **Personal API token**.
3. `cp .env.example .env` and paste it after `APIFY_TOKEN=`.
Search needs a **paid Apify plan** (free plans get one row saying so). The apply sandbox is free.

## 3. Sandbox test first (free, safe)
```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python sandbox_test.py
```
Expect a filled sample form, `status: NEEDS_REVIEW`, one question left for you, `charged: false`.
Only the 10 sample URLs in the Actor's readme work in the sandbox (plus real job URLs, read from the URL alone).

## 4. Inputs and outputs
- **Search** input (needs at least one of query/roleFamily/jobType/state/city/companyName/companyDomain): `query, country, workplaceType, salaryMin, postedWithinDays (1-30), maxJobs (<=300), onlyApplicable`.
  Output row: `title, companyName, locations, workplaceType, salaryMin/Max, sponsorship, postedAt, url, canApply, listingId`.
- **Apply** input: `mode ("apply"|"check"|"status"|"review"), sandbox, jobUrls (<=50, employer's own page, not LinkedIn etc.), candidate{firstName,lastName,email,phone,zip}, resumeUrl (live only), reviewBeforeSubmit`.
  Output row: `status (SUBMITTED, NEEDS_REVIEW, REFUSED, FAILED...), applicationId, ats, review, failureReason, charged, nextStep`.
- Apply is **slow** (minutes), so we use start run -> poll status -> read dataset. Search is quick, so one call does it all (`run-sync-get-dataset-items`, 300 s limit). See `apify_client.py`.

## 5. Run the app
```bash
python app.py     # open http://localhost:5000
```
Search -> click **Apply (sandbox)** -> watch status poll to NEEDS_REVIEW.
Tip: search uses `onlyApplicable=true` so every result is something Tsenta can apply to.

## 6. Going live (only when ready)
1. Paid Apify plan; candidate has given you permission.
2. Candidate resume as public HTTPS PDF (`resumeUrl`).
3. Set `ALLOW_LIVE_APPLY=true`, send `sandbox:false` from the client.
4. First live run returns `gmailConnectUrl` (in the run's OUTPUT record): the candidate opens it once so Tsenta can read employer verification codes.
5. Keep `reviewBeforeSubmit: true`; approve with `mode: "review"` (`applicationId`, `reviewId`, `decision`, `edits` for each `needsAnswer` field).
6. Poll later with `mode: "status"` for applications still in progress.
Each candidate can be applied to each job only once. `deleteCandidate` erases their data.

## 7. Next steps
Save candidates and applications in a database (SQLite), add user login, add the `review` form UI, add Apify webhooks instead of polling.

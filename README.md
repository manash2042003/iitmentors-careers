# IIT Mentors Careers: auto-apply to US jobs (Flask + Tsenta API)

Users search US jobs, give consent per employer, review the filled form and submit. Tsenta fills the employer's form.
Credits: 1 credit = 1 application, reserved on apply, refunded if it fails or is rejected.

## Run locally
```bash
python -m venv venv
venv\Scripts\activate          # Mac/Linux: source venv/bin/activate
pip install -r requirements.txt
copy .env.example .env         # Mac/Linux: cp .env.example .env
python app.py                  # http://127.0.0.1:5000
```

## Modes (chosen by `.env`)
| Mode | `.env` | Result |
|---|---|---|
| Mock | no keys | Offline fake provider, for UI work |
| Sandbox | `TSENTA_API_KEY=sk_test_...` | Real Tsenta API with fake employers, nothing charged |
| Live | `TSENTA_API_KEY=sk_live_...` and `ALLOW_LIVE_APPLY=true` | Real applications, charged $0.06 each |
| Apify | `APIFY_TOKEN=...` (and no Tsenta key) | Older route via the Apify actors, $0.08 each |

A sandbox key can never send a live request, and a live key can never send a sandbox one (`tsenta_client.start_run`).

## Status
**Works in sandbox (tested end to end):** signup/login, profile, job search (Tsenta jobs database), apply, review/approve/reject,
screening questions, refunds, duplicate-apply block, Gmail connect link, resume upload (local), CSRF, login rate limit.

**Not done:**
- Razorpay payments (the Credits page shows packs, buttons disabled).
- Resume storage that Tsenta can download from (needs a public HTTPS PDF URL; live mode reads `resume_url`).
- Status updates by webhook (the app polls instead; webhooks need a public URL).
- Real (live) applications: never tested. Use the free trial for the first one.
- Password reset, email verification, admin view, error monitoring.

## Things to know about Tsenta
- US only as far as documented: a 5-digit US ZIP is required (an Indian PIN code is rejected with `invalid_candidate`).
- Jobs database: trial of 500 returned listings to 2027-01-31, then $500/month. Each returned job uses 1 unit.
  `search_jobs` caches identical searches for an hour and returns at most 10 jobs per search.
- Application price $0.06, failed applications are refunded. The first credit purchase ends the 25-application free trial.
- Live applications need: a public PDF `resumeUrl` (no redirects), the candidate's Gmail connected (or another mail source),
  and the candidate's permission for each employer.
- Job boards (LinkedIn, Indeed...) and staffing agencies are refused.

## Go-live checklist (first real application)
1. One consenting person with a US address, ZIP and a resume.
2. Resume as a direct public HTTPS PDF link (not a Google Drive viewer link).
3. Their Gmail connected on the Profile page (the account email must be that Gmail).
4. Live key in `.env`, `ALLOW_LIVE_APPLY=true`, restart. The red LIVE banner must show.
5. Apply to one job with the free trial. Buy credit only after the 25 free applications are used.

## Merging into the IIT Mentors repo
- Reusable core: `tsenta_client.py` (API calls), the credit ledger and `refund_once`/`reconcile` in `app.py`, `security.py`.
- Replace: login/users (use IIT Mentors' own), `resume.py` (use their file storage), `db.py` (use their database), templates/CSS.
- Keep `TSENTA_API_KEY` and all secrets on the server only. Never put them in frontend code.
- Money: store prices and balances in whole units (credits, paise). Keep the ledger append-only.

## Files
`app.py` routes and credit logic · `tsenta_client.py` Tsenta API · `apify_client.py` Apify route and mock · `db.py` SQLite ·
`security.py` CSRF/rate limit/secret key · `resume.py` resume storage · `templates/`, `static/style.css` UI.

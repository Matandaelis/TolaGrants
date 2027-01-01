# Tola Grants

A fresh, lightweight grants and impact workspace: Django 5.2 LTS, Python 3.12+, server-rendered HTML and locally bundled HTMX. SQLite works out of the box; PostgreSQL is optional. No Node build, search cluster, billing service or background queue is required.

## Start locally

```sh
cd modern
uv venv --python 3.12
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver 127.0.0.1:18820
```

Open http://127.0.0.1:18820, sign in, create a workspace, add a donor, then add a grant. Inside a grant, define KPIs, record results/evidence and spending, and plan donor reports. Workspace owners can create team accounts; users can change their own passwords. Roles: owner (team + data), editor (data), viewer (read/export).

Optional demo: `python manage.py demo --username YOUR_USERNAME`. It creates a separate organization and never resets passwords.

## Reports and calculations

Amounts use Decimal and remain separate by currency; this is grant budget tracking, not bank reconciliation. KPI sum/latest/average aggregation is explicit. Average is an unweighted arithmetic mean, so do not use it for population-weighted percentages without preprocessing. Progress compares actual against baseline and target, supports decreasing targets and overachievement, and shows no data distinctly from zero.

Reports use observations and expenses within the selected period; remaining budget includes spending through period end. Current KPI target/baseline apply to draft reports. Finalization preserves figures, donor/grant labels and narrative in an immutable snapshot. Later corrections require a new report. CSV export escapes formula-like cells. Browser Print → Save as PDF gives a clean donor copy. No email is sent automatically.

## Import legacy grants

See the [sample file](examples/grants.csv). The implemented bridge accepts a mapped CSV of grants and donors, validates all rows, and defaults to dry run:

```sh
python manage.py import_grants examples/grants.csv --organization 1
python manage.py import_grants examples/grants.csv --organization 1 --apply
```

Never connect the modern migrations to the legacy database. Raw legacy Django dumps, historical KPI observations, attachments and multi-donor award splits require explicit mapping; the importer does not silently reinterpret them.

## Verification

```sh
python -m pytest --cov=grants --cov-fail-under=70
ruff check .
ruff format --check .
python manage.py check
python manage.py makemigrations --check --dry-run
```

`tests/browser.cjs` exercises the full browser flow, HTMX filtering, no-JS fallback and mobile layout. Set `PLAYWRIGHT_MODULE`, `CHROME_PATH`, `TOLA_URL` and `TOLA_LOGIN_FILE` as needed. It creates a dedicated acceptance workspace on the development database.

## Deploy

Use a fresh database and back it up regularly. Set `DJANGO_DEBUG=0`, a new random `DJANGO_SECRET_KEY` of at least 50 characters, `DJANGO_ALLOWED_HOSTS`, and optional `DJANGO_TIME_ZONE`. Never reuse the legacy secret. Serve behind HTTPS and configure rate limiting on login at the reverse proxy. Do not enable forwarded-proto trust unless your trusted proxy strips client-supplied headers.

Runtime packages are pinned in `requirements.lock`. Run `python manage.py migrate`, `python manage.py collectstatic --noinput`, then `gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 2`. SQLite is suitable for a small single-instance deployment. For concurrent teams set `DATABASE_URL` (for example from the Vercel Neon integration) or POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_HOST and POSTGRES_PORT. PostgreSQL integration is not yet exercised by the local SQLite test suite.

Vercel deploys the app from `modern/` with zero configuration: it reads `pyproject.toml`, runs `collectstatic`, and serves the WSGI app from `config/wsgi.py`. Set `DJANGO_DEBUG=0` and a random `DJANGO_SECRET_KEY`, connect Postgres (the Neon integration provides `DATABASE_URL`), and run `python manage.py migrate` against that database. When the `VERCEL` system variable is present, the Vercel preview and production hosts are added to `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`, and forwarded HTTPS is trusted because Vercel's edge proxy sets it.

Build from the repository root using `docker build -t tola-grants modern`. Mount a writable `/data` volume for SQLite and pass the production environment. Run migrations and collectstatic before starting the service. Production TLS, backups, mail delivery, password-reset email configuration and public hosting are deployment responsibilities; this guide covers local setup.

HTMX 2.0.11 is vendored under its BSD 2-Clause license. The core application has only Django, Django REST Framework, WhiteNoise, Gunicorn and psycopg as direct runtime dependencies.

## REST API

A JSON API is available under `/api/` for every organization-scoped record:

| Endpoint | Methods |
| --- | --- |
| `/api/me/` | GET current user and organization roles |
| `/api/organizations/` | GET |
| `/api/donors/` | GET, POST, PUT, PATCH, DELETE |
| `/api/grants/` | GET, POST, PUT, PATCH, DELETE; `GET /api/grants/<id>/summary/` adds spend and KPI progress |
| `/api/kpis/` | GET, POST, PUT, PATCH, DELETE |
| `/api/observations/` | GET, POST, PUT, PATCH, DELETE |
| `/api/expenses/` | GET, POST, PUT, PATCH, DELETE |
| `/api/reports/` | GET, POST, PUT, PATCH, DELETE; `GET /api/reports/<id>/data/` returns the report figures, `POST /api/reports/<id>/finalize/` locks them |
| `/api/programs/` | GET, POST, PUT, PATCH, DELETE |
| `/api/program-funding/` | GET, POST, PUT, PATCH, DELETE; links a grant to a program with an allocated `amount` (`?program=`, `?grant=`, `?q=` search) |
| `/api/tokens/` | GET, POST, DELETE; personal API tokens. `POST {"name": "..."}` returns the secret `token` once; `DELETE /api/tokens/<id>/` revokes it |

Authenticate with HTTP Basic (`curl -u user:password https://…/api/grants/`), with a personal API token (`Authorization: Bearer tola_…`, sent as `curl -H "Authorization: Bearer $TOKEN" https://…/api/grants/`), or with the existing browser session cookie (include `X-CSRFToken` on unsafe methods). Create tokens with `POST /api/tokens/` while signed in (or over Basic auth): only a SHA-256 hash is stored, `prefix` identifies the token in listings, and `last_used_at` is updated at most once a minute. Tokens act with the owner's memberships and role, stop working when revoked or when the user is deactivated, and cannot themselves create or revoke tokens — those actions require a password or browser session so a leaked token cannot outlive its revocation. Lists are paginated (50 per page) and support `?organization=`, `?grant=`, `?kpi=`, `?program=`, `?status=`, `?finalized=true|false` and `?q=` filters where relevant. Records are limited to organizations the caller belongs to: viewers can read and export, while owners and editors can write. Creating a record requires the `organization` (or parent `grant`/`kpi`) the caller may edit; writes run the same model validation as the HTML forms, `created_by` is set by the server, parent links and organization cannot be changed after creation, and finalized reports are read-only. Program funding grants must be in the same workspace and currency as the program, each grant can fund a program once, and the only funding grant for a donor that has scheduled program reports cannot be unlinked. The API root at `/api/` lists all endpoints. Signed-in members manage their own tokens on the **API tokens** page (`/api-tokens/`, linked in the sidebar): create a token by name, copy the secret while it is shown once, and revoke any token later.

### API token examples

Create a token with your password (or browser session) and copy the secret from
the response — it is shown only once:

```bash
curl -u alice@example.org:your-password \
  -X POST https://tolagrants.vercel.app/api/tokens/ \
  -H "Content-Type: application/json" \
  -d '{"name": "Quarterly report export"}'
```

```json
{
  "id": 4,
  "name": "Quarterly report export",
  "prefix": "0a7d67a5",
  "created_at": "2027-01-01T06:12:06.699662Z",
  "last_used_at": null,
  "token": "tola_0a7d67a5_..."
}
```

Export the token for the examples below. It works in place of your password on
every endpoint except `/api/tokens/`:

```bash
export TOLA_TOKEN="tola_0a7d67a5_..."
export TOLA_API="https://tolagrants.vercel.app"
```

Read who you are and which workspaces and roles you have:

```bash
curl -H "Authorization: Bearer $TOLA_TOKEN" "$TOLA_API/api/me/"
```

List records with a filter. Lists are paginated 50 per page and return `count`,
`next`, `previous` and `results`:

```bash
curl -H "Authorization: Bearer $TOLA_TOKEN" "$TOLA_API/api/grants/?q=water"
```

Create a donor and a grant in one of your workspaces (use the `organization`
id from `/api/me/`):

```bash
curl -H "Authorization: Bearer $TOLA_TOKEN" -H "Content-Type: application/json" \
  -X POST "$TOLA_API/api/donors/" \
  -d '{"organization": 1, "name": "River Trust", "email": "grants@rivertrust.org"}'

curl -H "Authorization: Bearer $TOLA_TOKEN" -H "Content-Type: application/json" \
  -X POST "$TOLA_API/api/grants/" \
  -d '{"organization": 1, "donor": 1, "title": "Clean water programme", "reference": "RT-2027-01", "amount": "25000.00", "currency": "GBP", "start_date": "2027-01-01", "end_date": "2027-12-31"}'
```

Update or delete a record by id. Viewer tokens can read, but writes return 403:

```bash
curl -H "Authorization: Bearer $TOLA_TOKEN" -H "Content-Type: application/json" \
  -X PATCH "$TOLA_API/api/grants/1/" -d '{"description": "Phase two approved"}'

curl -H "Authorization: Bearer $TOLA_TOKEN" -X DELETE "$TOLA_API/api/grants/1/"
```

Fetch a grant's spend and KPI summary, or a report's figures:

```bash
curl -H "Authorization: Bearer $TOLA_TOKEN" "$TOLA_API/api/grants/1/summary/"
curl -H "Authorization: Bearer $TOLA_TOKEN" "$TOLA_API/api/reports/1/data/"
```

A Python script using only the standard library, following pagination:

```python
import json
import os
import urllib.request

api = os.environ.get("TOLA_API", "https://tolagrants.vercel.app")
headers = {"Authorization": f"Bearer {os.environ['TOLA_TOKEN']}"}

url = f"{api}/api/grants/"
while url:
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request) as response:
        page = json.load(response)
    for grant in page["results"]:
        print(grant["id"], grant["title"])
    url = page["next"]
```

Revoke a token with your password or browser session. A token cannot create or
revoke tokens, so a leaked token cannot replace itself after you revoke it:

```bash
curl -u alice@example.org:your-password -X DELETE "$TOLA_API/api/tokens/4/"
```

The same management is available in the browser on the **API tokens** page at
`/api-tokens/`.

## Programs

Open Programs → New program. Set the budget and dates, then link funding grants
in the same currency and workspace. Add program KPIs with a baseline, target
and aggregation. Record activities manually or import partner CSV data from
the target program. Use a consistent source name and unique event references.
Map date, location, beneficiary count and event reference, optionally mapping
both KPI name and value. Dates use YYYY-MM-DD. Preview and confirm within
15 minutes. Each upload supports 500 rows and 100 KB. Invalid or repeated
rows stop the entire batch. Only upload aggregate data without personal details.

Reach counts contacts. Repeat visits count again. For multiple indicators
from one activity, use different references and record reach only once.
Filter by location to see local results against the program-wide targets.
Schedule reports for funding donors with a period and due date. Reports cover
all program locations. Finalize to lock the figures, then print or save as PDF.
Sending to donors is manual. Previous application versions are available in Git history.

## Program API reporting

Configure TOLA_PROGRAM_FEEDS in the server environment as JSON. Each organization ID maps feed names to an HTTPS endpoint without query parameters, the name of a server-side bearer token environment variable and a list of local program IDs. Use stable short feed names (at most 95 characters). Example for organization 7 and program 42:

```json
{"7":{"Survey":{"programs":[42],"url":"https://partner.example.org/results","token_env":"SURVEY_TOKEN"}}}
```

Restart the app after changing configuration. Set SURVEY_TOKEN separately in the deployment secret store. Never put credentials in the URL or commit them. The server requests GET /results?program_id=42 with a bearer token. Use a trusted partner endpoint returning application/json, at most 100 KB and 500 flat, uniformly shaped rows. Every row must have the requested numeric program_id. Only send aggregated non-personal activity data.

```json
{"results":[{"program_id":42,"date":"2026-04-01","location":"East","beneficiaries":24,"reference":"event-27","kpi":"Delay","value":6}]}
```

An editor opens a program, selects **Import CSV or API**, fetches a feed, maps the columns and confirms a preview within 15 minutes. KPI names must already exist for that program. Reusing an event reference within the same source and program rejects the batch. This is a manual import, with no scheduled sync or automatic overwrites. Reports show whole-program results, including each source and the funding grants. Finalizing freezes this data. Older frozen reports keep their original contents.

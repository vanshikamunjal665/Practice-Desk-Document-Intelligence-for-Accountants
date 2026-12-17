# Practice Desk — Document Intelligence for Accountants

Practice Desk is a small, end-to-end full-stack application for accounting practices. Firms sign up, create isolated client workspaces, upload invoices/notices/agreements, inspect structured extraction, and ask evidence-backed questions with page citations. It uses only Python, Streamlit, FastAPI, SQLite, PyMuPDF, pdfplumber, Tesseract OCR, Pillow, pandas, scikit-learn TF-IDF and bcrypt — no paid AI APIs, no external databases and no queues/services to operate.

**Status:** working prototype with a deployed demo. The backend is deployed on Railway and the Streamlit frontend is deployed on Streamlit Community Cloud. Deployment instructions below are retained for reproducibility.

**Public repository:** <https://github.com/vanshikamunjal665/Practice-Desk-Document-Intelligence-for-Accountants>

**Audited `main` commit:** `371702203696702a55d747d6651083368e0eeda6`

---

## 1. Project structure

```
Practice-Desk/
├─ app/
│  ├─ backend/
│  │  ├─ main.py                 FastAPI app, CORS, health, lifespan
│  │  ├─ config.py               Environment configuration (no secrets)
│  │  ├─ db.py                   SQLite schema and connection helpers
│  │  ├─ auth.py                 bcrypt hashes, sessions, current_user
│  │  ├─ security.py             firm/client access checks (server side)
│  │  ├─ schemas.py              Request contracts
│  │  ├─ seed.py                 Idempotent demo seeding
│  │  ├─ routers/                auth, firms, clients, documents, search, chat, exports
│  │  └─ services/               storage, ocr, extraction, invoice, tables, indexing, worker
│  └─ frontend/
│     ├─ app.py                  Streamlit UI (9 screens)
│     └─ api.py                  HTTP client with configurable backend URL
├─ tests/                        Pytest evaluation suite
├─ scripts/
│  ├─ init_db.py                 Initialise SQLite
│  ├─ run_backend.py             Start Uvicorn
│  ├─ run_frontend.py            Start Streamlit
│  └─ evaluate.py                Generates evaluation/RESULTS.md
├─ demo_data/                    Supplied fixtures (original folder structure)
├─ evaluation/                   Generated evaluation report
├─ HLD/                          High-level design
├─ LLD/                          Low-level design
├─ railway.json, Procfile        Railway deployment configuration
├─ .streamlit/                   Streamlit deployment configuration
├─ requirements.txt
├─ .env.example
└─ .gitignore
```

## 2. Local setup (Windows / macOS / Linux)

Python 3.10+ is required (tested with 3.12).

```powershell
cd C:\Users\<YOUR_USERNAME>\Desktop\Practice-Desk-Document-Intelligence-for-Accountants
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### Tesseract OCR

OCR is used only for scanned pages and image uploads. Text PDFs do not invoke it.

- Windows: `winget install --id tesseract-ocr.tesseract -e --accept-source-agreements --accept-package-agreements`
  (the installer may place `tesseract.exe` at `%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe`; the app auto-detects this path)
- macOS: `brew install tesseract`
- Debian/Ubuntu: `sudo apt-get install tesseract-ocr`

Set `TESSERACT_CMD` in `.env` if auto-detection fails. Check with `curl http://localhost:8000/api/health` → `ocr_available`.

### Environment

Copy `.env.example` to `.env` and adjust if needed. Defaults work locally:

- Data and SQLite: `./data/practice_desk.db`, `./data/uploads/`, `./data/extracted/`
- Backend: `http://localhost:8000`
- Frontend reads `PRACTICE_DESK_API_URL`, or Streamlit secret `api_url`

## 3. Run locally

Terminal 1 — initialise and start the backend:

```powershell
python scripts/init_db.py
python -m app.backend.seed                 # optional demo users/firms/clients
python -m uvicorn app.backend.main:app --reload --host 0.0.0.0 --port 8000
```

Terminal 2 — start the frontend:

```powershell
streamlit run app/frontend/app.py
```

Open <http://localhost:8501>. Interactive API docs: <http://localhost:8000/docs>.

To seed the demo fixtures as real uploads (jobs process in the background):

```powershell
python -m app.backend.seed --documents
```

## 4. Demo users

Run `python -m app.backend.seed` first to create the demo users. Demo credentials are intentionally not documented in the public repository; use temporary credentials supplied through the private submission channel, or choose local credentials when creating a practice.

| Email | Firm | Role / access |
|---|---|---|
| `owner@atlas.demo` | Atlas Advisory | Owner, all clients |
| `admin@atlas.demo` | Atlas Advisory | Admin, all clients |
| `accountant@atlas.demo` | Atlas Advisory | Accountant assigned to Juniper + Cedar, **not** Meridian |
| `unassigned@atlas.demo` | Atlas Advisory | Member with no client assignment |
| `client.juniper@atlas.demo` | Atlas Advisory | Client user, Juniper only |
| `client.meridian@atlas.demo` | Atlas Advisory | Client user, Meridian only |
| `client.cedar@atlas.demo` | Atlas Advisory | Client user, Cedar only |
| `owner@summit.demo` | Summit Bookkeeping | Separate firm owner |
| `accountant@summit.demo` | Summit Bookkeeping | Separate firm accountant |

Never commit demo passwords, session tokens or Streamlit secrets.

## 5. Tests and evaluation

```powershell
python -m pytest -q
python scripts/evaluate.py
```

`pytest` runs repeatable checks for extraction, OCR, tables, clause retrieval and page citations, no-answer behaviour, deduplication, background retry and failure isolation, tenant isolation, chat isolation, cache reuse/invalidation and JSON export. OCR tests skip (rather than falsely pass) when Tesseract is missing.

`scripts/evaluate.py` writes `evaluation/RESULTS.md` with **input, expected, observed, pass/fail and explanation** for every check.

## 6. API overview

Base URL: `http://localhost:8000`. All endpoints except `/api/health`, `/api/auth/register` and `/api/auth/login` require header `X-Session-Token: <token>`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Status, OCR availability, queue depth |
| POST | `/api/auth/register` / `login` / `logout` | Sessions (bcrypt, 24h) |
| GET | `/api/auth/me` | User, firms, accessible clients, active context |
| POST | `/api/auth/active-context` | Switch active firm/client (authorised) |
| POST / GET | `/api/firms`, `/api/firms/{id}/members` | Firms and members |
| POST / GET | `/api/clients`, `/api/clients/{id}/assignments` | Workspaces and assignments |
| POST | `/api/documents/upload` | Batch upload, dedupe, enqueue (202) |
| GET | `/api/documents?firm_id&client_id` | Metadata and all three statuses |
| GET | `/api/documents/{id}` / `/pages` / `/extracted` | Metadata, transcription, structured data |
| POST | `/api/documents/{id}/retry` | Retry a failed job; each processing cycle has the configured automatic attempt bound |
| GET | `/api/documents/{id}/file` | Original file (authorised) |
| GET | `/api/documents/{id}/page-image?page&bbox` | Cited page with optional highlight |
| POST | `/api/search` | Ranked evidence and answer |
| POST / GET / DELETE | `/api/chat`, `/api/chat/history` | Scoped chat |
| GET | `/api/exports/documents/{id}` | Downloadable JSON export |
| GET | `/api/exports/workspace?firm_id&client_id` | Workspace JSON export |

Upload example:

```powershell
curl -X POST http://localhost:8000/api/documents/upload `
  -H "X-Session-Token: $TOKEN" `
  -F "firm_id=1" -F "client_id=1" `
  -F "files=@demo_data/UBI_SDE_Dense_Demo_Fixtures/04_OCR_And_Recovery/01_text_invoice.pdf"
```

Search example:

```powershell
curl -X POST http://localhost:8000/api/search `
  -H "X-Session-Token: $TOKEN" -H "Content-Type: application/json" `
  -d '{"firm_id":1,"client_id":3,"query":"claim deadline for delayed temperature-controlled shipment","top_k":5}'
```

## 7. Deploy the backend on Railway (no deployment is performed by this repo)

1. Push this repository to GitHub (public).
2. Railway → **New Project → Deploy from GitHub repo**; select the repo.
3. Add a **Persistent Volume** to the service and mount it at **`/data`**. Railway does **not** keep files on the ephemeral container filesystem after a redeploy; without this volume uploads and SQLite are lost.
4. Set environment variables in Railway:
   - `PRACTICE_DESK_PRODUCTION=1` (makes the default data dir `/data`)
   - `RAILWAY_ENVIRONMENT` is already set by Railway; the app also uses it as a production signal
   - `PRACTICE_DESK_MAX_FILE_MB=25`, `PRACTICE_DESK_MAX_ATTEMPTS=3`
   - `TESSERACT_CMD` only if the Nixpacks image does not put `tesseract` on `PATH`
5. `railway.json` starts `uvicorn app.backend.main:app --host 0.0.0.0 --port $PORT` and checks `/api/health`.
6. The Railway build image installs Tesseract. OCR pages fail with a clear `extraction` error if the binary is unavailable at runtime; text PDFs continue to work.
7. Free-plan limits: use one small instance, a volume within the free allowance, and keep files ≤25 MB. The in-memory TF-IDF index is rebuilt from SQLite after each restart (no paid cache or vector database).

**Local check of production paths:** set `PRACTICE_DESK_DATA_DIR=/data` (or production flag) and confirm `GET /api/health` reports `/data/practice_desk.db`.

## 8. Deploy the frontend on Streamlit Community Cloud

1. Fork/select the public GitHub repo.
2. New app → repository → main file `app/frontend/app.py`.
3. In **Secrets**, add:

   ```toml
   [default]
   api_url = "https://<your-railway-service>.up.railway.app"
   ```

4. Deploy. The frontend never reads the database directly; it only calls the HTTP API. No backend URL or credential is hardcoded in source.
5. If cookies are used instead of `X-Session-Token`, keep `allow_origins` in `main.py` limited to the Streamlit domain. The demo default `*` is for local development only; set `PRACTICE_DESK_CORS_ORIGINS` in production.

## 9. Security and data handling

- Membership table controls firm access; `client_assignments` controls client access. Owners/admins can reach all clients in their firm; accountants and client users must be assigned.
- Every document, page, extracted record, chat thread, file, citation image and export is rechecked against the **document's own** firm/client on the backend; query parameters are never trusted.
- Chat history is keyed by `(firm_id, client_id)`; switching clients cannot reuse context.
- Passwords are SHA-256 pre-hashed then bcrypt-hashed. Sessions are random tokens with expiry.
- `.gitignore` excludes `.env`, `data/`, `*.db`, uploads and Streamlit secrets. Do not commit personal documents.
- SQLite WAL mode and a process write lock allow the background worker and HTTP requests to coexist safely.

## 10. Limitations / next steps

- Handwriting OCR is best-effort; ambiguous words are flagged for review and never guessed. Handwritten line-item tables are not reconstructed as columns.
- TF-IDF is lexical: it retrieves evidence well but does not reason across documents. Answers are extractive; conflicting passages are both shown rather than resolved.
- One in-process worker bounds OCR work; it is intentionally simple. For thousands of accountants, shard by firm into bounded worker pools and move the index/caches to a shared service (see `HLD/`).
- Streamlit Community Cloud sleeps idle apps; the first request after sleep may be slow. Railway free-tier volume limits apply.
- The demo seed is for local/demo use only. Keep credentials private and rotate any temporary demo credentials before sharing access.

See `HLD/` and `LLD/` for design detail and `evaluation/RESULTS.md` for actual test outcomes.

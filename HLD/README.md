# High-Level Design (HLD)

## System diagram

```mermaid
flowchart LR
    U[Accountant / Client user] -->|HTTPS| S[Streamlit Community Cloud]
    S -->|HTTP JSON + X-Session-Token| A[FastAPI on Railway]
    subgraph TENANT["Every request is scoped to authorised (firm, client)"]
        A --> Z{Membership + assignment check}
        Z --> DB[(SQLite on /data volume)]
        Z --> F[(Original files /data/uploads)]
        Z --> E[(Extracted JSON /data/extracted)]
        Z --> W[In-process worker thread + queue]
        W --> DB
        W --> F
        W --> P[PyMuPDF / pdfplumber / Tesseract + Pillow]
        P --> W
        Z --> I[(TF-IDF + structured role evidence per firm+client)]
        Z --> C[(SQLite query cache + chat history per firm+client)]
    end
```

Two separate deployables: the UI is static-ish Streamlit with no database access; the API owns all state and all authorization. GitHub is the source of truth. Railway supplies the persistent `/data` volume required by SQLite and uploaded documents.

## Request boundaries

- **Firm** is the top-level tenant. A membership row `(firm, user, role)` is required for any request.
- **Client workspace** is the second boundary. Owners/admins see all clients in their firm; accountants and client users need an explicit `client_assignments` row.
- The active firm/client shown in the UI is a convenience; the API independently checks membership and assignment on every endpoint.

## Upload and processing flow

See `processing-flow.md`. Summary: validate type/size → SHA-256 dedupe within `(firm, client)` → write bytes to `/data/uploads` → insert `documents` + `jobs` rows → return document id (202) → worker extracts → builds chunks → bumps index version → status becomes Ready. Previously Ready documents remain searchable throughout.

## Background processing design

One daemon thread consumes a `queue.Queue`. Status lives in SQLite (`documents.status`, `extraction_status`, `indexing_status`, `jobs.status`), so interrupted jobs are recovered on restart. Failures are caught per job; automatic retries are bounded by `max_attempts` (default 3). A user-triggered retry resets `attempts` to zero and starts another automatic retry cycle; therefore manual retries can be repeated and are not globally bounded by the application. Partial extraction output is deleted inside the same transaction before re-insertion, so retry cannot duplicate records.

## Production scaling assumptions

See `scaling-and-costs.md`. The current prototype is intentionally small; the concurrent-user, document-volume and upload figures in that file are proposed planning assumptions for a future scaled architecture, not measured deployed capacity.

## Backlog monitoring

- `GET /api/health` reports `queue_depth` and `worker_idle`; log these every minute.
- Alert when queue depth grows for more than 10 minutes or when median time from upload to Ready exceeds an agreed SLO (e.g., 2 minutes for text PDFs, 5 minutes for OCR).
- Track per-document `attempts`, `error` and stage (`extraction:` / `indexing:`) to detect a failing dependency early.
- Track p95 search latency and cache hit rate; a falling hit rate can indicate excessive index churn.

The table in `scaling-and-costs.md` explicitly separates the **current prototype** from a **proposed future architecture**. The current implementation is one Railway process, one in-process worker, SQLite and a local persistent volume; the thousands-of-accountants figures are planning assumptions only, not claimed deployed capacity.

## OCR resource limits

- OCR runs only when a page has fewer than 40 selectable characters, or for image uploads.
- Page render DPI is fixed (`PRACTICE_DESK_OCR_DPI=200`); rotation checks are limited to four right angles and stop early on a confident result.
- One worker thread means one OCR job at a time per process: a busy firm cannot starve other tenants' *already indexed* searches, and every job gets a bounded amount of CPU.
- Files over `PRACTICE_DESK_MAX_FILE_MB` (25 MB) are rejected at upload.

## Cost trade-offs

- SQLite + local files: zero database/document-storage bill on a mounted volume, but a single writer and no cross-instance sharing. Ideal for the prototype.
- In-memory TF-IDF: no vector database bill, rebuilt on restart; indexing cost grows linearly with document count and is scoped per client.
- Tesseract CPU: free but slow; OCR is the first thing to move to a bounded separate pool if volume grows.
- Avoided by design: cloud object storage, managed vector DBs, paid LLM APIs, Redis/Celery.

## What would scale to thousands of accountants

1. Keep firm/client scoping in the data model; each pool and index is keyed by tenant.
2. Partition uploads by firm across several worker processes, with a per-firm fair queue so one tenant cannot monopolise OCR.
3. Move the TF-IDF index and query cache to a shared index service or rebuild per instance from SQLite; searches are read-only and can be replicated.
4. Replace SQLite with a managed SQL database when multiple API instances write concurrently; keep the same tables and access checks.
5. Store original files on object storage, keeping `/data` paths behind a storage interface so application code does not change.
6. Observability: queue depth, job age, OCR duration, p95 search latency and cache hit rate per tenant.

No production infrastructure is provisioned by this repository.

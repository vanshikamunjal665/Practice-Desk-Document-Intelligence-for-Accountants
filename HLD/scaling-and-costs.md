# Scaling Assumptions, Signals and Trade-offs

## Current prototype versus proposed scale architecture

The **current implementation** is a single-process prototype: one Railway service, one in-process worker thread, SQLite on one persistent `/data` volume, local extracted files, and an in-memory per-workspace retrieval index. It is not sized for the planning figures below.

The **planning assumptions and architecture** below are a proposed future design for thousands of accountants. They require separately scaled workers, shared storage, a multi-instance-safe database and a shared or replicated index service; none of those production-scale components is provisioned by this repository.

## Assumptions (prototype → proposed thousands of accountants)

| Dimension | Prototype | Planning assumption for scale |
|---|---|---|
| Active users | Single digits | 2,000–5,000 concurrent across firms |
| Documents | ~15 fixtures | 10^5–10^6, mostly 1–5 page invoices |
| Inflow | Bursts of ≤50 files | 10^4–10^5 uploads/day, peaking around filing weeks |
| Queries | Interactive demo | 10^2–10^3/second across tenants |
| Long documents | One 24-page agreement | A small percentage of very long contracts |
| OCR share | Demo scans | 10–30% of pages |

## What to scale separately

- **API instances**: stateless behind a load balancer. Sessions must move to shared storage (SQLite cannot be shared across instances safely).
- **Workers**: one queue per firm-shard or a shared queue with per-firm fairness. Text extraction and OCR should use separate limits; OCR is CPU-heavy.
- **Index**: build per `(firm, client)`; replicate read-only indexes to search instances. Rebuild from documents when an instance starts.
- **Storage**: originals on object storage; extracted JSON and structured rows in SQL. The storage path abstraction already isolates callers from `/data`.
- **Cache**: short-lived, scoped by tenant and index version. A shared cache makes hit rates meaningful across instances.

## Signals

- Queue depth and oldest job age (backlog).
- Time from upload to Ready by page count and source type.
- OCR failure rate and average OCR seconds/page; alert if the Tesseract dependency is slow or missing.
- p95 search latency, cache hit rate, index build time.
- SQLite write contention (busy timeout / locked errors).

## OCR bound and graceful degradation

- Rendering DPI is fixed and low enough for typical invoices; rotations are limited to four angles with early exit.
- Maximum file size and batch size are enforced at upload.
- One OCR job at a time per process; a slow OCR job delays other *jobs* but never blocks searches of already indexed documents.
- If Tesseract is unavailable, extraction fails with a clear `extraction:` error and retries are still bounded; text PDFs continue normally.

## Cost trade-offs

| Choice | Benefit | Cost / limit |
|---|---|---|
| SQLite + volume | Free, simple, easy to explain | Single writer; one volume; not shareable between instances |
| Local Tesseract | No per-page fee | CPU time; needs a binary in the image |
| TF-IDF in memory | No vector DB bill, transparent retrieval | Lexical only; rebuild on restart; memory grows with corpus |
| SQLite query cache | One extra table, easy invalidation | Limited entries; invalidated by index version |
| No LLM | No API bill and no hallucinated answers | Extractive answers only |

The prototype deliberately stays free-tier friendly. Nothing in the proposed scale architecture is provisioned or deployed automatically.

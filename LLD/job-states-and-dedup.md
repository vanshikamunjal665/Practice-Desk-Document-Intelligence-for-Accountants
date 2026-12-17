# Job States, Retries and Deduplication

## Status fields

| Field | Values | Meaning |
|---|---|---|
| `documents.status` | `queued`, `processing`, `ready`, `failed` | Overall job state shown in the UI |
| `documents.extraction_status` | `queued`, `processing`, `ready`, `failed` | Page text / OCR / tables / invoice fields |
| `documents.indexing_status` | `queued`, `processing`, `ready`, `failed` | Chunks and index version bump |
| `jobs.status` | `queued`, `processing`, `done`, `failed` | Durable queue record |

## Transitions

```mermaid
stateDiagram-v2
    [*] --> queued: upload (unique SHA-256)
    queued --> processing: worker picks up (attempts += 1)
    processing --> ready: extraction + chunks + index version committed
    processing --> queued: transient failure and attempts < max_attempts
    processing --> failed: retry limit reached
    failed --> queued: manual retry (attempts reset to 0; repeatable)
    queued --> failed: recovered after restart with attempts >= max_attempts
```

`max_attempts` defaults to 3 for each automatic processing cycle. Automatic backoff is capped at 1.5 seconds and there is no infinite automatic loop. The manual retry endpoint resets `attempts` to zero, so a caller can start another bounded cycle repeatedly; the application does not impose a global manual-retry limit. Startup recovery resets interrupted `processing`/`queued` rows and enqueues them once.

## Failure isolation

`ProcessingWorker._loop` catches every exception from a job, marks that document failed, and continues with the next queue item. A damaged PDF is a normal `extraction:` failure; other documents continue to Ready. A failure during indexing leaves extraction Ready so the reviewer can still inspect text.

## Deduplication

- Key: SHA-256 of the exact uploaded bytes.
- Scope: `(firm_id, client_id)` via `UNIQUE(firm_id, client_id, sha256)`.
- Same bytes twice in one workspace → returns the existing `document_id`, `duplicate=true`, no new file, no new index entry.
- Same filename, different bytes → different hash → new document.
- Same bytes in different clients or firms → separate documents (independent scopes).
- Retry: `persist_extraction` deletes all prior rows for the document inside one transaction before inserting new rows, so no duplicate pages/tables/items/chunks can appear.

## Index versioning

When a document becomes Ready, `index_versions.version` for its `(firm, client)` is incremented and all `query_cache` rows for that scope are deleted. The in-memory TF-IDF index is discarded and rebuilt lazily from committed Ready chunks. Cache keys include firm, client, normalised query, document filter, `top_k` and index version.

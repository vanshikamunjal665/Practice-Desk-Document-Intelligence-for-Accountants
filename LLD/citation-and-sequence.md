# Citation Mapping and Upload-to-Search Sequence

## Chunk → citation mapping

1. `pages.lines_json` stores each extracted line with a 1-based page number and a bounding box. Selectable PDF text uses PyMuPDF PDF points with origin at the page's top-left. OCR rendered from a PDF is initially measured in image pixels, then scaled to the PDF page rectangle before persistence. Direct PNG/JPEG uploads retain original image-pixel coordinates because the image dimensions define the page.
2. `build_chunks()` groups lines into ~900-character overlapping chunks, tracks the most recent section heading (e.g., `13. Schedule C: temperature-controlled shipments`) and unions line boxes into `chunks.bbox_json`.
3. TF-IDF is fitted on `chunks.text` for Ready documents in one `(firm, client)`. Query cosine similarity ranks chunks, not whole documents. Role questions additionally use explicitly labelled structured invoice fields and GST passages, so repeated line items do not replace a bill-to, seller or manufacturer fact.
4. Each evidence item returns the chunk text (`snippet`), nearby chunks from the same document as `context`, and a `citation` containing document id/name, page, section, bbox, text anchor and a display label. Context never crosses a document boundary.
5. `/api/documents/{id}/page-image?page&bbox=...` re-renders the original file and draws the bbox rectangle. It rechecks access before serving bytes.

## Answer policy

- If no structured role fact is available and the best free-text evidence is below `PRACTICE_DESK_MIN_SCORE` or lacks the required lexical overlap, return exactly `Not found in the indexed documents.`
- Otherwise build an extractive answer from the sentences in the top chunks that overlap the query terms. No facts are invented; conflicting passages are presented as separate evidence items rather than merged.
- Party roles (`bill_to`, `seller`, `manufacturer`, GST registrant) are separate invoice fields/registrant records. A GSTIN is attributed to the block in which it appears; no relationship is inferred between parties.

## Upload-to-search sequence

```mermaid
sequenceDiagram
    participant U as User
    participant S as Streamlit
    participant A as FastAPI
    participant Q as Worker
    participant D as SQLite
    U->>S: select client, choose files
    S->>A: POST /api/documents/upload
    A->>D: access check + dedupe + insert queued doc/job
    A-->>S: document ids (202)
    A->>Q: enqueue ids
    U->>S: ask a question about already Ready docs
    S->>A: POST /api/search
    A->>D: check cache (key includes index version)
    A-->>S: answer + citations (only Ready docs)
    Q->>D: extract pages/tables/fields, insert chunks
    Q->>D: bump index version, status ready
    U->>S: repeat same question
    S->>A: POST /api/search
    A->>D: old cache key was deleted by version bump
    A-->>S: fresh answer that now includes the new document
```

## Cache semantics

- Cache key: SHA-256 of `firm|client|normalized query|index_version|document_filter|top_k`.
- Reuse is shown in the UI as `cached`; a computation is shown as `fresh search`.
- Index bump, document filter change or changed text pipeline invalidates results. A deployment with a different vectorizer should set a manual cache-clear or increment initial versions.
- Cache rows are pruned per scope to `PRACTICE_DESK_CACHE_MAX_ENTRIES`.

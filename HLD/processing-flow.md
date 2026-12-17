# Upload → Extraction → Indexing Flow

```mermaid
sequenceDiagram
    participant UI as Streamlit
    participant API as FastAPI
    participant DB as SQLite
    participant FS as /data/uploads
    participant W as Worker thread
    participant EX as PyMuPDF / OCR / pdfplumber
    participant IX as TF-IDF index

    UI->>API: POST /api/documents/upload (files, firm_id, client_id)
    API->>API: check membership + client assignment
    API->>API: validate extension, size, batch limit
    API->>DB: SELECT by (firm, client, sha256)
    alt exact duplicate bytes
        API-->>UI: existing document_id, duplicate=true
    else new bytes
        API->>FS: write original bytes
        API->>DB: INSERT document(queued) + job(queued)
        API-->>UI: document_id, status=queued (202)
        API->>W: enqueue(document_id)
        W->>DB: status=processing, attempts+=1
        W->>EX: extract pages (text or OCR), tables, invoice fields
        W->>DB: pages/tables/invoice_fields/line_items/warnings/chunks
        W->>IX: bump index version for (firm, client)
        W->>DB: status=ready, extraction=ready, indexing=ready
    end
```

**Important properties**

- The HTTP response does not wait for OCR or indexing.
- A new document is not added to the in-memory index until its rows are committed and its status is Ready. Searches during processing only see previously Ready documents.
- Index version increments on every Ready transition; the query cache key contains that version, so stale evidence cannot be served.
- Failure in extraction leaves indexing at failed/queued and sets `error="extraction: ..."`. Failure in indexing leaves extraction ready and sets `error="indexing: ..."`.
- Automatic retry is bounded per processing cycle. The manual retry endpoint resets `attempts` to zero, so repeated manual retries are possible; the application does not impose a global manual-retry limit.

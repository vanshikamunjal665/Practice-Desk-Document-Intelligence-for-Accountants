# Database Schema (SQLite)

```mermaid
erDiagram
    USERS ||--o{ MEMBERSHIPS : has
    FIRMS ||--o{ MEMBERSHIPS : has
    FIRMS ||--o{ CLIENTS : owns
    CLIENTS ||--o{ CLIENT_ASSIGNMENTS : has
    USERS ||--o{ CLIENT_ASSIGNMENTS : assigned_to
    USERS ||--o{ SESSIONS : logs_in
    CLIENTS ||--o{ DOCUMENTS : contains
    DOCUMENTS ||--|| JOBS : processed_by
    DOCUMENTS ||--o{ PAGES : has
    DOCUMENTS ||--o{ EXTRACTION_TABLES : has
    DOCUMENTS ||--o{ INVOICE_FIELDS : has
    DOCUMENTS ||--o{ LINE_ITEMS : has
    DOCUMENTS ||--o{ WARNINGS : has
    DOCUMENTS ||--o{ CHUNKS : has
    FIRMS ||--o{ INDEX_VERSIONS : versions
    CLIENTS ||--o{ INDEX_VERSIONS : versions
    FIRMS ||--o{ QUERY_CACHE : caches
    CLIENTS ||--o{ QUERY_CACHE : caches
    FIRMS ||--o{ CHAT_MESSAGES : threads
    CLIENTS ||--o{ CHAT_MESSAGES : threads
```

## Tables and important columns

| Table | Key columns | Notes |
|---|---|---|
| `users` | `id`, `email` UNIQUE, `password_hash`, `full_name` | bcrypt of SHA-256 digest |
| `firms` | `id`, `name`, `created_by` | Tenant root |
| `memberships` | `firm_id`, `user_id`, `role` | `owner/admin/accountant/client`; UNIQUE pair |
| `clients` | `id`, `firm_id`, `name`, `description` | UNIQUE `(firm_id, name)` |
| `client_assignments` | `client_id`, `user_id`, `role` | Required for non-admin roles |
| `sessions` | `token` PK, `user_id`, `active_firm_id`, `active_client_id`, `expires_at` | UI convenience only; API rechecks access |
| `documents` | `id`, `firm_id`, `client_id`, `sha256`, `original_name`, `status`, `extraction_status`, `indexing_status`, `attempts`, `max_attempts`, `error`, `index_version`, `storage_path` | UNIQUE `(firm_id, client_id, sha256)` |
| `jobs` | `document_id` UNIQUE, `status`, `attempts`, `started_at`, `finished_at`, `last_error` | Durable queue record |
| `pages` | `document_id`, `page_number`, `text`, `source_type`, `lines_json`, `warnings_json` | 1-based pages; lines carry bboxes |
| `extraction_tables` | `document_id`, `page_number`, `table_index`, `headers_json`, `rows_json`, `source_ref_json` | Preserved column relationships |
| `invoice_fields` | `document_id`, `field_name`, `field_value`, `page_number`, `source_ref_json` | `NULL` value means missing (not zero) |
| `line_items` | `document_id`, `page_number`, `row_index`, `sku`, `description`, `quantity`, `unit_price`, `amount`, `source_ref_json` | Source-backed rows |
| `warnings` | `document_id`, `page_number`, `code`, `message`, `source_ref_json` | Ambiguity, mismatch, failed table, rotation |
| `chunks` | `document_id`, `page_number`, `chunk_index`, `section`, `text`, `bbox_json`, `source_ref_json` | Retrieval units |
| `index_versions` | `firm_id`, `client_id`, `version` | Incremented when a document becomes Ready |
| `query_cache` | `cache_key` PK, `firm_id`, `client_id`, `query`, `index_version`, `result_json`, `hit_count` | Bounded per scope |
| `chat_messages` | `id`, `firm_id`, `client_id`, `user_id`, `question`, `answer_json`, `cache_hit` | Separate thread per workspace |

WAL mode is enabled and writes use a process lock. The full DDL is in `app/backend/db.py`.

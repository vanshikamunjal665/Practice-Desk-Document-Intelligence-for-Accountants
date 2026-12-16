# Low-Level Design (LLD)

| Document | Contents |
|---|---|
| `database-schema.md` | All SQLite tables, keys and relationships |
| `api-endpoints.md` | Exact routes, request bodies and responses |
| `access-control.md` | Checks performed per endpoint and role matrix |
| `job-states-and-dedup.md` | Status transitions, retries and SHA-256 rules |
| `citation-and-sequence.md` | Chunk/citation mapping and upload-to-search sequence |

The implementation lives in `app/backend/` (FastAPI + SQLite + services) and `app/frontend/` (Streamlit). The design is intentionally small enough to explain in an interview.

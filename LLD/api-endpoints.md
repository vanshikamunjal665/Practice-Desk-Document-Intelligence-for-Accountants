# API Contracts

All paths are relative to the configured backend URL. Auth uses `X-Session-Token` (or `Bearer`). Errors are JSON `{"detail": "..."}` with 400/401/403/404 as appropriate.

## Auth

| Route | Request | Response |
|---|---|---|
| `POST /api/auth/register` | `{email,password(≥8),full_name,firm_name}` | `{token,user,firms,clients,active_firm_id,active_client_id,firm_role}` (201) |
| `POST /api/auth/login` | `{email,password}` | same shape |
| `POST /api/auth/logout` | — | `{message}` |
| `GET /api/auth/me` | — | current user, firms, accessible clients, active context |
| `POST /api/auth/active-context` | `{firm_id,client_id?}` | updated `/me` payload |

## Firms and clients

| Route | Request | Response |
|---|---|---|
| `POST /api/firms` | `{name}` | `{id,name,role}` |
| `GET /api/firms` | — | list of `{id,name,role}` |
| `GET /api/firms/{id}/members` | — | list of members |
| `POST /api/firms/{id}/members` | `{email,full_name?,password?,role}` | `{user_id,firm_id,role,email}` |
| `POST /api/clients` | `{firm_id,name,description?}` | `{id,firm_id,name}` |
| `GET /api/clients?firm_id=` | — | accessible clients only |
| `GET /api/clients/{id}?firm_id=` | — | client detail |
| `GET|POST /api/clients/{id}/assignments?firm_id=` | `{email,role,password?,full_name?}` | assignment list / created assignment |

## Documents

| Route | Request | Response |
|---|---|---|
| `POST /api/documents/upload` | multipart `firm_id`, `client_id`, repeated `files` | `202 {documents:[{name,accepted,duplicate,document_id,sha256,status,error}]}` |
| `GET /api/documents?firm_id&client_id` | — | metadata list with `status`, `extraction_status`, `indexing_status` |
| `GET /api/documents/{id}` | — | one metadata record |
| `GET /api/documents/{id}/pages` | — | `[{page_number,text,source_type,warnings}]` |
| `GET /api/documents/{id}/extracted` | — | invoice fields, line items, tables, warnings with `source_ref` |
| `POST /api/documents/{id}/retry` | — | `{message,document_id}` |
| `GET /api/documents/{id}/file` | — | original bytes with download headers |
| `GET /api/documents/{id}/page-image?page&bbox=x0,y0,x1,y1` | — | PNG with optional red highlight |
| `GET /api/exports/documents/{id}` | — | JSON attachment |
| `GET /api/exports/workspace?firm_id&client_id` | — | JSON attachment for all workspace documents |

## Search and chat

| Route | Request | Response |
|---|---|---|
| `POST /api/search` | `{firm_id,client_id,query,document_id?,top_k?}` | `{answer,evidence[],index_version,document_count,cache_hit,firm_id,client_id,query,document_id}` |
| `POST /api/chat` | same as search | same plus persisted message id fields |
| `GET /api/chat/history?firm_id&client_id` | — | newest 200 messages for this workspace only |
| `DELETE /api/chat/history?firm_id&client_id` | — | `{message}` |

`evidence[]` item:

```json
{
  "score": 0.31,
  "snippet": "13.2 Operative requirement ... within 14 calendar days ...",
  "context": "[context] ...\n\n[evidence] ...\n\n[context] ...",
  "citation": {
    "document_id": 7,
    "document_name": "02_vendor_agreement_24_pages.pdf",
    "page": 13,
    "section": "13. Schedule C: temperature-controlled shipments",
    "bbox": [x0, y0, x1, y1],
    "anchor": "13.2 Operative requirement",
    "label": "02_vendor_agreement_24_pages.pdf · p.13"
  }
}
```

If no chunk clears the score threshold, `answer` is exactly `Not found in the indexed documents.` and `evidence` is empty.

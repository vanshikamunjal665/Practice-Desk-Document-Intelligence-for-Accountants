# Access Control Rules

## Role matrix

| Action | Owner | Admin | Accountant | Client user |
|---|---|---|---|---|
| Belongs to firm | yes | yes | yes | yes |
| See clients | all in firm | all in firm | only assigned | only assigned |
| Create client | yes | yes | no | no |
| Add firm member | yes | yes | no | no |
| Assign client user/accountant | yes | yes | no | no |
| Upload/status/extract/search/chat | allowed for accessible clients | allowed | allowed for assigned clients | allowed for own client |
| Export/download/citation image | allowed for accessible clients | allowed | allowed for assigned clients | allowed for own client |

## Enforcement points

`security.py` provides:

- `assert_firm_access(conn, user_id, firm_id)` — membership required.
- `assert_admin(...)` — owner/admin only.
- `assert_client_access(conn, user_id, firm_id, client_id)` — membership plus assignment unless owner/admin.
- `assert_document_access(conn, user_id, document_id)` — **loads the document first**, then checks the document's own firm and client.

Every router calls one of these before doing work. The frontend's active firm/client selector is only a UX convenience: an attacker sending arbitrary `firm_id`/`client_id` in JSON or query parameters still gets 403/404. Search, chat history, exports, original files, page images with bounding boxes and retry endpoints are all covered.

## Session handling

- `sessions.token` is a 32-byte URL-safe random value stored server-side; 24-hour expiry.
- Password check uses bcrypt over a SHA-256 digest on the server; no password is stored or returned.
- Logging out deletes the session row. Switching client updates `active_client_id` only after `assert_client_access` succeeds.

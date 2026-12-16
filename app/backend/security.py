"""Server-side multi-tenant access control.

Every endpoint that touches a firm, client, document, chat thread or export
calls these helpers. Values supplied by the browser are never trusted on their
own: they are checked against the user's memberships and assignments.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import HTTPException, status


def membership_role(
    conn: sqlite3.Connection, user_id: int, firm_id: int
) -> str | None:
    row = conn.execute(
        "SELECT role FROM memberships WHERE user_id = ? AND firm_id = ?",
        (user_id, firm_id),
    ).fetchone()
    return row["role"] if row else None


def accessible_client_ids(
    conn: sqlite3.Connection, user_id: int, firm_id: int
) -> list[int]:
    """Client IDs this user may access inside a firm they belong to."""
    role = membership_role(conn, user_id, firm_id)
    if role is None:
        return []
    if role in ("owner", "admin"):
        rows = conn.execute(
            "SELECT id FROM clients WHERE firm_id = ?", (firm_id,)
        ).fetchall()
    else:
        # Accountants and client users must be explicitly assigned.
        rows = conn.execute(
            """SELECT c.id FROM clients c
               JOIN client_assignments a ON a.client_id = c.id
               WHERE c.firm_id = ? AND a.user_id = ?""",
            (firm_id, user_id),
        ).fetchall()
    return [int(r["id"]) for r in rows]


def assert_firm_access(
    conn: sqlite3.Connection, user_id: int, firm_id: int
) -> str:
    role = membership_role(conn, user_id, firm_id)
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="No access to this firm"
        )
    return role


def assert_client_access(
    conn: sqlite3.Connection, user_id: int, firm_id: int, client_id: int
) -> str:
    role = assert_firm_access(conn, user_id, firm_id)
    allowed = accessible_client_ids(conn, user_id, firm_id)
    if client_id not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No access to this client workspace",
        )
    return role


def assert_document_access(
    conn: sqlite3.Connection, user_id: int, document_id: int
) -> tuple[dict[str, Any], str]:
    """Look up a document first, then check its own firm/client rather than
    trusting ids from the request."""
    row = conn.execute(
        "SELECT * FROM documents WHERE id = ?", (document_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    doc = dict(row)
    role = assert_client_access(conn, user_id, doc["firm_id"], doc["client_id"])
    return doc, role


def assert_admin(conn: sqlite3.Connection, user_id: int, firm_id: int) -> str:
    role = assert_firm_access(conn, user_id, firm_id)
    if role not in ("owner", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner or admin role required",
        )
    return role

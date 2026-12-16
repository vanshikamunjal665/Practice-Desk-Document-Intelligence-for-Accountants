"""Chat history stored separately for each firm and client workspace."""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends

from .. import auth, db, security
from ..schemas import ChatRequest
from ..services import indexing

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("")
def ask(
    payload: ChatRequest,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_client_access(conn, int(user["id"]), payload.firm_id, payload.client_id)
    if payload.document_id is not None:
        doc, _ = security.assert_document_access(conn, int(user["id"]), payload.document_id)
        if int(doc["firm_id"]) != payload.firm_id or int(doc["client_id"]) != payload.client_id:
            from fastapi import HTTPException

            raise HTTPException(status_code=403, detail="Document is outside this workspace")
    result = indexing.search(
        conn, payload.firm_id, payload.client_id, payload.query,
        payload.document_id, payload.top_k,
    )
    with db.write_lock:
        conn.execute(
            """INSERT INTO chat_messages(firm_id,client_id,user_id,question,answer_json,cache_hit)
               VALUES (?,?,?,?,?,?)""",
            (
                payload.firm_id,
                payload.client_id,
                user["id"],
                payload.query,
                db.dumps(result),
                int(result.get("cache_hit", False)),
            ),
        )
        conn.commit()
    return {
        **result,
        "firm_id": payload.firm_id,
        "client_id": payload.client_id,
        "query": payload.query,
        "document_id": payload.document_id,
    }


@router.get("/history")
def history(
    firm_id: int,
    client_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_client_access(conn, int(user["id"]), firm_id, client_id)
    rows = conn.execute(
        """SELECT id,question,answer_json,cache_hit,created_at FROM chat_messages
           WHERE firm_id=? AND client_id=? ORDER BY id DESC LIMIT 200""",
        (firm_id, client_id),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "question": row["question"],
            "answer": db.loads(row["answer_json"], {}),
            "cache_hit": bool(row["cache_hit"]),
            "created_at": row["created_at"],
        }
        for row in rows
    ]


@router.delete("/history")
def clear_history(
    firm_id: int,
    client_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_client_access(conn, int(user["id"]), firm_id, client_id)
    with db.write_lock:
        conn.execute(
            "DELETE FROM chat_messages WHERE firm_id=? AND client_id=?", (firm_id, client_id)
        )
        conn.commit()
    return {"message": "Chat history cleared for this workspace"}

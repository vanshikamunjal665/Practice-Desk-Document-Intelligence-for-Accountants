"""Evidence-backed retrieval endpoints."""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends

from .. import auth, db, security
from ..schemas import SearchRequest
from ..services import indexing

router = APIRouter(prefix="/api/search", tags=["search"])


@router.post("")
def search_documents(
    payload: SearchRequest,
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
        conn,
        payload.firm_id,
        payload.client_id,
        payload.query,
        payload.document_id,
        payload.top_k,
    )
    return {
        **result,
        "firm_id": payload.firm_id,
        "client_id": payload.client_id,
        "document_id": payload.document_id,
        "query": payload.query,
    }

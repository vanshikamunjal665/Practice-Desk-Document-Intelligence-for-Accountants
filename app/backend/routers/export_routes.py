"""Downloadable JSON exports (always access-checked)."""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from .. import auth, db, security

router = APIRouter(prefix="/api/exports", tags=["exports"])


def _json_response(payload: dict[str, Any], filename: str) -> Response:
    content = db.dumps(payload)
    return Response(
        content=content,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _document_bundle(conn: sqlite3.Connection, doc: dict[str, Any]) -> dict[str, Any]:
    doc_id = int(doc["id"])
    pages = conn.execute(
        "SELECT page_number,text,source_type,warnings_json FROM pages WHERE document_id=? ORDER BY page_number",
        (doc_id,),
    ).fetchall()
    fields = conn.execute(
        "SELECT field_name,field_value,page_number,source_ref_json FROM invoice_fields WHERE document_id=?",
        (doc_id,),
    ).fetchall()
    items = conn.execute(
        """SELECT page_number,row_index,sku,description,quantity,unit_price,amount,source_ref_json
           FROM line_items WHERE document_id=? ORDER BY page_number,row_index""",
        (doc_id,),
    ).fetchall()
    tables = conn.execute(
        """SELECT page_number,table_index,headers_json,rows_json,source_ref_json
           FROM extraction_tables WHERE document_id=? ORDER BY page_number,table_index""",
        (doc_id,),
    ).fetchall()
    warnings = conn.execute(
        "SELECT page_number,code,message,source_ref_json FROM warnings WHERE document_id=?",
        (doc_id,),
    ).fetchall()
    return {
        "document": {k: v for k, v in doc.items() if k != "storage_path"},
        "pages": [
            {
                "page_number": row["page_number"],
                "text": row["text"],
                "source_type": row["source_type"],
                "warnings": db.loads(row["warnings_json"], []),
            }
            for row in pages
        ],
        "invoice_fields": [
            {
                "name": row["field_name"],
                "value": row["field_value"],
                "page": row["page_number"],
                "source_ref": db.loads(row["source_ref_json"], {}),
            }
            for row in fields
        ],
        "line_items": [
            {
                **{k: row[k] for k in ("page_number", "row_index", "sku", "description", "quantity", "unit_price", "amount")},
                "source_ref": db.loads(row["source_ref_json"], {}),
            }
            for row in items
        ],
        "tables": [
            {
                "page_number": row["page_number"],
                "table_index": row["table_index"],
                "headers": db.loads(row["headers_json"], []),
                "rows": db.loads(row["rows_json"], []),
                "source_ref": db.loads(row["source_ref_json"], {}),
            }
            for row in tables
        ],
        "warnings": [
            {
                "page": row["page_number"],
                "code": row["code"],
                "message": row["message"],
                "source_ref": db.loads(row["source_ref_json"], {}),
            }
            for row in warnings
        ],
    }


@router.get("/documents/{document_id}")
def export_document(
    document_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    doc, _ = security.assert_document_access(conn, int(user["id"]), document_id)
    bundle = _document_bundle(conn, doc)
    return _json_response(bundle, f"document_{document_id}.json")


@router.get("/workspace")
def export_workspace(
    firm_id: int,
    client_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_client_access(conn, int(user["id"]), firm_id, client_id)
    rows = conn.execute(
        "SELECT * FROM documents WHERE firm_id=? AND client_id=? ORDER BY id",
        (firm_id, client_id),
    ).fetchall()
    bundle = {
        "firm_id": firm_id,
        "client_id": client_id,
        "documents": [_document_bundle(conn, dict(row)) for row in rows],
    }
    return _json_response(bundle, f"workspace_{client_id}_export.json")

"""Upload, status, retry and inspection endpoints for client documents."""
from __future__ import annotations

import io
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from PIL import Image

from .. import auth, config, db, security
from ..schemas import MessageResponse
from ..services import storage
from ..services.worker import worker

router = APIRouter(prefix="/api/documents", tags=["documents"])


def _validate_signature(data: bytes, extension: str) -> str | None:
    """Validate content signatures while preserving async corrupt-PDF testing."""
    if extension == ".pdf":
        return None if data.startswith(b"%PDF-") else "Invalid PDF signature"
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
            actual = (image.format or "").upper()
        expected = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}[extension]
        if actual != expected:
            return f"File signature is {actual or 'unknown'}, expected {expected}"
    except (OSError, ValueError):
        return "Unreadable image file"
    return None


def _doc_view(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data.pop("storage_path", None)
    return data


@router.post("/upload", status_code=status.HTTP_202_ACCEPTED)
async def upload_documents(
    files: list[UploadFile] = File(...),
    firm_id: int = Form(...),
    client_id: int = Form(...),
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    """Store bytes, return document ids immediately, and queue processing."""
    security.assert_client_access(conn, int(user["id"]), firm_id, client_id)
    if not files:
        raise HTTPException(status_code=400, detail="No files were provided")
    if len(files) > config.MAX_FILES_PER_UPLOAD:
        raise HTTPException(status_code=400, detail=f"At most {config.MAX_FILES_PER_UPLOAD} files per upload")

    existing_pdfs = int(
        conn.execute(
            """SELECT COUNT(*) AS n FROM documents
               WHERE firm_id=? AND client_id=? AND original_name LIKE '%.pdf'""",
            (firm_id, client_id),
        ).fetchone()["n"]
    )
    incoming_pdfs = sum(1 for f in files if Path(f.filename or "").suffix.lower() == ".pdf")
    if existing_pdfs + incoming_pdfs > 50:
        raise HTTPException(status_code=400, detail="A client workspace accepts at most 50 PDFs")

    results: list[dict[str, Any]] = []
    for uploaded in files:
        name = Path(uploaded.filename or "unnamed").name
        ext = Path(name).suffix.lower()
        if ext not in config.ALLOWED_EXTENSIONS:
            results.append({"name": name, "accepted": False, "error": "Unsupported file type"})
            continue
        data = await uploaded.read()
        if not data:
            results.append({"name": name, "accepted": False, "error": "Empty file"})
            continue
        if len(data) > config.MAX_FILE_BYTES:
            results.append({"name": name, "accepted": False, "error": "File too large"})
            continue
        signature_error = _validate_signature(data, ext)
        if signature_error:
            results.append({"name": name, "accepted": False, "error": signature_error})
            continue
        digest = storage.sha256_bytes(data)
        with db.write_lock:
            duplicate = conn.execute(
                "SELECT * FROM documents WHERE firm_id=? AND client_id=? AND sha256=?",
                (firm_id, client_id, digest),
            ).fetchone()
            if duplicate:
                results.append(
                    {
                        "name": name,
                        "accepted": True,
                        "duplicate": True,
                        "document_id": int(duplicate["id"]),
                        "status": duplicate["status"],
                        "error": None,
                    }
                )
                continue
            cursor = conn.execute(
                """INSERT INTO documents(firm_id,client_id,uploader_id,original_name,sha256,file_size,
                   content_type,storage_path,status,extraction_status,indexing_status,max_attempts)
                   VALUES (?,?,?,?,?,?,?,?,'queued','queued','queued',?)""",
                (
                    firm_id,
                    client_id,
                    user["id"],
                    name,
                    digest,
                    len(data),
                    uploaded.content_type or "application/octet-stream",
                    "pending",
                    config.MAX_ATTEMPTS,
                ),
            )
            document_id = int(cursor.lastrowid)
            path = storage.upload_path(firm_id, client_id, document_id, ext)
            path.write_bytes(data)
            conn.execute("UPDATE documents SET storage_path=? WHERE id=?", (str(path), document_id))
            conn.execute(
                "INSERT INTO jobs(document_id,status) VALUES (?,'queued')", (document_id,)
            )
            conn.commit()
        worker.enqueue(document_id)
        results.append(
            {
                "name": name,
                "accepted": True,
                "duplicate": False,
                "document_id": document_id,
                "sha256": digest,
                "status": "queued",
                "error": None,
            }
        )
    return {"documents": results}


@router.get("")
def list_documents(
    firm_id: int,
    client_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_client_access(conn, int(user["id"]), firm_id, client_id)
    rows = conn.execute(
        """SELECT * FROM documents WHERE firm_id=? AND client_id=? ORDER BY uploaded_at DESC, id DESC""",
        (firm_id, client_id),
    ).fetchall()
    return [_doc_view(row) for row in rows]


@router.get("/{document_id}")
def get_document(
    document_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    doc, _ = security.assert_document_access(conn, int(user["id"]), document_id)
    return _doc_view(doc)


@router.post("/{document_id}/retry")
def retry_document(
    document_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    doc, _ = security.assert_document_access(conn, int(user["id"]), document_id)
    if doc["status"] != "failed":
        raise HTTPException(status_code=400, detail="Only failed documents can be retried")
    with db.write_lock:
        conn.execute(
            """UPDATE documents SET status='queued', extraction_status='queued',
               indexing_status='queued', attempts=0, error=NULL WHERE id=?""",
            (document_id,),
        )
        conn.execute("UPDATE jobs SET status='queued', last_error=NULL WHERE document_id=?", (document_id,))
        conn.commit()
    worker.enqueue(document_id)
    return {"message": "Retry queued", "document_id": document_id}


@router.get("/{document_id}/pages")
def document_pages(
    document_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_document_access(conn, int(user["id"]), document_id)
    rows = conn.execute(
        "SELECT page_number, text, source_type, warnings_json FROM pages WHERE document_id=? ORDER BY page_number",
        (document_id,),
    ).fetchall()
    return [
        {
            "page_number": row["page_number"],
            "text": row["text"],
            "source_type": row["source_type"],
            "warnings": db.loads(row["warnings_json"], []),
        }
        for row in rows
    ]


@router.get("/{document_id}/extracted")
def document_extracted(
    document_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_document_access(conn, int(user["id"]), document_id)
    fields = conn.execute(
        "SELECT field_name, field_value, page_number, source_ref_json FROM invoice_fields WHERE document_id=?",
        (document_id,),
    ).fetchall()
    items = conn.execute(
        """SELECT page_number,row_index,sku,description,quantity,unit_price,amount,source_ref_json
           FROM line_items WHERE document_id=? ORDER BY page_number,row_index""",
        (document_id,),
    ).fetchall()
    tables = conn.execute(
        """SELECT page_number,table_index,headers_json,rows_json,source_ref_json
           FROM extraction_tables WHERE document_id=? ORDER BY page_number,table_index""",
        (document_id,),
    ).fetchall()
    warnings = conn.execute(
        "SELECT page_number,code,message,source_ref_json FROM warnings WHERE document_id=?",
        (document_id,),
    ).fetchall()
    return {
        "document_id": document_id,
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
            {**{k: row[k] for k in ("page_number", "row_index", "sku", "description", "quantity", "unit_price", "amount")}, "source_ref": db.loads(row["source_ref_json"], {})}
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
            {"page": row["page_number"], "code": row["code"], "message": row["message"], "source_ref": db.loads(row["source_ref_json"], {})}
            for row in warnings
        ],
    }


@router.get("/{document_id}/file")
def document_file(
    document_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    doc, _ = security.assert_document_access(conn, int(user["id"]), document_id)
    path = Path(doc["storage_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Original file is missing")
    return FileResponse(str(path), filename=doc["original_name"], media_type=doc["content_type"])


@router.get("/{document_id}/page-image")
def document_page_image(
    document_id: int,
    page: int = Query(default=1, ge=1),
    bbox: str | None = Query(default=None, description="x0,y0,x1,y1"),
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    """Render a cited page and optionally highlight its evidence bounding box."""
    import pymupdf
    from PIL import Image, ImageDraw

    doc, _ = security.assert_document_access(conn, int(user["id"]), document_id)
    path = Path(doc["storage_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Original file is missing")
    if path.suffix.lower() == ".pdf":
        with pymupdf.open(str(path)) as pdf:
            if page > pdf.page_count:
                raise HTTPException(status_code=404, detail="Page not found")
            render_dpi = 110
            pixmap = pdf[page - 1].get_pixmap(dpi=render_dpi, alpha=False)
            image = Image.frombytes("RGB", [pixmap.width, pixmap.height], pixmap.samples)
            # Extraction bboxes are stored in PDF points. The rendered image
            # is in pixels, so convert before drawing the citation rectangle.
            bbox_scale = render_dpi / 72.0
    else:
        if page != 1:
            raise HTTPException(status_code=404, detail="Page not found")
        image = Image.open(path).convert("RGB")
        bbox_scale = 1.0
    if bbox:
        try:
            coords = [float(value) for value in bbox.split(",")]
            if len(coords) == 4:
                coords = [value * bbox_scale for value in coords]
                draw = ImageDraw.Draw(image)
                draw.rectangle(coords, outline="red", width=3)
        except ValueError:
            pass
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return Response(content=stream.getvalue(), media_type="image/png")

"""Document extraction pipeline.

Clean text pages use PyMuPDF in reading order with line bounding boxes.
Pages with little/no selectable text and image uploads use Tesseract OCR with
Pillow preprocessing. Tables use pdfplumber. Results are persisted to SQLite
and mirrored as JSON under DATA_DIR/extracted.
"""
from __future__ import annotations

import io
import re
import sqlite3
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image, ImageOps

from .. import config, db
from . import invoice as invoice_service
from . import ocr as ocr_service
from . import storage, tables as table_service

MIN_SELECTABLE_TEXT = 40
LOW_TEXT_WARNING = 150
SECTION_RE = re.compile(r"^\d{1,2}(\.\d+)?\.?\s+\S")


def _text_lines(pdf_page: Any) -> list[dict[str, Any]]:
    data = pdf_page.get_text("dict")
    lines: list[dict[str, Any]] = []
    for block in data.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = "".join(str(span.get("text", "")) for span in line.get("spans", []))
            text = "".join(text.splitlines()).strip()
            if text:
                lines.append({"text": text, "bbox": list(line.get("bbox", [])), "source": "text"})
    lines.sort(key=lambda line: (round(line["bbox"][1] / 3) if line["bbox"] else 0, line["bbox"][0] if line["bbox"] else 0))
    return lines


def _render_image(pdf_page: Any) -> Image.Image:
    pixmap = pdf_page.get_pixmap(dpi=config.OCR_DPI, alpha=False)
    return Image.frombytes("RGB", [pixmap.width, pixmap.height], pixmap.samples)


def extract_pdf(path: str | Path, document_id: int) -> dict[str, Any]:
    pages: list[dict[str, Any]] = []
    with pymupdf.open(str(path)) as pdf:
        for index in range(pdf.page_count):
            page = pdf[index]
            lines = _text_lines(page)
            text = "\n".join(line["text"] for line in lines)
            warnings: list[dict[str, Any]] = []
            if len(text.strip()) < MIN_SELECTABLE_TEXT:
                image = _render_image(page)
                rect = page.rect
                result = ocr_service.ocr_image(
                    image,
                    index + 1,
                    document_id,
                    page_width=rect.width,
                    page_height=rect.height,
                )
                pages.append(
                    {
                        "page_number": index + 1,
                        "text": result["text"],
                        "lines": result["lines"],
                        "source_type": "ocr",
                        "warnings": result["warnings"],
                    }
                )
            else:
                if len(text.strip()) < LOW_TEXT_WARNING:
                    warnings.append(
                        {
                            "code": "LOW_SELECTABLE_TEXT",
                            "message": "Few selectable characters; inspect the page for images.",
                            "page": index + 1,
                            "bbox": [],
                        }
                    )
                pages.append(
                    {
                        "page_number": index + 1,
                        "text": text,
                        "lines": lines,
                        "source_type": "text",
                        "warnings": warnings,
                    }
                )
    found_tables = table_service.extract_tables(str(path), document_id)
    return {"pages": pages, "tables": found_tables}


def extract_image(path: str | Path, document_id: int) -> dict[str, Any]:
    with Image.open(path) as image:
        oriented = ImageOps.exif_transpose(image).convert("RGB")
        width, height = oriented.size
    result = ocr_service.ocr_image(oriented, 1, document_id, page_width=width, page_height=height)
    return {
        "pages": [
            {
                "page_number": 1,
                "text": result["text"],
                "lines": result["lines"],
                "source_type": "ocr",
                "warnings": result["warnings"],
            }
        ],
        "tables": [],
    }


def extract_document(path: str | Path, extension: str, document_id: int) -> dict[str, Any]:
    extension = extension.lower()
    if extension == ".pdf":
        raw = extract_pdf(path, document_id)
    elif extension in (".png", ".jpg", ".jpeg"):
        raw = extract_image(path, document_id)
    else:
        raise ValueError(f"Unsupported file type: {extension}")
    parsed = invoice_service.parse_invoice(document_id, raw["pages"], raw["tables"])
    raw["invoice"] = parsed
    storage.write_extracted_bundle(
        document_id,
        {
            "document_id": document_id,
            "pages": raw["pages"],
            "tables": raw["tables"],
            "invoice": parsed,
        },
    )
    return raw


def build_chunks(pages: list[dict[str, Any]], document_id: int) -> list[dict[str, Any]]:
    """Split page text into overlapping, line-aligned chunks with source refs."""
    chunks: list[dict[str, Any]] = []
    for page in pages:
        lines = page.get("lines", [])
        if not lines:
            continue
        section = ""
        current: list[dict[str, Any]] = []
        size = 0
        chunk_index = 0
        overlap_lines: list[dict[str, Any]] = []

        def flush() -> None:
            nonlocal current, size, chunk_index, overlap_lines
            if not current:
                return
            text = "\n".join(line["text"] for line in current).strip()
            if not text:
                current, size = [], 0
                return
            boxes = [line["bbox"] for line in current if len(line["bbox"]) == 4]
            bbox = [
                min(b[0] for b in boxes),
                min(b[1] for b in boxes),
                max(b[2] for b in boxes),
                max(b[3] for b in boxes),
            ] if boxes else []
            chunks.append(
                {
                    "document_id": document_id,
                    "page_number": int(page["page_number"]),
                    "chunk_index": chunk_index,
                    "section": section,
                    "text": text,
                    "bbox": bbox,
                    "source_ref": {
                        "document_id": document_id,
                        "page": int(page["page_number"]),
                        "kind": "chunk",
                        "bbox": bbox,
                        "anchor": current[0]["text"][:120],
                    },
                }
            )
            chunk_index += 1
            # Retain a few trailing lines so a clause split across the boundary
            # is still retrievable with its context.
            overlap_lines = current[-2:]
            size = sum(len(line["text"]) + 1 for line in overlap_lines)
            current = list(overlap_lines)

        for line in lines:
            text = str(line["text"]).strip()
            if SECTION_RE.match(text):
                section = text[:140]
            current.append(line)
            size += len(text) + 1
            if size >= config.CHUNK_CHARS:
                flush()
        flush()
    return chunks


def persist_extraction(
    conn: sqlite3.Connection, document_id: int, raw: dict[str, Any], chunks: list[dict[str, Any]]
) -> None:
    """Insert extraction results idempotently (safe after a retry)."""
    with db.write_lock:
        for table in ("pages", "extraction_tables", "invoice_fields", "line_items", "warnings", "chunks"):
            conn.execute(f"DELETE FROM {table} WHERE document_id = ?", (document_id,))

        for page in raw["pages"]:
            conn.execute(
                """INSERT INTO pages(document_id,page_number,text,source_type,lines_json,warnings_json)
                   VALUES (?,?,?,?,?,?)""",
                (
                    document_id,
                    page["page_number"],
                    page["text"],
                    page.get("source_type", "text"),
                    db.dumps(page.get("lines", [])),
                    db.dumps(page.get("warnings", [])),
                ),
            )
            for warning in page.get("warnings", []):
                conn.execute(
                    """INSERT INTO warnings(document_id,page_number,code,message,source_ref_json)
                       VALUES (?,?,?,?,?)""",
                    (
                        document_id,
                        page["page_number"],
                        warning["code"],
                        warning["message"],
                        db.dumps(warning.get("source_ref", {"document_id": document_id, "page": page["page_number"], "bbox": warning.get("bbox", [])})),
                    ),
                )

        for table in raw["tables"]:
            conn.execute(
                """INSERT INTO extraction_tables(document_id,page_number,table_index,headers_json,rows_json,source_ref_json)
                   VALUES (?,?,?,?,?,?)""",
                (
                    document_id,
                    table["page_number"],
                    table["table_index"],
                    db.dumps(table.get("headers", [])),
                    db.dumps(table.get("rows", [])),
                    db.dumps(table.get("source_ref", {})),
                ),
            )
            if table.get("error"):
                conn.execute(
                    """INSERT INTO warnings(document_id,page_number,code,message,source_ref_json)
                       VALUES (?,?,?,?,?)""",
                    (document_id, table["page_number"], "TABLE_EXTRACTION_FAILED", table["error"], db.dumps(table.get("source_ref", {}))),
                )

        invoice = raw["invoice"]
        for name, value in invoice["fields"].items():
            conn.execute(
                """INSERT INTO invoice_fields(document_id,field_name,field_value,page_number,source_ref_json)
                   VALUES (?,?,?,?,?)""",
                (
                    document_id,
                    name,
                    value.get("value"),
                    value.get("page"),
                    db.dumps(value.get("source_ref", {})),
                ),
            )
        for item in invoice["line_items"]:
            conn.execute(
                """INSERT INTO line_items(document_id,page_number,row_index,sku,description,quantity,unit_price,amount,source_ref_json)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    document_id,
                    item["page_number"],
                    item["row_index"],
                    item["sku"],
                    item["description"],
                    item["quantity"],
                    item["unit_price"],
                    item["amount"],
                    db.dumps(item["source_ref"]),
                ),
            )
        for warning in invoice["warnings"]:
            conn.execute(
                """INSERT INTO warnings(document_id,page_number,code,message,source_ref_json)
                   VALUES (?,?,?,?,?)""",
                (
                    document_id,
                    warning.get("page"),
                    warning["code"],
                    warning["message"],
                    db.dumps(warning.get("source_ref", {})),
                ),
            )
        for chunk in chunks:
            conn.execute(
                """INSERT INTO chunks(document_id,page_number,chunk_index,section,text,bbox_json,source_ref_json)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    document_id,
                    chunk["page_number"],
                    chunk["chunk_index"],
                    chunk["section"],
                    chunk["text"],
                    db.dumps(chunk["bbox"]),
                    db.dumps(chunk["source_ref"]),
                ),
            )
        conn.commit()

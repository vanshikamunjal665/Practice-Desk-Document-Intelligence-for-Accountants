"""Table extraction with pdfplumber.

pdfplumber keeps cell boundaries, so header/row/column relationships survive.
Tables found on OCR-only pages are reported as a warning by the extraction
pipeline because pixel tables cannot be reconstructed reliably from plain OCR.
"""
from __future__ import annotations

from typing import Any

import pdfplumber

# Common multi-word column labels are kept together when a ruling line stores
# the whole header in a single cell (common in generated registers).
HEADER_PHRASES = (
    "document no.", "invoice number", "invoice date", "place of supply",
    "gstin sample", "doc date", "unit price", "line total",
    "taxable inr", "gross inr", "tax inr", "taxable value",
    "supplier name", "counterparty", "description", "quantity",
)
HEADER_WORDS = (
    "no", "date", "description", "amount", "name", "section", "gstin",
    "rate", "taxable", "gross", "sku", "price", "qty", "period",
)


def _header_tokens(text: str) -> list[str]:
    """Split a single-cell header line into readable column labels."""
    lowered = text.lower()
    tokens: list[str] = []
    i = 0
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            break
        matches = [phrase for phrase in HEADER_PHRASES if lowered.startswith(phrase, i)]
        if matches:
            phrase = max(matches, key=len)
            tokens.append(text[i : i + len(phrase)].strip())
            i += len(phrase)
            continue
        end = i
        while end < len(text) and not text[end].isspace():
            end += 1
        tokens.append(text[i:end].strip())
        i = end
    return tokens


def _looks_like_header_text(text: str) -> bool:
    lowered = text.lower()
    return len(text.split()) >= 4 and any(word in lowered for word in HEADER_WORDS)


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _bbox(table: Any) -> list[float]:
    box = getattr(table, "bbox", None)
    if box and len(box) == 4:
        return [round(float(v), 2) for v in box]
    return []


def extract_tables(pdf_path: str, document_id: int) -> list[dict[str, Any]]:
    """Return tables as {headers, rows, source_ref} records."""
    results: list[dict[str, Any]] = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page_index, page in enumerate(pdf.pages):
                page_number = page_index + 1
                try:
                    found = page.extract_tables(
                        table_settings={
                            "vertical_strategy": "lines",
                            "horizontal_strategy": "lines",
                            "snap_tolerance": 3,
                        }
                    )
                except Exception:
                    found = []
                if not found:
                    # Text tables without ruling lines are common; try text strategy.
                    try:
                        found = page.extract_tables(
                            table_settings={
                                "vertical_strategy": "text",
                                "horizontal_strategy": "text",
                            }
                        )
                    except Exception:
                        found = []
                for table_index, table in enumerate(found):
                    rows = [[_clean(cell) for cell in row] for row in table if row]
                    rows = [row for row in rows if any(row)]
                    if not rows:
                        continue
                    first = rows[0]
                    non_empty = sum(1 for cell in first if cell)
                    looks_like_header = non_empty >= max(2, len(first) // 2) and any(
                        any(word in cell.lower() for word in HEADER_WORDS)
                        for cell in first
                    )
                    if len(first) == 1 and _looks_like_header_text(first[0]):
                        # Whole-line header in a one-column ruling: keep the
                        # header names only when the data rows really have
                        # that many columns. Otherwise a single heading label
                        # is the honest header for a one-cell-per-line table.
                        body_rows = rows[1:]
                        tokens = _header_tokens(first[0])
                        width = max((len(row) for row in body_rows), default=1)
                        if width <= 1:
                            headers = [first[0]]
                        else:
                            padded = tokens + [f"column_{i + 1}" for i in range(len(tokens), width)]
                            headers = padded[:width]
                        body = body_rows
                    elif looks_like_header:
                        headers = first
                        body = rows[1:]
                    else:
                        width = max(len(row) for row in rows)
                        headers = [f"column_{i + 1}" for i in range(width)]
                        body = rows

                    # Keep headers and rows the same width so exports and
                    # DataFrame-based viewers never fail on ragged tables.
                    width = max(len(headers), 1)
                    body = [(list(row) + [""] * width)[:width] for row in body]
                    source_ref = {
                        "document_id": document_id,
                        "page": page_number,
                        "kind": "table",
                        "bbox": _bbox(table),
                        "anchor": " | ".join(headers[:4]),
                    }
                    results.append(
                        {
                            "page_number": page_number,
                            "table_index": table_index,
                            "headers": headers,
                            "rows": body,
                            "source_ref": source_ref,
                        }
                    )
    except Exception as exc:  # damaged PDF: surface a clear warning, do not crash
        results.append(
            {
                "page_number": 1,
                "table_index": 0,
                "headers": [],
                "rows": [],
                "error": f"Table extraction failed: {exc}",
                "source_ref": {"document_id": document_id, "page": 1, "kind": "table", "bbox": []},
            }
        )
    return results

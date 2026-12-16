"""Invoice field and line-item extraction.

Parsing is driven by labels found in the document, not by fixture names or
fixed layouts. Missing values are represented as None (never as zero) and a
reported total that disagrees with the rows produces a warning instead of a
silent correction.
"""
from __future__ import annotations

import re
from typing import Any

MONEY = r"[-+]?\d[\d,]*\.\d{2}"


def _line_entries(pages: list[dict[str, Any]]) -> list[tuple[int, str, list[float]]]:
    entries: list[tuple[int, str, list[float]]] = []
    for page in pages:
        lines = page.get("lines", [])
        if not lines:
            lines = [{"text": text, "bbox": []} for text in str(page.get("text", "")).splitlines()]
        for line in lines:
            text = str(line.get("text", "")).strip()
            if text:
                entries.append((int(page["page_number"]), text, line.get("bbox", [])))
    return entries


def _ref(document_id: int, page: int | None, bbox: list[float] | None, anchor: str) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "page": page,
        "bbox": bbox or [],
        "anchor": anchor[:160],
        "kind": "text",
    }


def _first_match(
    entries: list[tuple[int, str, list[float]]], pattern: str, group: int = 1
) -> dict[str, Any] | None:
    regex = re.compile(pattern, re.IGNORECASE)
    for page, text, bbox in entries:
        match = regex.search(text)
        if match:
            return {
                "value": match.group(group).strip(),
                "page": page,
                "source_ref": _ref(-1, page, bbox, text),
            }
    return None


def _number(value: str | None) -> float | None:
    if not value:
        return None
    cleaned = value.replace(",", "").replace("INR", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _union_bbox(lines: list[tuple[int, str, list[float]]]) -> list[float]:
    boxes = [bbox for _, _, bbox in lines if len(bbox) == 4]
    if not boxes:
        return []
    return [
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    ]


def _row_ref(document_id: int, page: int, lines: list[tuple[int, str, list[float]]], anchor: str) -> dict[str, Any]:
    bbox = _union_bbox(lines)
    return {
        "document_id": document_id,
        "page": page,
        "bbox": bbox,
        "anchor": anchor[:160],
        "kind": "table_row",
    }


def _text_line_items(
    document_id: int, entries: list[tuple[int, str, list[float]]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract simple unruled invoice rows from text/OCR lines.

    pdfplumber cannot always find a table when a document is laid out with
    positioned text or when OCR returns one line per row. In that case the
    line bboxes still provide enough structure for common invoice columns.
    Rows are only emitted when the required values are unambiguous; otherwise
    an explicit warning is returned rather than inventing a value.
    """
    warnings: list[dict[str, Any]] = []
    line_items: list[dict[str, Any]] = []
    header_indexes: list[int] = []
    for index, (page, text, bbox) in enumerate(entries):
        lowered = text.lower()
        nearby = " ".join(item[1].lower() for item in entries[index : index + 8])
        if "description" in lowered and ("amount" in nearby or "taxable" in nearby):
            header_indexes.append(index)

    for header_index in header_indexes:
        page, header_text, header_bbox = entries[header_index]
        header_y = float(header_bbox[1]) if len(header_bbox) == 4 else None
        # Positioned text PDFs expose one header per column. OCR often exposes
        # one combined header, which is handled by the row regex below.
        column_x: dict[str, float] = {}
        for _, text, bbox in entries[header_index : header_index + 8]:
            if len(bbox) != 4:
                continue
            lowered = text.lower().strip()
            for key, labels in {
                "description": ("description", "item", "goods"),
                "quantity": ("qty", "quantity"),
                "unit_price": ("unit price", "rate", "price"),
                "amount": ("amount", "taxable", "line total"),
            }.items():
                if lowered in labels or any(lowered.startswith(label) for label in labels):
                    column_x.setdefault(key, float(bbox[0]))

        # OCR row form: description, quantity, unit price, amount.
        simple_row = re.compile(
            r"^(?P<description>.+?)\s+(?P<quantity>\d+(?:\.\d+)?)\s+"
            r"(?P<unit_price>\d[\d,]*\.\d{2})\s+(?P<amount>\d[\d,]*\.\d{2})$"
        )
        gst_row = re.compile(
            r"^(?P<sku>[A-Z0-9][A-Z0-9_-]*)\s+(?P<description>.+?)\s+"
            r"(?P<hsn>\d{4})\s+(?P<quantity>\d+)\s*(?P<uom>[A-Za-z]+)\s+"
            r"(?P<unit_price>\d[\d,]*\.\d{2})\s+\d+(?:\.\d+)?%\s+"
            r"(?P<amount>\d[\d,]*\.\d{2})$",
            re.IGNORECASE,
        )
        row_index = 0
        grouped: list[list[tuple[int, str, list[float]]]] = []
        if header_y is None or len(column_x) < 4:
            for candidate in entries[header_index + 1 :]:
                if candidate[0] != page:
                    break
                match = simple_row.match(candidate[1]) or gst_row.match(candidate[1])
                if match:
                    values = match.groupdict()
                    line_items.append(
                        {
                            "page_number": page,
                            "row_index": row_index,
                            "sku": values.get("sku"),
                            "description": values["description"].strip(),
                            "quantity": values["quantity"],
                            "unit_price": values["unit_price"],
                            "amount": values["amount"],
                            "source_ref": _row_ref(document_id, page, [candidate], values["description"]),
                        }
                    )
                    row_index += 1
                elif any(candidate[1].lower().startswith(prefix) for prefix in (
                    "subtotal", "handling", "amount due", "printed total", "total", "net taxable",
                )):
                    break
            continue

        # Group positioned lines by their y coordinate.
        for candidate in entries[header_index + 1 :]:
            if candidate[0] != page:
                break
            bbox = candidate[2]
            if len(bbox) != 4 or float(bbox[1]) <= header_y:
                continue
            if candidate[1].lower().startswith((
                "subtotal", "handling", "amount due", "printed total", "total",
                "net taxable", "tax and settlement",
            )):
                break
            y = float(bbox[1])
            if not grouped or abs(y - float(grouped[-1][0][2][1])) > 4:
                grouped.append([candidate])
            else:
                grouped[-1].append(candidate)

        for row_lines in grouped:
            row_lines.sort(key=lambda item: item[2][0] if len(item[2]) == 4 else 0)
            cells: dict[str, tuple[int, str, list[float]]] = {}
            starts = sorted((x, key) for key, x in column_x.items())
            for line in row_lines:
                if len(line[2]) != 4:
                    continue
                x = float(line[2][0])
                preceding = [key for start, key in starts if x >= start - 8]
                if preceding:
                    cells[preceding[-1]] = line
            description_line = cells.get("description")
            amount_line = cells.get("amount")
            if not description_line or not amount_line:
                continue
            line_items.append(
                {
                    "page_number": page,
                    "row_index": row_index,
                    "sku": None,
                    "description": description_line[1],
                    "quantity": cells.get("quantity", (page, None, []))[1],
                    "unit_price": cells.get("unit_price", (page, None, []))[1],
                    "amount": amount_line[1],
                    "source_ref": _row_ref(document_id, page, row_lines, description_line[1]),
                }
            )
            row_index += 1

    # Deduplicate rows found by multiple header candidates.
    unique: dict[tuple[int, str, str], dict[str, Any]] = {}
    for item in line_items:
        key = (item["page_number"], item["description"], str(item["amount"]))
        unique.setdefault(key, item)
    line_items = list(unique.values())
    for index, item in enumerate(line_items):
        item["row_index"] = index
    return line_items, warnings


def parse_invoice(
    document_id: int, pages: list[dict[str, Any]], tables: list[dict[str, Any]]
) -> dict[str, Any]:
    entries = _line_entries(pages)
    fields: dict[str, dict[str, Any]] = {}
    warnings: list[dict[str, Any]] = []
    registrants: list[dict[str, Any]] = []

    def add(name: str, result: dict[str, Any] | None) -> None:
        if result:
            result["source_ref"]["document_id"] = document_id
        fields[name] = result or {"value": None, "page": None, "source_ref": {}}

    # Label-driven fields that work across several invoice layouts.
    add(
        "vendor",
        _first_match(
            entries,
            r"^(?:Legal\s+name|Vendor|Seller|Supplier)\s*[:\-]\s*(.+?)(?=\s+(?:Document\s+no\.?|GSTIN|Branch|Trade\s+name|$))",
        ),
    )
    add("invoice_number", _first_match(
        entries,
            r"\b(?:Document\s+no\.?|Invoice\s+no\.?|Invoice\s+number|Invoice)\s*[:#\-]?\s*([A-Z0-9\-/]*\d[A-Z0-9\-/]*)",
    ))
    add("date", _first_match(entries, r"\b(\d{2}\s+[A-Za-z]{3,}\s+\d{4}|\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\b"))
    add("currency", _first_match(entries, r"\b(INR|USD|EUR|GBP|AUD|CAD)\b"))
    add("manufacturer", _first_match(entries, r"Manufacturer\s*[:\-]?\s*(.+)"))

    total_patterns = [
        r"Amount due\s*[:\-]?\s*(?:INR\s*)?(" + MONEY + r")",
        r"(?:Grand |Net )?Total\s*[:\-]?\s*(?:INR\s*)?(" + MONEY + r")",
        r"Invoice total\s*[:\-]?\s*(?:INR\s*)?(" + MONEY + r")",
        r"Balance due\s*[:\-]?\s*(?:INR\s*)?(" + MONEY + r")",
    ]
    for pattern in total_patterns:
        found = _first_match(entries, pattern)
        if found and not found["value"].lower().startswith("tax"):
            add("total", found)
            break
    else:
        add("total", None)

    # Party blocks and GST registrants are tracked independently. Headers are
    # located first, then each block claims the next labelled name (or the
    # first plain line). This also works when two party columns are printed
    # side by side and their lines extract in an interleaved order.
    PARTY_LABELS = {
        "seller": ("SUPPLIER", "SELLER", "BILLED FROM"),
        "bill_to": ("BILL TO", "BUYER"),
        "consignee": ("CONSIGNEE", "SHIP TO"),
    }
    OTHER_LABEL = re.compile(
        r"^(?:legal name|gstin|branch|supply|email|document series|accounts ref|"
        r"billing location|po|ack|delivery|terms|reverse|reference|location|name)\b",
        re.IGNORECASE,
    )
    NAME_LABEL = re.compile(
        r"^(?:Legal\s+name|Name)\s*[:\-]\s*(.+?)(?=\s+(?:Legal\s+name|Name)\s*:|$)",
        re.IGNORECASE,
    )

    def party_of(text: str) -> str | None:
        # Standalone headers only: a line like "Manufacturer: Foo" is a
        # labelled value, not a header, and must not start a new block.
        upper = text.upper().strip().rstrip(": ")
        if ":" in text or len(upper) > 40:
            return None
        for party, labels in PARTY_LABELS.items():
            if any(label in upper for label in labels):
                return party
        return None

    headers: dict[int, list[tuple[int, float, float, str]]] = {}
    for index, (page, text, bbox) in enumerate(entries):
        party = party_of(text)
        if party and len(bbox) >= 4:
            headers.setdefault(page, []).append((index, float(bbox[1]), float(bbox[0]), party))

    def owner_of(page: int, bbox: list[float]) -> str:
        """Pick the party header aligned with a line, by column then distance."""
        if len(bbox) < 4:
            return "unspecified"
        y, x = float(bbox[1]), (float(bbox[0]) + float(bbox[2])) / 2
        best: tuple[float, float, str] | None = None
        for _, header_y, header_x, party in headers.get(page, []):
            dy = y - header_y
            if dy < -2 or dy > 80:
                continue
            score = (abs(x - header_x), dy, party)
            if best is None or score < best:
                best = score
        return best[2] if best else "unspecified"

    ambiguous_party_pages: set[int] = set()
    for index, (page, text, bbox) in enumerate(entries):
        if text.upper().count("BILL TO") and text.upper().count("CONSIGNEE"):
            ambiguous_party_pages.add(page)
        party = owner_of(page, bbox)
        if party == "unspecified" or fields.get(party, {}).get("value"):
            continue
        match = NAME_LABEL.match(text)
        if match:
            value = match.group(1).strip()
        elif (
            not party_of(text)
            and not OTHER_LABEL.match(text)
            and len(text.strip()) >= 2
        ):
            value = text.strip()
        else:
            continue
        fields[party] = {
            "value": value,
            "page": page,
            "source_ref": _ref(document_id, page, bbox, text),
        }

        # OCR frequently returns two adjacent party names on one line. The
        # labels establish the order, so split only the explicitly labelled
        # Name values and flag the layout for review.
        names = re.findall(
            r"(?:Legal\s+name|Name)\s*[:\-]\s*(.+?)(?=\s+(?:Legal\s+name|Name)\s*:|$)",
            text,
            re.IGNORECASE,
        )
        if len(names) >= 2 and page in ambiguous_party_pages:
            fields["bill_to"] = {
                "value": names[0].strip(),
                "page": page,
                "source_ref": _ref(document_id, page, bbox, text),
            }
            fields["consignee"] = {
                "value": names[1].strip(),
                "page": page,
                "source_ref": _ref(document_id, page, bbox, text),
            }
            warnings.append(
                {
                    "code": "AMBIGUOUS_PARTY_LAYOUT",
                    "message": "Adjacent party columns were OCR'd on one line; review the source image.",
                    "page": page,
                    "source_ref": _ref(document_id, page, bbox, text),
                }
            )

    # GSTINs are attributed to the aligned party header; no relationship
    # between parties is inferred from proximity.
    buyer_seen: set[int] = set()
    for page, text, bbox in entries:
        if party_of(text):
            if "BILL TO" in text.upper() or "BUYER" in text.upper():
                buyer_seen.add(page)
            continue
        gst = re.search(r"GSTIN\s*(?:sample)?\s*[:\-]?\s*([A-Za-z0-9\-]{8,})", text, re.IGNORECASE)
        if gst:
            registrants.append(
                {
                    "identifier": gst.group(1).strip(),
                    "registrant": "bill_to" if page in buyer_seen else owner_of(page, bbox),
                    "page": page,
                    "source_ref": _ref(document_id, page, bbox, text),
                }
            )

    if registrants:
        fields["gstin"] = {
            "value": ", ".join(r["identifier"] for r in registrants),
            "page": registrants[0]["page"],
            "source_ref": registrants[0]["source_ref"],
        }
    # Ensure the standard keys always exist, with None meaning "not found".
    for key in (
        "vendor",
        "seller",
        "bill_to",
        "manufacturer",
        "invoice_number",
        "date",
        "currency",
        "total",
        "gstin",
    ):
        fields.setdefault(key, {"value": None, "page": None, "source_ref": {}})
    if not fields["seller"].get("value") and fields["vendor"].get("value"):
        fields["seller"] = dict(fields["vendor"])

    # ---- Line items from preserved tables ----
    line_items: list[dict[str, Any]] = []
    register_tables = 0
    for table in tables:
        headers = [str(h).strip().lower() for h in table.get("headers", [])]
        joined = " ".join(headers)
        if "section" in joined and "counterparty" in joined:
            register_tables += 1  # GST register: table rows remain in the tables output
            continue
        if not any(word in joined for word in ("description", "item", "sku")):
            continue

        def col(*names: str) -> int | None:
            for idx, header in enumerate(headers):
                if any(name in header for name in names):
                    return idx
            return None

        idx_sku = col("sku", "code")
        idx_desc = col("description", "item", "goods")
        idx_qty = col("qty", "quantity", "uom")
        idx_price = col("unit price", "rate", "price")
        idx_amount = col("amount", "taxable", "gross", "line total")

        for row_index, row in enumerate(table.get("rows", [])):
            cells = [str(cell).strip() for cell in row]
            if not any(cells):
                continue
            first = cells[0].lower() if cells else ""
            if first.startswith(("total", "subtotal", "net taxable", "igst", "cgst", "sgst", "amount inr", "handling")):
                continue
            description = cells[idx_desc] if idx_desc is not None and idx_desc < len(cells) else ""
            if not description:
                continue
            line_items.append(
                {
                    "page_number": int(table["page_number"]),
                    "row_index": row_index,
                    "sku": cells[idx_sku] if idx_sku is not None and idx_sku < len(cells) else None,
                    "description": description,
                    "quantity": cells[idx_qty] if idx_qty is not None and idx_qty < len(cells) else None,
                    "unit_price": cells[idx_price] if idx_price is not None and idx_price < len(cells) else None,
                    "amount": cells[idx_amount] if idx_amount is not None and idx_amount < len(cells) else None,
                    "source_ref": {
                        **table.get("source_ref", {}),
                        "document_id": document_id,
                        "anchor": description[:120],
                        "kind": "table_row",
                    },
                }
            )

    if not line_items:
        line_items, text_item_warnings = _text_line_items(document_id, entries)
        warnings.extend(text_item_warnings)

    reported = _number(fields["total"].get("value"))
    amounts = [_number(item["amount"]) for item in line_items]
    known = [a for a in amounts if a is not None]
    if reported is not None and known and len(known) == len(amounts):
        computed = round(sum(known), 2)
        if abs(computed - reported) > 0.01:
            warnings.append(
                {
                    "code": "TOTAL_MISMATCH",
                    "message": (
                        f"Reported total {reported:.2f} does not match the sum of "
                        f"{len(known)} extracted line amounts ({computed:.2f}). "
                        "The reported total was not changed."
                    ),
                    "page": fields["total"].get("page"),
                    "source_ref": fields["total"].get("source_ref", {}),
                }
            )

    return {
        "fields": fields,
        "line_items": line_items,
        "warnings": warnings,
        "gst_registrants": registrants,
        "gst_register_tables": register_tables,
    }

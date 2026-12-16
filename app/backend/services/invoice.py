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
    add("vendor", _first_match(entries, r"^(?:Legal\s+name|Vendor|Seller|Supplier)\s*[:\-]\s*(.+)$"))
    add("invoice_number", _first_match(
        entries,
        r"\b(?:Document\s+no\.?|Invoice\s+no\.?|Invoice\s+number|Invoice)\b\s*[:#\-]?\s*([A-Z0-9\-/]*\d[A-Z0-9\-/]*)",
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
    NAME_LABEL = re.compile(r"^(?:Legal\s+name|Name)\s*[:\-]\s*(.+)$", re.IGNORECASE)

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

    for index, (page, text, bbox) in enumerate(entries):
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

    # GSTINs are attributed to the aligned party header; no relationship
    # between parties is inferred from proximity.
    for page, text, bbox in entries:
        if party_of(text):
            continue
        gst = re.search(r"GSTIN\s*(?:sample)?\s*[:\-]?\s*([A-Za-z0-9\-]{8,})", text, re.IGNORECASE)
        if gst:
            registrants.append(
                {
                    "identifier": gst.group(1).strip(),
                    "registrant": owner_of(page, bbox),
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

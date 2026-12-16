"""Repeatable end-to-end evaluation against demo fixtures.

Runs repeatable checks through the real HTTP API (TestClient), writes a human
readable report to evaluation/RESULTS.md and raw data to evaluation/results.json.
No answer is hardcoded in the application; checks only assert observable
behaviour and traceable citations.
"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TEMP = tempfile.mkdtemp(prefix="practice-desk-eval-")
os.environ["PRACTICE_DESK_DATA_DIR"] = TEMP
os.environ["PRACTICE_DESK_PRODUCTION"] = "0"
os.environ.pop("RAILWAY_ENVIRONMENT", None)
os.environ.setdefault("TESSERACT_CMD", "")

from fastapi.testclient import TestClient  # noqa: E402

from app.backend.config import find_tesseract  # noqa: E402

if not os.environ.get("TESSERACT_CMD"):
    os.environ["TESSERACT_CMD"] = find_tesseract()

from app.backend.services import ocr  # noqa: E402

tesseract_available = ocr.tesseract_available

from app.backend.main import app  # noqa: E402

FIXTURES = ROOT / "demo_data" / "UBI_SDE_Dense_Demo_Fixtures"
RESULTS: list[dict] = []


def record(name, input_desc, expected, observed, passed, explanation):
    RESULTS.append({
        "check": name,
        "input": input_desc,
        "expected": expected,
        "observed": str(observed)[:1200],
        "passed": bool(passed),
        "explanation": explanation,
    })
    print(f"[{'PASS' if passed else 'FAIL'}] {name}: {str(observed)[:180]}")


def guard(name, input_desc, expected, explanation_on_fail, fn):
    try:
        observed, passed, explanation = fn()
    except Exception as exc:
        observed, passed, explanation = repr(exc), False, explanation_on_fail
    record(name, input_desc, expected, observed, passed, explanation)


def H(token: str) -> dict[str, str]:
    return {"X-Session-Token": token}


def register(client, email, firm):
    response = client.post("/api/auth/register", json={
        "email": email, "password": "DemoPass123!", "full_name": email.split("@")[0], "firm_name": firm,
    })
    assert response.status_code == 201, response.text
    return response.json()


def create_client(client, token, firm_id, name):
    response = client.post("/api/clients", headers=H(token), params={"firm_id": firm_id},
                           json={"firm_id": firm_id, "name": name, "description": "evaluation"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def upload(client, token, firm_id, client_id, path: Path):
    data = path.read_bytes()
    response = client.post(
        "/api/documents/upload",
        headers=H(token),
        data={"firm_id": firm_id, "client_id": client_id},
        files=[("files", (path.name, data, mimetypes.guess_type(path.name)[0] or "application/octet-stream"))],
    )
    assert response.status_code == 202, response.text
    return response.json()["documents"][0]


def wait(client, token, doc_id, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/api/documents/{doc_id}", headers=H(token))
        if response.status_code == 200 and response.json()["status"] in ("ready", "failed"):
            data = response.json()
            data["document_id"] = doc_id
            return data
        time.sleep(0.1)
    return {"status": "timeout"}


def pages(client, token, doc_id):
    return client.get(f"/api/documents/{doc_id}/pages", headers=H(token)).json()


def ask(client, token, firm_id, client_id, query, document_id=None):
    return client.post("/api/search", headers=H(token), json={
        "firm_id": firm_id, "client_id": client_id, "query": query,
        "document_id": document_id, "top_k": 5,
    }).json()


def run() -> None:
    with TestClient(app) as client:
        owner = register(client, "eval.owner@example.test", "Evaluation Firm")
        token, firm_id = owner["token"], owner["active_firm_id"]
        c_juniper = create_client(client, token, firm_id, "Juniper Transit")
        c_meridian = create_client(client, token, firm_id, "Meridian Venue Works")
        c_cedar = create_client(client, token, firm_id, "Cedar Fulfilment")
        c_recovery = create_client(client, token, firm_id, "OCR and Recovery")

        text_invoice = FIXTURES / "04_OCR_And_Recovery/01_text_invoice.pdf"
        scanned = FIXTURES / "04_OCR_And_Recovery/03_scanned_invoice.png"
        rotated = FIXTURES / "04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg"
        handwritten = FIXTURES / "04_OCR_And_Recovery/timber_invoice_handwritten_page.png"
        corrupted = FIXTURES / "04_OCR_And_Recovery/corrupted_invoice_expected_failure.pdf"
        register_pdf = FIXTURES / "02_Meridian_Venue_Works/04_GST_sectionwise_invoice_register.pdf"
        agreement = FIXTURES / "03_Cedar_Fulfilment/02_vendor_agreement_24_pages.pdf"
        notice = FIXTURES / "03_Cedar_Fulfilment/01_cold_chain_service_notice.pdf"
        steel = FIXTURES / "01_Juniper_Transit/01_steel_tax_invoice.pdf"
        distributor = FIXTURES / "02_Meridian_Venue_Works/01_steel_distributor_invoice.pdf"
        registration_scan = FIXTURES / "02_Meridian_Venue_Works/03_manufacturer_registration_scan.pdf"
        credit_note = FIXTURES / "02_Meridian_Venue_Works/02_credit_note_with_original_reference.pdf"

        d_text = wait(client, token, upload(client, token, firm_id, c_recovery, text_invoice)["document_id"])
        d_scan = wait(client, token, upload(client, token, firm_id, c_recovery, scanned)["document_id"])
        d_rot = wait(client, token, upload(client, token, firm_id, c_recovery, rotated)["document_id"])
        d_hand = wait(client, token, upload(client, token, firm_id, c_recovery, handwritten)["document_id"])
        d_reg = wait(client, token, upload(client, token, firm_id, c_meridian, register_pdf)["document_id"])
        d_agreement = wait(client, token, upload(client, token, firm_id, c_cedar, agreement)["document_id"])
        d_notice = wait(client, token, upload(client, token, firm_id, c_cedar, notice)["document_id"])
        d_steel = wait(client, token, upload(client, token, firm_id, c_juniper, steel)["document_id"])
        d_dist = wait(client, token, upload(client, token, firm_id, c_meridian, distributor)["document_id"])
        d_regscan = wait(client, token, upload(client, token, firm_id, c_meridian, registration_scan)["document_id"])

        # 1 — selectable text extraction
        def check_text():
            p = pages(client, token, d_text["document_id"])
            content = " ".join(page["text"] for page in p)
            ok = "Invoice JT-2026-014" in content and "Northbay Supplies" in content
            return f"{len(p)} page(s); first 120 chars: {content[:120]}", ok, "PyMuPDF should preserve selectable text and party names."
        guard("1. Selectable-text extraction", text_invoice.name, "Invoice number and vendor appear in page text", "", check_text)

        # 2 — OCR extraction
        def check_ocr():
            p = pages(client, token, d_scan["document_id"])
            text = " ".join(page["text"] for page in p)
            ok = d_scan["status"] == "ready" and any(x["source_type"] == "ocr" for x in p) and len(text.strip()) > 20
            return f"status={d_scan['status']}; {len(text.strip())} OCR chars: {text[:140]}", ok, "Tesseract must produce text from the scanned PNG." if tesseract_available() else "Tesseract is unavailable."
        guard("2. OCR extraction", scanned.name, "Ready document with OCR page text", "Tesseract executable missing or scan unreadable.", check_ocr)

        # 3 — dense table extraction
        def check_tables():
            data = client.get(f"/api/documents/{d_reg['document_id']}/extracted", headers=H(token)).json()
            biggest = max((len(t["rows"]) for t in data["tables"]), default=0)
            total = sum(len(t["rows"]) for t in data["tables"])
            return f"{len(data['tables'])} tables; largest={biggest}; total rows={total}", total >= 170, "pdfplumber should preserve the 173 GST register rows across pages."
        guard("3. Table extraction", register_pdf.name, "At least 170 preserved table rows", "", check_tables)

        # 3b — invoice rows and displayed-total mismatch
        def check_line_items():
            data = client.get(
                f"/api/documents/{d_text['document_id']}/extracted",
                headers=H(token),
            ).json()
            rows = data.get("line_items", [])
            mismatch = any(w.get("code") == "TOTAL_MISMATCH" for w in data.get("warnings", []))
            ok = (
                len(rows) == 3
                and rows[0]["description"] == "Dock labels"
                and rows[0]["quantity"] == "3"
                and rows[0]["unit_price"] == "1,240.00"
                and rows[0]["amount"] == "3,720.00"
                and mismatch
            )
            return f"rows={len(rows)}; mismatch_warning={mismatch}", ok, "Invoice rows and a displayed-total mismatch must remain inspectable."
        guard("3b. Invoice rows and mismatch", text_invoice.name, "Three rows with source-backed values and a mismatch warning", "", check_line_items)

        # 4 — long agreement retrieval with correct page citation
        def check_agreement():
            result = ask(client, token, firm_id, c_cedar, "claim deadline for delayed temperature-controlled shipment")
            evidence = result.get("evidence", [])
            top = evidence[0]["citation"] if evidence else {}
            ok = bool(evidence) and 10 <= int(top.get("page", 0)) <= 20 and "temperature-controlled" in evidence[0]["snippet"].lower()
            return f"pages={[e['citation']['page'] for e in evidence[:4]]}; answer={result['answer'][:160]}", ok, "Chunk-level TF-IDF must find the specific schedule rather than the generic early deadline."
        guard("4. Search relevance and page citation", f"{agreement.name} + query about delayed cold-chain claim deadline", "Top evidence from the middle of the 24-page agreement with temperature-controlled clause", "", check_agreement)

        # 4b — honest no-answer
        def check_no_answer():
            result = ask(client, token, firm_id, c_cedar, "quarterly cricket scorecard for 1998")
            ok = result.get("answer") == "Not found in the indexed documents." and not result.get("evidence")
            return f"answer={result.get('answer')!r}; evidence={len(result.get('evidence', []))}", ok, "Unsupported questions must not receive an extracted passage."
        guard("4b. Honest no-answer", "Unsupported question in Cedar workspace", "Not found in the indexed documents.", "", check_no_answer)

        # 4c — explicit cross-document precedence evidence
        def check_conflicts():
            result = ask(
                client, token, firm_id, c_cedar,
                "temperature-controlled remedy deadline notice agreement precedence",
            )
            ok = bool(result.get("conflicts")) and len({
                item["citation"]["document_id"] for item in result.get("evidence", [])
            }) >= 2
            return f"documents={result.get('document_count')}; conflicts={len(result.get('conflicts', []))}", ok, "Potentially conflicting or precedence-related passages must remain visible with citations."
        guard("4c. Conflicting evidence", f"{notice.name} + {agreement.name}", "Both sources remain visible with a conflict/precedence notice", "", check_conflicts)

        # 5 — duplicate upload detection
        def check_duplicate():
            before = client.get("/api/documents", headers=H(token), params={"firm_id": firm_id, "client_id": c_recovery}).json()
            second = upload(client, token, firm_id, c_recovery, text_invoice)
            after = client.get("/api/documents", headers=H(token), params={"firm_id": firm_id, "client_id": c_recovery}).json()
            ok = second["duplicate"] is True and len(after) == len(before)
            return f"duplicate={second['duplicate']}; docs before={len(before)} after={len(after)}", ok, "Identical bytes in the same workspace must not create another searchable document."
        guard("5. Duplicate detection", "Upload the exact text_invoice.pdf bytes twice", "Second upload reports duplicate; document count unchanged", "", check_duplicate)

        # 6 — background failure isolation and retry
        def check_recovery():
            bad = wait(client, token, upload(client, token, firm_id, c_recovery, corrupted)["document_id"])
            good = d_text
            retried = client.post(f"/api/documents/{bad['document_id']}/retry", headers=H(token))
            bad_after = wait(client, token, bad["document_id"])
            ok = bad["status"] == "failed" and retried.status_code == 200 and bad_after["status"] in ("failed", "queued", "processing") and good["status"] == "ready"
            return f"corrupt={bad['status']} after_retry={bad_after['status']}; other={good['status']}", ok, "A corrupt PDF fails cleanly, retry is accepted, and other jobs remain ready."
        guard("6. Background processing and retry", f"{corrupted.name} plus a valid invoice", "Corrupt job fails without blocking other ready jobs; retry is safe", "", check_recovery)

        # 7 — tenant and assignment isolation
        def check_tenant():
            other = register(client, "eval.other@example.test", "Other Evaluation Firm")
            other_token, other_firm = other["token"], other["active_firm_id"]
            other_client_id = create_client(client, other_token, other_firm, "Private Client")
            denied_doc = client.get(f"/api/documents/{d_steel['document_id']}", headers=H(other_token)).status_code
            denied_search = client.post("/api/search", headers=H(other_token), json={
                "firm_id": firm_id, "client_id": c_juniper, "query": "steel"}).status_code
            denied_export = client.get(f"/api/exports/documents/{d_steel['document_id']}", headers=H(other_token)).status_code

            # Add an accountant in firm A with no Meridian assignment.
            client.post(f"/api/firms/{firm_id}/members", headers=H(token), json={
                "email": "eval.unassigned@example.test", "password": "DemoPass123!",
                "full_name": "Unassigned", "role": "accountant"})
            unassigned = client.post("/api/auth/login", json={"email": "eval.unassigned@example.test", "password": "DemoPass123!"}).json()
            denied_client = client.get("/api/documents", headers=H(unassigned["token"]),
                                       params={"firm_id": firm_id, "client_id": c_meridian}).status_code
            ok = all(code in (403, 404) for code in (denied_doc, denied_search, denied_export, denied_client))
            return f"other firm doc/search/export={denied_doc}/{denied_search}/{denied_export}; unassigned client={denied_client}", ok, "Server-side checks must reject every cross-tenant and unassigned access."
        guard("7. Multi-tenant isolation", "Second firm, unassigned accountant and cross-client file/search/export requests", "All requests denied by the backend", "", check_tenant)

        # 8 — cache reuse and invalidation
        def check_cache():
            q = "manufacturer GST registration for steel"
            first = ask(client, token, firm_id, c_meridian, q)
            second = ask(client, token, firm_id, c_meridian, q)
            before_version = second["index_version"]
            new_doc = upload(client, token, firm_id, c_meridian, credit_note)
            wait(client, token, new_doc["document_id"])
            third = ask(client, token, firm_id, c_meridian, q)
            ok = (second.get("cache_hit") is True and third.get("cache_hit") is False
                  and third["index_version"] > before_version)
            return f"fresh={first.get('cache_hit')} repeat={second.get('cache_hit')} after_index_change={third.get('cache_hit')}; versions {before_version}->{third['index_version']}", ok, "Repeated query reuses cache; a newly indexed document bumps the version and forces a fresh search."
        guard("8. Cache reuse and invalidation", "Repeat the same Meridian query, then make a new document searchable", "Second call cached; call after index change fresh", "", check_cache)

        # 9 — JSON export completeness
        def check_export():
            response = client.get(f"/api/exports/documents/{d_text['document_id']}", headers=H(token))
            data = response.json()
            keys = {"pages", "invoice_fields", "line_items", "warnings", "document"}
            sources = any(f.get("source_ref") for f in data.get("invoice_fields", []))
            ok = response.status_code == 200 and keys.issubset(data) and sources and "attachment" in response.headers.get("content-disposition", "")
            return f"keys={sorted(data.keys())}; source_refs={sources}", ok, "Export must be downloadable JSON with structured data and source references."
        guard("9. JSON export", f"Export document #{d_text['document_id']}", "Downloadable JSON with pages, fields, tables, warnings and references", "", check_export)

        # 10 — handwritten / rotated image OCR
        def check_handwriting():
            rotated_text = " ".join(p["text"] for p in pages(client, token, d_rot["document_id"]))
            hand_text = " ".join(p["text"] for p in pages(client, token, d_hand["document_id"]))
            ok = len(rotated_text.strip()) > 20 and len(hand_text.strip()) > 20
            return f"rotated chars={len(rotated_text.strip())} handwritten chars={len(hand_text.strip())}", ok, "Both synthetic handwriting scans should yield some legible OCR text."
        guard("10. Handwritten and rotated scans", "timber_invoice_handwritten_rotated.jpg and handwritten_page.png", "OCR returns text from both images", "", check_handwriting)

        # 11 — distinct role separation in invoice data
        def check_roles():
            data = client.get(f"/api/documents/{d_dist['document_id']}/extracted", headers=H(token)).json()
            fields = {f["name"]: f["value"] for f in data["invoice_fields"]}
            seller, manufacturer, bill_to = fields.get("seller"), fields.get("manufacturer"), fields.get("bill_to")
            ok = bool(seller and manufacturer and bill_to) and seller != manufacturer and bill_to != manufacturer
            return f"seller={seller!r}; manufacturer={manufacturer!r}; bill_to={bill_to!r}", ok, "Distributor, manufacturer and bill-to party must be separate extracted fields."
        guard("11. Party role separation", distributor.name, "Seller, manufacturer and bill-to extracted as different values", "", check_roles)

        # 12 — chat history isolation
        def check_chat():
            client.post("/api/chat", headers=H(token), json={
                "firm_id": firm_id, "client_id": c_cedar, "query": "temperature-controlled claim deadline"})
            cedar_history = client.get("/api/chat/history", headers=H(token),
                                       params={"firm_id": firm_id, "client_id": c_cedar}).json()
            juniper_history = client.get("/api/chat/history", headers=H(token),
                                         params={"firm_id": firm_id, "client_id": c_juniper}).json()
            other = register(client, "eval.chatuser@example.test", "Chat Isolation Firm")
            denied = client.get("/api/chat/history", headers=H(other["token"]),
                                params={"firm_id": firm_id, "client_id": c_cedar}).status_code
            ok = len(cedar_history) > 0 and len(juniper_history) == 0 and denied in (403, 404)
            return f"cedar={len(cedar_history)} juniper={len(juniper_history)} other_firm_status={denied}", ok, "Chat threads are scoped per client and hidden from other firms."
        guard("12. Chat history isolation", "Ask in Cedar; read Cedar, Juniper and another firm's history", "Only Cedar history visible", "", check_chat)

        health = client.get("/api/health").json()
        record("Environment", "Tesseract and database", "OCR binary available and SQLite initialised",
               f"ocr_available={health['ocr_available']}; db={health['database']}",
               health["ocr_available"], "OCR checks depend on the Tesseract executable.")


def write_reports() -> None:
    out_dir = ROOT / "evaluation"
    out_dir.mkdir(exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(RESULTS, indent=2), encoding="utf-8")
    passed = sum(1 for r in RESULTS if r["passed"])
    lines = [
        "# Practice Desk — Evaluation Results",
        "",
        f"Executed: {time.strftime('%Y-%m-%d %H:%M:%S')}  ",
        f"Checks: **{len(RESULTS)}** · Passed: **{passed}** · Failed: **{len(RESULTS) - passed}**",
        "",
        "Each check runs against the real API using the supplied synthetic fixtures. "
        "The application does not contain fixture answers; retrieval reads the indexed text.",
        "",
        "| # | Check | Input | Expected | Observed | Result | Explanation |",
        "|---|---|---|---|---|---|---|",
    ]
    for index, item in enumerate(RESULTS, 1):
        clean = lambda value: str(value).replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {index} | {clean(item['check'])} | {clean(item['input'])} | {clean(item['expected'])} | "
            f"{clean(item['observed'])} | {'PASS' if item['passed'] else 'FAIL'} | {clean(item['explanation'])} |"
        )
    lines += ["", "## Notes", "", "- OCR checks are skipped-as-failed (not silently passed) when Tesseract is unavailable.",
              "- The corrupted PDF is expected to fail; its failure must not affect other jobs.",
              "- `pytest` provides the same checks as automated regression tests."]
    (out_dir / "RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nReport written to {out_dir / 'RESULTS.md'} ({passed}/{len(RESULTS)} passed)")


if __name__ == "__main__":
    run()
    write_reports()

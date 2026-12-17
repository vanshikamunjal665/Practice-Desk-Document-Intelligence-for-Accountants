# Practice Desk — Evaluation Results

Executed: 2026-12-17 02:40:36
Checks: **16** · Passed: **16** · Failed: **0**

Each check runs against the real API using the supplied synthetic fixtures. The application does not contain fixture answers; retrieval reads the indexed text.

## Implementation note

Selectable PDF text is extracted with PyMuPDF, tables with pdfplumber, and image or low-text pages with Pillow/Tesseract. The worker persists pages, structured invoice fields, tables, warnings and retrieval chunks before marking a document Ready. Search combines TF-IDF/cosine retrieval with lexical overlap and structured role evidence. Failures are isolated per document; automatic attempts are bounded, while a manual retry starts a new bounded cycle.

## Reproducing this report

From the repository root, install dependencies and Tesseract for OCR checks, then run `python scripts/evaluate.py`. The script uses the real API and supplied fixtures, waits for terminal document states, and writes this report. A missing Tesseract binary causes OCR-dependent checks to fail rather than silently pass.

## Limitations

This is one evaluation run against synthetic fixtures, not a production-scale benchmark. Handwritten OCR and unusual table layouts remain best-effort, and extractive TF-IDF search does not resolve legal conflicts.

| # | Check | Input | Expected | Observed | Result | Explanation |
|---|---|---|---|---|---|---|
| 1 | 1. Selectable-text extraction | 01_text_invoice.pdf | Invoice number and vendor appear in page text | 1 page(s); first 120 chars: Invoice JT-2026-014 Northbay Supplies \| 02 Dec 2026 \| Currency: INR SUPPLIER BILL TO Northbay Supplies Juniper Transit 8 | PASS | PyMuPDF should preserve selectable text and party names. |
| 2 | 2. OCR extraction | 03_scanned_invoice.png | Ready document with OCR page text | status=ready; 302 OCR chars: Date: 04 Dec 2026 \| Currency: INR SUPPLIER BILL TO Quartz Paper Co. Pine Studio Description Qty Unit price Amount Receipt rolls 12 180.00 2, | PASS | Tesseract must produce text from the scanned PNG. |
| 3 | 3. Table extraction | 04_GST_sectionwise_invoice_register.pdf | At least 170 preserved table rows | 7 tables; largest=25; total rows=173 | PASS | pdfplumber should preserve the 173 GST register rows across pages. |
| 4 | 3b. Invoice rows and mismatch | 01_text_invoice.pdf | Three rows with source-backed values and a mismatch warning | rows=3; mismatch_warning=True | PASS | Invoice rows and a displayed-total mismatch must remain inspectable. |
| 5 | 4. Search relevance and page citation | 02_vendor_agreement_24_pages.pdf + query about delayed cold-chain claim deadline | Top evidence from the middle of the 24-page agreement with temperature-controlled clause | pages=[13, 1, 1, 12]; answer=13.2 Operative requirement The parties agree that for a delayed temperature-controlled shipment, a remedy request must be received within 14 calendar days after | PASS | Chunk-level TF-IDF must find the specific schedule rather than the generic early deadline. |
| 6 | 4b. Honest no-answer | Unsupported question in Cedar workspace | Not found in the indexed documents. | answer='Not found in the indexed documents.'; evidence=0 | PASS | Unsupported questions must not receive an extracted passage. |
| 7 | 4c. Conflicting evidence | 01_cold_chain_service_notice.pdf + 02_vendor_agreement_24_pages.pdf | Both sources remain visible with a conflict/precedence notice | documents=2; conflicts=1 | PASS | Potentially conflicting or precedence-related passages must remain visible with citations. |
| 8 | 5. Duplicate detection | Upload the exact text_invoice.pdf bytes twice | Second upload reports duplicate; document count unchanged | duplicate=True; docs before=4 after=4 | PASS | Identical bytes in the same workspace must not create another searchable document. |
| 9 | 6. Background processing and retry | corrupted_invoice_expected_failure.pdf plus a valid invoice | Corrupt job fails without blocking other ready jobs; retry is safe | corrupt=failed after_retry=failed; other=ready | PASS | A corrupt PDF fails cleanly, retry is accepted, and other jobs remain ready. |
| 10 | 7. Multi-tenant isolation | Second firm, unassigned accountant and cross-client file/search/export requests | All requests denied by the backend | other firm doc/search/export=403/403/403; unassigned client=403 | PASS | Server-side checks must reject every cross-tenant and unassigned access. |
| 11 | 8. Cache reuse and invalidation | Repeat the same Meridian query, then make a new document searchable | Second call cached; call after index change fresh | fresh=False repeat=True after_index_change=False; versions 4->5 | PASS | Repeated query reuses cache; a newly indexed document bumps the version and forces a fresh search. |
| 12 | 9. JSON export | Export document #1 | Downloadable JSON with pages, fields, tables, warnings and references | keys=['document', 'invoice_fields', 'line_items', 'pages', 'tables', 'warnings']; source_refs=True | PASS | Export must be downloadable JSON with structured data and source references. |
| 13 | 10. Handwritten and rotated scans | timber_invoice_handwritten_rotated.jpg and handwritten_page.png | OCR returns text from both images | rotated chars=2325 handwritten chars=2472 | PASS | Both synthetic handwriting scans should yield some legible OCR text. |
| 14 | 11. Party role separation | 01_steel_distributor_invoice.pdf | Seller, manufacturer and bill-to extracted as different values | seller='Rivetlane Metals Distribution'; manufacturer='Arcbeam Rolling Works'; bill_to='Meridian Venue Works' | PASS | Distributor, manufacturer and bill-to party must be separate extracted fields. |
| 15 | 12. Chat history isolation | Ask in Cedar; read Cedar, Juniper and another firm's history | Only Cedar history visible | cedar=1 juniper=0 other_firm_status=403 | PASS | Chat threads are scoped per client and hidden from other firms. |
| 16 | Environment | Tesseract and database | OCR binary available and SQLite initialised | ocr_available=True; db=C:\Users\Vanshika Munjal\AppData\Local\Temp\practice-desk-eval-v9gy4hqt\practice_desk.db | PASS | OCR checks depend on the Tesseract executable. |

## Notes

- OCR checks are skipped-as-failed (not silently passed) when Tesseract is unavailable.
- The corrupted PDF is expected to fail; its failure must not affect other jobs.
- `pytest` provides the same checks as automated regression tests.

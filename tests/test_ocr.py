"""OCR checks (skipped, not silently passed, when Tesseract is missing)."""
import pytest

from app.backend.services import ocr


pytestmark = pytest.mark.skipif(not ocr.tesseract_available(), reason="Tesseract executable is not available")



def test_scanned_image_ocr(client, workspace):
    token, doc = workspace["token"], workspace["docs"]["scan"]
    assert doc["status"] == "ready"
    pages = client.get(f"/api/documents/{doc['id']}/pages", headers={"X-Session-Token": token}).json()
    assert pages and pages[0]["source_type"] == "ocr"
    assert len(pages[0]["text"].strip()) > 20


def test_rotated_and_handwritten_pages(client, workspace):
    token = workspace["token"]
    for key in ("rotated", "handwritten"):
        doc_id = workspace["docs"][key]["id"]
        pages = client.get(f"/api/documents/{doc_id}/pages", headers={"X-Session-Token": token}).json()
        assert pages and len(pages[0]["text"].strip()) > 20
        assert any(page["source_type"] == "ocr" for page in pages)

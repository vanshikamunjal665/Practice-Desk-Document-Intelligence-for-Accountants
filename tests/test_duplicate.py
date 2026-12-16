"""SHA-256 deduplication is scoped to a client workspace."""
from pathlib import Path

from app.backend.config import PROJECT_ROOT
from tests.conftest import upload, wait_for

TEXT_FIXTURE = PROJECT_ROOT / "demo_data/UBI_SDE_Dense_Demo_Fixtures/04_OCR_And_Recovery/01_text_invoice.pdf"


def doc_count(client, token, firm_id, client_id) -> int:
    return len(client.get("/api/documents", headers={"X-Session-Token": token},
                          params={"firm_id": firm_id, "client_id": client_id}).json())


def test_same_bytes_do_not_create_duplicate_document(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    client_id = workspace["clients"]["recovery"]
    before = doc_count(client, token, firm_id, client_id)
    second = upload(client, token, firm_id, client_id, TEXT_FIXTURE)
    assert second["duplicate"] is True
    assert second["document_id"] == workspace["docs"]["text"]["id"]
    assert doc_count(client, token, firm_id, client_id) == before


def test_same_filename_different_bytes_creates_new_document(client, workspace, tmp_path):
    token, firm_id = workspace["token"], workspace["firm_id"]
    client_id = workspace["clients"]["recovery"]
    alternate = tmp_path / TEXT_FIXTURE.name
    alternate.write_bytes(b"%PDF-1.4\ndifferent content\n%%EOF")
    before = doc_count(client, token, firm_id, client_id)
    result = upload(client, token, firm_id, client_id, alternate)
    assert result["duplicate"] is False
    assert doc_count(client, token, firm_id, client_id) == before + 1
    assert wait_for(client, token, result["document_id"])["status"] == "failed"


def test_duplicate_scope_is_per_client(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    result = upload(client, token, firm_id, workspace["clients"]["juniper"], TEXT_FIXTURE)
    assert result["duplicate"] is False


def test_invalid_file_signature_is_rejected(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    response = client.post(
        "/api/documents/upload",
        headers={"X-Session-Token": token},
        data={
            "firm_id": str(firm_id),
            "client_id": str(workspace["clients"]["recovery"]),
        },
        files=[("files", ("not-a-pdf.pdf", b"not a PDF", "application/pdf"))],
    )
    assert response.status_code == 202
    item = response.json()["documents"][0]
    assert item["accepted"] is False
    assert item["error"] == "Invalid PDF signature"

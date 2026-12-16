"""Background queue, status transitions, retry and failure isolation."""
from app.backend.config import PROJECT_ROOT
from app.backend.services.worker import worker
from tests.conftest import upload, wait_for

CORRUPT = PROJECT_ROOT / "demo_data/UBI_SDE_Dense_Demo_Fixtures/04_OCR_And_Recovery/corrupted_invoice_expected_failure.pdf"
GOOD = PROJECT_ROOT / "demo_data/UBI_SDE_Dense_Demo_Fixtures/04_OCR_And_Recovery/01_text_invoice.pdf"
FOOTWEAR = PROJECT_ROOT / "demo_data/UBI_SDE_Dense_Demo_Fixtures/01_Juniper_Transit/03_safety_footwear_invoice.pdf"


def test_upload_returns_before_processing(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    result = upload(client, token, firm_id, workspace["clients"]["juniper"], FOOTWEAR)
    assert result["status"] == "queued"
    assert result["document_id"] > 0
    wait_for(client, token, result["document_id"])


def test_corrupt_pdf_fails_and_other_jobs_continue(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    client_id = workspace["clients"]["recovery"]
    bad = wait_for(client, token, upload(client, token, firm_id, client_id, CORRUPT)["document_id"])
    good = wait_for(client, token, upload(client, token, firm_id, client_id, GOOD)["document_id"])
    assert bad["status"] == "failed"
    assert bad["extraction_status"] == "failed"
    assert bad["error"]
    assert good["status"] == "ready"
    assert good["indexing_status"] == "ready"


def test_retry_is_safe_and_bounded(client, workspace):
    token = workspace["token"]
    corrupt = wait_for(client, token, upload(
        client, token, workspace["firm_id"], workspace["clients"]["recovery"], CORRUPT
    )["document_id"])
    assert corrupt["status"] == "failed"
    response = client.post(f"/api/documents/{corrupt['document_id']}/retry",
                           headers={"X-Session-Token": token})
    assert response.status_code == 200
    after = wait_for(client, token, corrupt["document_id"])
    assert after["status"] == "failed"
    assert after["attempts"] >= 1
    extracted = client.get(f"/api/documents/{corrupt['document_id']}/extracted",
                           headers={"X-Session-Token": token}).json()
    assert extracted["line_items"] == []  # no duplicate partial output


def test_worker_recovers_queued_jobs(client):
    assert worker.wait_for_idle(timeout=30)
    assert worker.is_idle()

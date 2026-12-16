"""Pytest fixtures: isolated temp database, real API client and demo uploads."""
from __future__ import annotations

import mimetypes
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DATA_DIR = tempfile.mkdtemp(prefix="practice-desk-tests-")
os.environ["PRACTICE_DESK_DATA_DIR"] = DATA_DIR
os.environ["PRACTICE_DESK_PRODUCTION"] = "0"
os.environ.pop("RAILWAY_ENVIRONMENT", None)

from fastapi.testclient import TestClient  # noqa: E402

from app.backend.config import find_tesseract  # noqa: E402
from app.backend.services import ocr  # noqa: E402

os.environ["TESSERACT_CMD"] = find_tesseract()

from app.backend.main import app  # noqa: E402

FIXTURES = ROOT / "demo_data" / "UBI_SDE_Dense_Demo_Fixtures"
PASSWORD = "DemoPass123!"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


def headers(token: str) -> dict[str, str]:
    return {"X-Session-Token": token}


def register(client: TestClient, email: str, firm: str) -> dict:
    response = client.post("/api/auth/register", json={
        "email": email, "password": PASSWORD, "full_name": email.split("@")[0], "firm_name": firm,
    })
    assert response.status_code == 201, response.text
    return response.json()


def create_client(client: TestClient, token: str, firm_id: int, name: str) -> int:
    response = client.post("/api/clients", headers=headers(token),
                           json={"firm_id": firm_id, "name": name, "description": "pytest"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def upload(client: TestClient, token: str, firm_id: int, client_id: int, path: Path) -> dict:
    response = client.post(
        "/api/documents/upload", headers=headers(token),
        data={"firm_id": firm_id, "client_id": client_id},
        files=[("files", (path.name, path.read_bytes(),
                          mimetypes.guess_type(path.name)[0] or "application/octet-stream"))],
    )
    assert response.status_code == 202, response.text
    return response.json()["documents"][0]


def wait_for(client: TestClient, token: str, document_id: int, timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/api/documents/{document_id}", headers=headers(token))
        assert response.status_code == 200, response.text
        doc = response.json()
        if doc["status"] in ("ready", "failed"):
            doc["document_id"] = document_id
            return doc
        time.sleep(0.1)
    raise AssertionError(f"document {document_id} did not finish in {timeout}s")


@pytest.fixture(scope="session")
def workspace(client):
    """One owner, four client workspaces with the core demo documents ready."""
    owner = register(client, "pytest.owner@example.test", "Pytest Advisory")
    token, firm_id = owner["token"], owner["active_firm_id"]
    clients = {
        "juniper": create_client(client, token, firm_id, "Juniper Transit"),
        "meridian": create_client(client, token, firm_id, "Meridian Venue Works"),
        "cedar": create_client(client, token, firm_id, "Cedar Fulfilment"),
        "recovery": create_client(client, token, firm_id, "OCR and Recovery"),
    }
    files = {
        "text": ("recovery", FIXTURES / "04_OCR_And_Recovery/01_text_invoice.pdf"),
        "scan": ("recovery", FIXTURES / "04_OCR_And_Recovery/03_scanned_invoice.png"),
        "rotated": ("recovery", FIXTURES / "04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg"),
        "handwritten": ("recovery", FIXTURES / "04_OCR_And_Recovery/timber_invoice_handwritten_page.png"),
        "register": ("meridian", FIXTURES / "02_Meridian_Venue_Works/04_GST_sectionwise_invoice_register.pdf"),
        "agreement": ("cedar", FIXTURES / "03_Cedar_Fulfilment/02_vendor_agreement_24_pages.pdf"),
        "notice": ("cedar", FIXTURES / "03_Cedar_Fulfilment/01_cold_chain_service_notice.pdf"),
        "steel": ("juniper", FIXTURES / "01_Juniper_Transit/01_steel_tax_invoice.pdf"),
        "distributor": ("meridian", FIXTURES / "02_Meridian_Venue_Works/01_steel_distributor_invoice.pdf"),
        "registration": ("meridian", FIXTURES / "02_Meridian_Venue_Works/03_manufacturer_registration_scan.pdf"),
    }
    docs: dict[str, dict] = {}
    for key, (client_key, path) in files.items():
        doc = upload(client, token, firm_id, clients[client_key], path)
        docs[key] = wait_for(client, token, doc["document_id"])
    return {"token": token, "firm_id": firm_id, "clients": clients, "docs": docs}

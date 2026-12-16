"""Downloadable JSON export contract."""


def test_document_export_contains_all_sections_and_sources(client, workspace):
    token, doc_id = workspace["token"], workspace["docs"]["text"]["id"]
    response = client.get(f"/api/exports/documents/{doc_id}", headers={"X-Session-Token": token})
    assert response.status_code == 200
    assert "attachment" in response.headers.get("content-disposition", "")
    data = response.json()
    for key in ("document", "pages", "invoice_fields", "line_items", "tables", "warnings"):
        assert key in data
    assert data["pages"] and data["pages"][0]["text"]
    assert any(field["source_ref"] for field in data["invoice_fields"])
    assert "storage_path" not in data["document"]


def test_workspace_export_is_access_checked(client, workspace):
    from tests.conftest import register

    other = register(client, "export.other@example.test", "Export Other Firm")
    response = client.get("/api/exports/workspace", headers={"X-Session-Token": other["token"]},
                          params={"firm_id": workspace["firm_id"],
                                  "client_id": workspace["clients"]["juniper"]})
    assert response.status_code in (403, 404)

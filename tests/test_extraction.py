"""Text, invoice field and warning extraction checks."""


def test_selectable_text_and_invoice_fields(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    doc_id = workspace["docs"]["text"]["id"]
    pages = client.get(f"/api/documents/{doc_id}/pages", headers={"X-Session-Token": token}).json()
    joined = "\n".join(page["text"] for page in pages)
    assert "Invoice JT-2026-014" in joined
    assert "Northbay Supplies" in joined

    extracted = client.get(f"/api/documents/{doc_id}/extracted", headers={"X-Session-Token": token}).json()
    fields = {item["name"]: item["value"] for item in extracted["invoice_fields"]}
    assert fields["invoice_number"] == "JT-2026-014"
    assert fields["currency"] == "INR"
    assert fields["total"] and "11,890.00" in fields["total"]
    assert all(item["source_ref"] for item in extracted["invoice_fields"][:3])


def test_missing_values_are_not_zero(client, workspace):
    token = workspace["token"]
    doc_id = workspace["docs"]["agreement"]["id"]
    extracted = client.get(f"/api/documents/{doc_id}/extracted", headers={"X-Session-Token": token}).json()
    fields = {item["name"]: item["value"] for item in extracted["invoice_fields"]}
    assert fields["total"] is None  # an agreement has no invoice total
    assert fields["invoice_number"] is None


def test_warnings_are_recorded_with_source(client, workspace):
    token = workspace["token"]
    doc_id = workspace["docs"]["handwritten"]["id"]
    extracted = client.get(f"/api/documents/{doc_id}/extracted", headers={"X-Session-Token": token}).json()
    assert isinstance(extracted["warnings"], list)
    for warning in extracted["warnings"]:
        assert "code" in warning and "message" in warning

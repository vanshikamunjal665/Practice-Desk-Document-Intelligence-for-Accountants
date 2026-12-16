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


def test_invoice_line_items_and_total_mismatch_are_persisted(client, workspace):
    token = workspace["token"]
    doc_id = workspace["docs"]["text"]["id"]
    extracted = client.get(
        f"/api/documents/{doc_id}/extracted",
        headers={"X-Session-Token": token},
    ).json()
    assert len(extracted["line_items"]) == 3
    first = extracted["line_items"][0]
    assert first["description"] == "Dock labels"
    assert first["quantity"] == "3"
    assert first["unit_price"] == "1,240.00"
    assert first["amount"] == "3,720.00"
    assert first["source_ref"]["document_id"] == doc_id
    assert any(w["code"] == "TOTAL_MISMATCH" for w in extracted["warnings"])


def test_ocr_party_columns_are_split_and_ambiguous_layout_is_flagged(client, workspace):
    token = workspace["token"]
    doc_id = workspace["docs"]["handwritten"]["id"]
    extracted = client.get(
        f"/api/documents/{doc_id}/extracted",
        headers={"X-Session-Token": token},
    ).json()
    fields = {item["name"]: item["value"] for item in extracted["invoice_fields"]}
    assert fields["seller"] == "Cedarline Timber Company"
    assert fields["bill_to"] == "Juniper Transit"
    assert fields["consignee"] == "Juniper Transit Receiving"
    assert any(w["code"] == "AMBIGUOUS_PARTY_LAYOUT" for w in extracted["warnings"])

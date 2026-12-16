"""Dense table preservation."""


def test_gst_register_rows_preserved(client, workspace):
    token, doc_id = workspace["token"], workspace["docs"]["register"]["id"]
    data = client.get(f"/api/documents/{doc_id}/extracted", headers={"X-Session-Token": token}).json()
    total_rows = sum(len(table["rows"]) for table in data["tables"])
    assert total_rows >= 170
    headers = " ".join(" ".join(table["headers"]) for table in data["tables"]).lower()
    assert "counterparty" in headers and "gstin" in headers


def test_table_headers_match_row_widths(client, workspace):
    token, doc_id = workspace["token"], workspace["docs"]["register"]["id"]
    data = client.get(f"/api/documents/{doc_id}/extracted", headers={"X-Session-Token": token}).json()
    for table in data["tables"]:
        assert table["headers"], "every table must have at least one header"
        assert all(len(row) == len(table["headers"]) for row in table["rows"])


def test_table_rows_have_source_references(client, workspace):
    token, doc_id = workspace["token"], workspace["docs"]["register"]["id"]
    data = client.get(f"/api/documents/{doc_id}/extracted", headers={"X-Session-Token": token}).json()
    for table in data["tables"]:
        assert table["source_ref"]["document_id"] == doc_id
        assert table["source_ref"]["page"] == table["page_number"]

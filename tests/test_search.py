"""Retrieval relevance, clause citation and honest no-answer behaviour."""


def ask(client, token, firm_id, client_id, query):
    response = client.post("/api/search", headers={"X-Session-Token": token}, json={
        "firm_id": firm_id, "client_id": client_id, "query": query, "top_k": 5,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_24_page_agreement_clause_is_found_on_correct_page(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    client_id = workspace["clients"]["cedar"]
    pages = client.get(f"/api/documents/{workspace['docs']['agreement']['id']}/pages",
                       headers={"X-Session-Token": token}).json()
    assert len(pages) == 24
    result = ask(client, token, firm_id, client_id,
                 "claim deadline for a delayed temperature-controlled shipment")
    assert result["evidence"], result
    top = result["evidence"][0]
    assert 10 <= top["citation"]["page"] <= 20
    assert "temperature-controlled" in top["snippet"].lower()
    assert top["citation"]["document_id"] == workspace["docs"]["agreement"]["id"]
    assert top["citation"]["label"].endswith(f"p.{top['citation']['page']}")
    assert "context" in top and top["context"]


def test_insufficient_evidence_returns_fixed_no_answer(client, workspace):
    result = ask(client, token=workspace["token"], firm_id=workspace["firm_id"],
                 client_id=workspace["clients"]["cedar"],
                 query="quarterly cricket scorecard for the year 1998")
    assert result["answer"] == "Not found in the indexed documents."
    assert result["evidence"] == []


def test_search_is_limited_to_one_document_when_requested(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    result = client.post("/api/search", headers={"X-Session-Token": token}, json={
        "firm_id": firm_id, "client_id": workspace["clients"]["cedar"],
        "query": "temperature-controlled shipment deadline",
        "document_id": workspace["docs"]["notice"]["id"], "top_k": 5,
    }).json()
    for evidence in result["evidence"]:
        assert evidence["citation"]["document_id"] == workspace["docs"]["notice"]["id"]


def test_generic_document_question_returns_no_answer(client, workspace):
    result = ask(
        client,
        workspace["token"],
        workspace["firm_id"],
        workspace["clients"]["recovery"],
        "what is this document about",
    )
    assert result["answer"] == "Not found in the indexed documents."
    assert result["evidence"] == []


def test_supplier_manufacturer_query_returns_compact_role_passages(client, workspace):
    result = ask(
        client, workspace["token"], workspace["firm_id"],
        workspace["clients"]["meridian"],
        "Who supplied the steel and who manufactured it, and what GSTIN is listed?",
    )
    assert result["evidence"], result
    text = result["answer"]
    assert "Rivetlane Metals Distribution" in text
    assert "Arcbeam Rolling Works" in text
    assert "GSTIN" in text.upper()
    # The answer should not be the complete invoice/table chunk.
    assert len(text) < 1200


def test_supplier_and_manufacturer_roles_stay_distinct(client, workspace):
    result = ask(
        client, workspace["token"], workspace["firm_id"],
        workspace["clients"]["meridian"], "Who supplied the steel?",
    )
    assert "Rivetlane Metals Distribution" in result["answer"]
    assert "Arcbeam Rolling Works" not in result["answer"]
    assert all("Supplier / seller:" in item["snippet"] for item in result["evidence"])
    assert all(item["citation"]["document_id"] != workspace["docs"]["registration"]["id"]
               for item in result["evidence"])

    result = ask(
        client, workspace["token"], workspace["firm_id"],
        workspace["clients"]["meridian"], "Who manufactured the steel?",
    )
    assert "Arcbeam Rolling Works" in result["answer"]
    assert all(item["citation"]["document_id"] not in {
        workspace["docs"]["agreement"]["id"],
        workspace["docs"]["notice"]["id"],
    } for item in result["evidence"])


def test_bill_to_comes_from_structured_extraction(client, workspace):
    result = ask(
        client, workspace["token"], workspace["firm_id"],
        workspace["clients"]["meridian"], "Who is the bill-to party?",
    )
    assert "Meridian Venue Works" in result["answer"]
    assert result["evidence"]
    assert result["evidence"][0]["citation"]["document_id"] == workspace["docs"]["distributor"]["id"]


def test_gst_registrant_distinguishes_registration_and_invoice_parties(client, workspace):
    result = ask(
        client, workspace["token"], workspace["firm_id"],
        workspace["clients"]["meridian"], "Who is the GST registrant?",
    )
    assert "Arcbeam Rolling Works" in result["answer"]
    assert "OSDEMOX010SA1ZX" in result["answer"]
    assert "DEMO-BUYER-RM-071" not in result["answer"]
    assert result["evidence"][0]["citation"]["document_id"] == workspace["docs"]["registration"]["id"]


def test_role_answers_do_not_use_unrelated_table_rows(client, workspace):
    result = ask(
        client, workspace["token"], workspace["firm_id"],
        workspace["clients"]["meridian"], "Who is the seller or distributor of the steel?",
    )
    assert "Rivetlane Metals Distribution" in result["answer"]
    assert len(result["answer"]) < 500
    assert not any("RM-001" in item["snippet"] for item in result["evidence"])


def test_unsupported_specific_question_has_no_fallback_passage(client, workspace):
    result = ask(
        client, workspace["token"], workspace["firm_id"],
        workspace["clients"]["meridian"],
        "What is the office coffee machine serial number?",
    )
    assert result["answer"] == "Not found in the indexed documents."
    assert result["evidence"] == []


def test_agreement_deadline_is_page_13(client, workspace):
    result = ask(
        client, workspace["token"], workspace["firm_id"],
        workspace["clients"]["cedar"],
        "What is the claim deadline for a delayed temperature-controlled shipment?",
    )
    assert "14 calendar days" in result["answer"]
    assert result["evidence"][0]["citation"]["document_id"] == workspace["docs"]["agreement"]["id"]
    assert result["evidence"][0]["citation"]["page"] == 13


def test_one_document_scope_excludes_other_workspace_documents(client, workspace):
    agreement_id = workspace["docs"]["agreement"]["id"]
    result = client.post(
        "/api/search",
        headers={"X-Session-Token": workspace["token"]},
        json={
            "firm_id": workspace["firm_id"],
            "client_id": workspace["clients"]["cedar"],
            "query": "What is the claim deadline for a delayed temperature-controlled shipment?",
            "document_id": agreement_id,
            "top_k": 5,
        },
    ).json()
    assert result["evidence"]
    assert {item["citation"]["document_id"] for item in result["evidence"]} == {agreement_id}
    assert "14 calendar days" in result["answer"]


def test_context_does_not_cross_documents_and_explicit_conflicts_are_returned(client, workspace):
    result = ask(
        client,
        workspace["token"],
        workspace["firm_id"],
        workspace["clients"]["cedar"],
        "temperature-controlled remedy deadline notice agreement precedence",
    )
    assert result["evidence"]
    agreement_id = workspace["docs"]["agreement"]["id"]
    for evidence in result["evidence"]:
        if evidence["citation"]["document_id"] == agreement_id:
            assert "[evidence]" in evidence["context"]
            assert "calendar" in evidence["snippet"].lower() or "deadline" in evidence["snippet"].lower()
    assert result.get("conflicts")

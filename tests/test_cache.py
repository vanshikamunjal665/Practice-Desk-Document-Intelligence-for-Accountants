"""Repeat-query cache scoped by firm, client and index version."""
from app.backend.config import PROJECT_ROOT
from tests.conftest import upload, wait_for

CREDIT_NOTE = PROJECT_ROOT / "demo_data/UBI_SDE_Dense_Demo_Fixtures/02_Meridian_Venue_Works/02_credit_note_with_original_reference.pdf"


def ask(client, token, firm_id, client_id, query):
    return client.post("/api/search", headers={"X-Session-Token": token}, json={
        "firm_id": firm_id, "client_id": client_id, "query": query, "top_k": 5,
    }).json()


def test_repeat_query_is_cached_and_invalidated_by_new_index(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    client_id = workspace["clients"]["meridian"]
    query = "manufacturer GST registration details"
    first = ask(client, token, firm_id, client_id, query)
    second = ask(client, token, firm_id, client_id, query)
    assert second["cache_hit"] is True
    assert second["answer"] == first["answer"]

    version_before = second["index_version"]
    new_doc = upload(client, token, firm_id, client_id, CREDIT_NOTE)
    assert new_doc["duplicate"] is False
    wait_for(client, token, new_doc["document_id"])
    third = ask(client, token, firm_id, client_id, query)
    assert third["cache_hit"] is False
    assert third["index_version"] > version_before


def test_cache_never_crosses_client_boundaries(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    query = "claim deadline temperature controlled"
    ask(client, token, firm_id, workspace["clients"]["cedar"], query)
    other = ask(client, token, firm_id, workspace["clients"]["juniper"], query)
    assert other["cache_hit"] is False

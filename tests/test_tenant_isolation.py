"""Cross-firm and cross-client access control on the server."""
from tests.conftest import create_client, headers, register

DENIED = (403, 404)


def test_other_firm_cannot_read_documents_search_chat_or_exports(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    doc_id = workspace["docs"]["steel"]["id"]
    other = register(client, "isolation.other@example.test", "Isolation Other Firm")
    other_token = other["token"]

    assert client.get(f"/api/documents/{doc_id}", headers=headers(other_token)).status_code in DENIED
    assert client.get(f"/api/documents/{doc_id}/file", headers=headers(other_token)).status_code in DENIED
    assert client.get(f"/api/documents/{doc_id}/page-image?page=1", headers=headers(other_token)).status_code in DENIED
    assert client.get(f"/api/documents/{doc_id}/extracted", headers=headers(other_token)).status_code in DENIED
    assert client.get(f"/api/exports/documents/{doc_id}", headers=headers(other_token)).status_code in DENIED
    assert client.get("/api/exports/workspace", headers=headers(other_token),
                      params={"firm_id": firm_id, "client_id": workspace["clients"]["juniper"]}).status_code in DENIED
    assert client.post("/api/search", headers=headers(other_token), json={
        "firm_id": firm_id, "client_id": workspace["clients"]["juniper"], "query": "steel"}).status_code in DENIED
    assert client.get("/api/chat/history", headers=headers(other_token),
                      params={"firm_id": firm_id, "client_id": workspace["clients"]["juniper"]}).status_code in DENIED


def test_unassigned_accountant_cannot_access_client(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    response = client.post(f"/api/firms/{firm_id}/members", headers=headers(token), json={
        "email": "isolation.unassigned@example.test", "password": "DemoPass123!",
        "full_name": "Unassigned", "role": "accountant",
    })
    assert response.status_code == 201
    login = client.post("/api/auth/login", json={
        "email": "isolation.unassigned@example.test", "password": "DemoPass123!"}).json()
    unassigned = login["token"]
    meridian = workspace["clients"]["meridian"]
    doc_id = workspace["docs"]["distributor"]["id"]

    assert client.get("/api/documents", headers=headers(unassigned),
                      params={"firm_id": firm_id, "client_id": meridian}).status_code in DENIED
    assert client.get(f"/api/documents/{doc_id}", headers=headers(unassigned)).status_code in DENIED
    assert client.post("/api/search", headers=headers(unassigned), json={
        "firm_id": firm_id, "client_id": meridian, "query": "steel"}).status_code in DENIED
    assert client.post("/api/chat", headers=headers(unassigned), json={
        "firm_id": firm_id, "client_id": meridian, "query": "steel"}).status_code in DENIED


def test_client_user_is_limited_to_own_workspace(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    client_id = create_client(client, token, firm_id, "Isolation Client One")
    other_client_id = create_client(client, token, firm_id, "Isolation Client Two")
    client.post(f"/api/clients/{client_id}/assignments", params={"firm_id": firm_id},
                headers=headers(token), json={
                    "email": "isolation.client@example.test", "password": "DemoPass123!",
                    "role": "client", "full_name": "Client User"})
    me = client.post("/api/auth/login", json={
        "email": "isolation.client@example.test", "password": "DemoPass123!"}).json()
    user_token = me["token"]
    assert client.get("/api/clients", headers=headers(user_token),
                      params={"firm_id": firm_id}).status_code == 200
    assert client.get("/api/clients", headers=headers(user_token),
                      params={"firm_id": firm_id}).json()[0]["id"] == client_id
    assert client.post("/api/clients", headers=headers(user_token), params={"firm_id": firm_id},
                       json={"firm_id": firm_id, "name": "Should Fail"}).status_code in DENIED
    assert client.get("/api/documents", headers=headers(user_token),
                      params={"firm_id": firm_id, "client_id": other_client_id}).status_code in DENIED


def test_chat_history_does_not_follow_client_switch(client, workspace):
    token, firm_id = workspace["token"], workspace["firm_id"]
    cedar, juniper = workspace["clients"]["cedar"], workspace["clients"]["juniper"]
    client.post("/api/chat", headers=headers(token), json={
        "firm_id": firm_id, "client_id": cedar, "query": "temperature-controlled claim deadline"})
    cedar_history = client.get("/api/chat/history", headers=headers(token),
                               params={"firm_id": firm_id, "client_id": cedar}).json()
    juniper_history = client.get("/api/chat/history", headers=headers(token),
                                 params={"firm_id": firm_id, "client_id": juniper}).json()
    assert len(cedar_history) >= 1
    assert juniper_history == []
    switched = client.post("/api/auth/active-context", headers=headers(token),
                           json={"firm_id": firm_id, "client_id": juniper}).json()
    assert switched["active_client_id"] == juniper
    assert client.get("/api/chat/history", headers=headers(token),
                      params={"firm_id": firm_id, "client_id": juniper}).json() == []

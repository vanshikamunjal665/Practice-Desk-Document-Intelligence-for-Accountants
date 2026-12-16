"""Streamlit frontend for Practice Desk.

Run with:  streamlit run app/frontend/app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import requests
import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from app.frontend.api import ApiClient, ApiError, configured_api_url  # noqa: E402
except ModuleNotFoundError:
    from api import ApiClient, ApiError, configured_api_url  # type: ignore[no-redef]  # noqa: E402

st.set_page_config(page_title="Practice Desk", page_icon="📂", layout="wide")

PAGES = [
    "Dashboard",
    "Firm Management",
    "Client Workspaces",
    "Document Upload",
    "Document Processing Status",
    "Document Explorer",
    "Extracted Data Viewer",
    "Document Chat / Search",
    "Evaluation Results",
]


def api() -> ApiClient:
    return ApiClient(token=st.session_state.get("token"))


def call(method: str, path: str, **kwargs):
    try:
        return api().request(method, path, **kwargs)
    except ApiError as exc:
        st.error(f"API error ({exc.status_code or 'network'}): {exc}")
        return None


def fetch_bytes(path: str) -> bytes | None:
    try:
        response = requests.get(
            api().raw_url(path),
            headers={"X-Session-Token": st.session_state.get("token", "")},
            timeout=120,
        )
        response.raise_for_status()
        return response.content
    except requests.RequestException as exc:
        st.error(f"Could not fetch {path}: {exc}")
        return None


def require_context():
    me = st.session_state.get("me", {})
    if not me.get("active_firm_id"):
        st.warning("Create or select a firm first.")
        st.stop()
    return me


def active_firm_name(me: dict) -> str:
    return next((f["name"] for f in me.get("firms", []) if f["id"] == me.get("active_firm_id")), "—")


def active_client_name(me: dict) -> str:
    return next((c["name"] for c in me.get("clients", []) if c["id"] == me.get("active_client_id")), "All clients")


# ---------------------------------------------------------------------------
# Login / Register
# ---------------------------------------------------------------------------
def login_page() -> None:
    st.title("Practice Desk")
    st.caption("Document intelligence for accounting practices")
    st.info(f"Backend: {configured_api_url()}  •  Set PRACTICE_DESK_API_URL or Streamlit secret `api_url` to change it.")
    tab_login, tab_register = st.tabs(["Login", "Register a practice"])
    with tab_login:
        with st.form("login_form"):
            email = st.text_input("Email", key="login_email")
            password = st.text_input("Password", type="password", key="login_password")
            if st.form_submit_button("Log in"):
                result = call("POST", "/api/auth/login", json={"email": email, "password": password})
                if result:
                    st.session_state["token"] = result["token"]
                    st.session_state["me"] = {k: v for k, v in result.items() if k != "token"}
                    st.success("Logged in")
                    st.rerun()
    with tab_register:
        with st.form("register_form"):
            name = st.text_input("Full name")
            firm = st.text_input("Practice / firm name")
            email = st.text_input("Email", key="register_email")
            password = st.text_input("Password (8+ characters)", type="password", key="register_password")
            if st.form_submit_button("Create account"):
                result = call("POST", "/api/auth/register", json={
                    "full_name": name, "firm_name": firm, "email": email, "password": password,
                })
                if result:
                    st.session_state["token"] = result["token"]
                    st.session_state["me"] = {k: v for k, v in result.items() if k != "token"}
                    st.success("Practice created")
                    st.rerun()
    with st.expander("Demo credentials"):
        st.markdown(
            "Run `python -m app.backend.seed` first. Password for all demo users: `DemoPass123!`\n\n"
            "| Email | Role |\n|---|---|\n"
            "| owner@atlas.demo | Firm A owner |\n"
            "| accountant@atlas.demo | Assigned to Juniper + Cedar only |\n"
            "| unassigned@atlas.demo | Firm A member with no client assignment |\n"
            "| client.juniper@atlas.demo | Client user (Juniper only) |\n"
            "| owner@summit.demo | Firm B owner |"
        )


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
def dashboard_page(me: dict) -> None:
    st.title("Dashboard")
    firm_id, client_id = me["active_firm_id"], me.get("active_client_id")
    st.markdown(f"**Firm:** {active_firm_name(me)} &nbsp;&nbsp; **Client:** {active_client_name(me)}")
    health = call("GET", "/api/health")
    if health:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("API", health["status"])
        c2.metric("OCR available", "yes" if health["ocr_available"] else "no")
        c3.metric("Queue depth", health["queue_depth"])
        c4.metric("Worker idle", "yes" if health["worker_idle"] else "no")
    if client_id:
        docs = call("GET", "/api/documents", params={"firm_id": firm_id, "client_id": client_id}) or []
        st.metric("Documents in workspace", len(docs))
        if docs:
            counts = pd.Series([d["status"] for d in docs]).value_counts().rename_axis("status").reset_index(name="count")
            st.bar_chart(counts.set_index("status"))
    else:
        st.info("Select a client workspace in the sidebar to see document counts.")
    st.markdown("""
    **Suggested flow:** create a client → upload fixtures → watch status → inspect extraction →
    ask evidence questions → export JSON.
    """)


def firm_page(me: dict) -> None:
    st.title("Firm Management")
    firm_id = me["active_firm_id"]
    firms = me.get("firms", [])
    if firms:
        st.dataframe(pd.DataFrame(firms), use_container_width=True)
    with st.expander("Create another firm"):
        name = st.text_input("Firm name", key="new_firm_name")
        if st.button("Create firm") and name:
            result = call("POST", "/api/firms", json={"name": name})
            if result:
                st.success(f"Created firm #{result['id']}")
                st.session_state["me"] = call("GET", "/api/auth/me")
                st.rerun()
    if me.get("firm_role") not in ("owner", "admin"):
        st.info("Only owners/admins can add members.")
        return
    st.subheader("Members")
    members = call("GET", f"/api/firms/{firm_id}/members") or []
    if members:
        st.dataframe(pd.DataFrame(members), use_container_width=True)
    with st.form("add_member"):
        st.write("Add a member (new users get the password you set here)")
        email = st.text_input("Email")
        full_name = st.text_input("Full name")
        password = st.text_input("Temporary password", type="password")
        role = st.selectbox("Firm role", ["accountant", "admin", "client", "owner"])
        if st.form_submit_button("Add member"):
            result = call("POST", f"/api/firms/{firm_id}/members", json={
                "email": email, "full_name": full_name, "password": password, "role": role,
            })
            if result:
                st.success("Member added")
                st.rerun()


def client_page(me: dict) -> None:
    st.title("Client Workspaces")
    firm_id = me["active_firm_id"]
    clients = me.get("clients", [])
    if clients:
        st.dataframe(pd.DataFrame(clients), use_container_width=True)
    if me.get("firm_role") in ("owner", "admin"):
        with st.expander("Create a client workspace"):
            name = st.text_input("Client name", key="new_client_name")
            description = st.text_input("Description")
            if st.button("Create client") and name:
                result = call("POST", "/api/clients", json={
                    "firm_id": firm_id, "name": name, "description": description,
                })
                if result:
                    st.success("Client created")
                    st.session_state["me"] = call("GET", "/api/auth/me")
                    st.rerun()
        if clients:
            st.subheader("Assign a user to a client")
            selected = st.selectbox("Client", clients, format_func=lambda c: c["name"])
            with st.form("assign_form"):
                email = st.text_input("User email")
                role = st.selectbox("Assignment role", ["accountant", "client", "admin"])
                password = st.text_input("Password for new user (optional)", type="password")
                if st.form_submit_button("Assign"):
                    payload = {"email": email, "role": role}
                    if password:
                        payload["password"] = password
                    result = call("POST", f"/api/clients/{selected['id']}/assignments",
                                  params={"firm_id": firm_id}, json=payload)
                    if result:
                        st.success("Assignment saved")
    else:
        st.info("Only owners/admins can create clients and assign users.")


def upload_page(me: dict) -> None:
    st.title("Document Upload")
    firm_id, client_id = me["active_firm_id"], me.get("active_client_id")
    if not client_id:
        st.warning("Select a client workspace first.")
        return
    st.caption(f"Uploading into {active_firm_name(me)} / {active_client_name(me)}")
    # A workspace-specific key prevents Streamlit from carrying the browser's
    # file selection into a different firm/client after a sidebar switch.
    workspace_key = f"{firm_id}:{client_id}"
    files = st.file_uploader(
        "PDF, PNG or JPEG (max 25 MB each, 50 PDFs per workspace)",
        type=["pdf", "png", "jpg", "jpeg"], accept_multiple_files=True,
        key=f"upload_files_{workspace_key}",
    )
    if files and st.button("Upload and queue processing", key=f"upload_submit_{workspace_key}"):
        payload = [("files", (f.name, f.getvalue(), f.type or "application/octet-stream")) for f in files]
        result = call("POST", "/api/documents/upload",
                      data={"firm_id": firm_id, "client_id": client_id}, files=payload)
        if result:
            st.success(f"Queued {len(result['documents'])} file(s). Extraction runs in the background.")
            st.dataframe(pd.DataFrame(result["documents"]), use_container_width=True)


def status_page(me: dict) -> None:
    st.title("Document Processing Status")
    firm_id, client_id = me["active_firm_id"], me.get("active_client_id")
    if not client_id:
        st.warning("Select a client workspace first.")
        return
    docs = call("GET", "/api/documents", params={"firm_id": firm_id, "client_id": client_id}) or []
    if not docs:
        st.info("No documents yet.")
        return
    view = [{
        "ID": d["id"], "Name": d["original_name"], "Uploaded": d["uploaded_at"],
        "Status": d["status"], "Extraction": d["extraction_status"],
        "Indexing": d["indexing_status"], "Error": d.get("error") or "",
    } for d in docs]
    st.dataframe(pd.DataFrame(view), use_container_width=True)
    for doc in docs:
        if doc["status"] == "failed":
            if st.button(f"Retry #{doc['id']} ({doc['original_name']})"):
                if call("POST", f"/api/documents/{doc['id']}/retry"):
                    st.success("Retry queued")
                    st.rerun()
    if st.button("Refresh"):
        st.rerun()


def doc_selector(me: dict, ready_only: bool = False):
    docs = call("GET", "/api/documents", params={
        "firm_id": me["active_firm_id"], "client_id": me.get("active_client_id"),
    }) or []
    if ready_only:
        docs = [d for d in docs if d["status"] == "ready"]
    if not docs:
        st.info("No documents available in this workspace.")
        return None, []
    doc = st.selectbox("Document", docs, format_func=lambda d: f"#{d['id']} · {d['original_name']} · {d['status']}")
    return doc, docs


def explorer_page(me: dict) -> None:
    st.title("Document Explorer")
    doc, docs = doc_selector(me)
    if not doc:
        return
    data = fetch_bytes(f"/api/documents/{doc['id']}/file")
    if data:
        st.download_button("Download original", data=data, file_name=doc["original_name"])
    page_no = st.number_input("Page to view", min_value=1, max_value=50, value=1)
    image = fetch_bytes(f"/api/documents/{doc['id']}/page-image?page={page_no}")
    if image:
        st.image(image, caption=f"Page {page_no}", use_container_width=True)
    pages = call("GET", f"/api/documents/{doc['id']}/pages") or []
    for page in pages:
        with st.expander(f"Page {page['page_number']} · {page['source_type']}"):
            st.text(page["text"][:6000] or "(no text)")
            if page.get("warnings"):
                st.json(page["warnings"])


def extracted_page(me: dict) -> None:
    st.title("Extracted Data Viewer")
    doc, docs = doc_selector(me)
    if not doc:
        return
    data = call("GET", f"/api/documents/{doc['id']}/extracted")
    if not data:
        return
    export = fetch_bytes(f"/api/exports/documents/{doc['id']}")
    if export:
        st.download_button("Download JSON export", data=export,
                           file_name=f"document_{doc['id']}.json", mime="application/json")
    st.subheader("Invoice fields")
    fields = {f["name"]: f["value"] for f in data["invoice_fields"]}
    col1, col2 = st.columns(2)
    for idx, (key, value) in enumerate(fields.items()):
        # Include the document id in widget identity. Otherwise Streamlit
        # reuses the old text_input state when only the selected document
        # changes, making the viewer display fields from the prior document.
        (col1 if idx % 2 == 0 else col2).text_input(
            key, value if value is not None else "—",
            key=f"f_{doc['id']}_{key}", disabled=True,
        )
    st.subheader("Line items")
    if data["line_items"]:
        st.dataframe(pd.DataFrame(data["line_items"]).drop(columns=["source_ref"], errors="ignore"), use_container_width=True)
    st.subheader("Tables")
    for table in data["tables"][:12]:
        headers = list(table["headers"] or [])
        rows = [list(row) for row in (table["rows"] or [])]
        width = max([len(headers)] + [len(row) for row in rows] + [1])
        headers = (headers + [f"column_{i + 1}" for i in range(len(headers), width)])[:width]
        rows = [(row + [""] * width)[:width] for row in rows]
        with st.expander(f"Page {table['page_number']} · {headers}"):
            st.dataframe(pd.DataFrame(rows, columns=headers), use_container_width=True)
    st.subheader("Warnings")
    if data["warnings"]:
        st.dataframe(pd.DataFrame(data["warnings"]).drop(columns=["source_ref"], errors="ignore"), use_container_width=True)
    else:
        st.success("No warnings")


def chat_page(me: dict) -> None:
    st.title("Document Chat / Search")
    firm_id, client_id = me["active_firm_id"], me.get("active_client_id")
    if not client_id:
        st.warning("Select a client workspace first.")
        return
    docs = call("GET", "/api/documents", params={
        "firm_id": firm_id, "client_id": client_id,
    }) or []
    docs = [doc for doc in docs if doc["status"] == "ready"]
    if not docs:
        st.info("No ready documents available in this workspace.")
        return
    scope = st.radio(
        "Search scope",
        ["All ready documents", "One document"],
        horizontal=True,
    )
    doc_id = None
    if scope == "One document":
        chosen = st.selectbox(
            "Search within",
            docs,
            format_func=lambda d: f"#{d['id']} {d['original_name']}",
        )
        doc_id = chosen["id"]
    question = st.text_input("Question", placeholder="Who supplied the steel, and who manufactured it?")
    if st.button("Ask") and question:
        result = call("POST", "/api/chat", json={
            "firm_id": firm_id, "client_id": client_id, "query": question,
            "document_id": doc_id, "top_k": 5,
        })
        if result:
            badge = "cached" if result.get("cache_hit") else "fresh search"
            st.markdown(f"**Answer** · _{badge}_ · index v{result.get('index_version')}")
            st.write(result["answer"])
            for conflict in result.get("conflicts", []):
                st.warning(conflict["message"])
                for item in conflict.get("evidence", []):
                    citation = item["citation"]
                    st.info(f"{citation['label']}: {item['snippet']}")
            st.subheader("Evidence")
            for evidence in result.get("evidence", []):
                citation = evidence["citation"]
                with st.expander(f"{citation['label']} · {citation['section']} · score {evidence['score']}"):
                    st.write(evidence["snippet"])
                    st.caption("Surrounding context")
                    st.text(evidence["context"][:3000])
                    bbox = ",".join(str(v) for v in citation.get("bbox", []))
                    image = fetch_bytes(
                        f"/api/documents/{citation['document_id']}/page-image?page={citation['page']}"
                        + (f"&bbox={bbox}" if bbox else "")
                    )
                    if image:
                        st.image(image, caption=f"Highlighted evidence · {citation['label']}")
    st.subheader("History for this client")
    history = call("GET", "/api/chat/history", params={"firm_id": firm_id, "client_id": client_id}) or []
    for item in history[:15]:
        st.markdown(f"**Q:** {item['question']}  \n**A:** {item['answer'].get('answer', '')}  \n_{'cached' if item['cache_hit'] else 'fresh'}_")
    if history and st.button("Clear this client's chat history"):
        if call("DELETE", "/api/chat/history", params={"firm_id": firm_id, "client_id": client_id}):
            st.rerun()


def evaluation_page(me: dict) -> None:
    st.title("Evaluation Results")
    path = ROOT / "evaluation" / "RESULTS.md"
    if path.exists():
        st.markdown(path.read_text(encoding="utf-8"))
    else:
        st.info("Run `python scripts/evaluate.py` to generate the evaluation report.")


# ---------------------------------------------------------------------------
# Shell
# ---------------------------------------------------------------------------
def main() -> None:
    if "token" not in st.session_state:
        st.session_state["token"] = None
    if not st.session_state["token"]:
        login_page()
        return

    if "me" not in st.session_state:
        st.session_state["me"] = call("GET", "/api/auth/me") or {}

    me = st.session_state["me"]
    with st.sidebar:
        st.header("Practice Desk")
        st.markdown(f"**Firm:** {active_firm_name(me)}")
        st.markdown(f"**Client:** {active_client_name(me)}")
        st.caption(me.get("firm_role") or "member")
        page = st.selectbox("Navigate", PAGES)

        firms = me.get("firms", [])
        if firms:
            firm_choice = st.selectbox("Switch firm", firms, format_func=lambda f: f["name"])
            if firm_choice["id"] != me.get("active_firm_id"):
                updated = call("POST", "/api/auth/active-context",
                               json={"firm_id": firm_choice["id"], "client_id": None})
                if updated:
                    st.session_state["me"] = updated
                    st.rerun()
        clients = me.get("clients", [])
        if clients:
            choices = [{"id": None, "name": "All clients"}] + clients
            client_choice = st.selectbox("Switch client", choices, format_func=lambda c: c["name"])
            if client_choice["id"] != me.get("active_client_id"):
                updated = call("POST", "/api/auth/active-context",
                               json={"firm_id": me["active_firm_id"], "client_id": client_choice["id"]})
                if updated:
                    st.session_state["me"] = updated
                    st.rerun()
        if st.button("Log out"):
            try:
                api().logout()
            except ApiError:
                pass
            st.session_state["token"] = None
            st.session_state["me"] = {}
            st.rerun()

    handlers = {
        "Dashboard": dashboard_page,
        "Firm Management": firm_page,
        "Client Workspaces": client_page,
        "Document Upload": upload_page,
        "Document Processing Status": status_page,
        "Document Explorer": explorer_page,
        "Extracted Data Viewer": extracted_page,
        "Document Chat / Search": chat_page,
        "Evaluation Results": evaluation_page,
    }
    handlers[page](me)


if __name__ == "__main__":
    main()

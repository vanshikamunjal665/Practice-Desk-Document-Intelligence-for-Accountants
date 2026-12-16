"""Idempotent demo seeding: two firms, memberships, clients and fixture uploads.

Usage:
    python -m app.backend.seed              # users, firms, clients only
    python -m app.backend.seed --documents   # also enqueue all demo fixtures
"""
from __future__ import annotations

import argparse
from pathlib import Path

from . import auth, config, db
from .services import storage
from .services.worker import worker

DEMO_PASSWORD = "DemoPass123!"

FIRM_A = "Atlas Advisory"
FIRM_B = "Summit Bookkeeping"

# Fixture folders map to fictional client workspaces by their supplied names.
FIXTURE_MAP = {
    "01_Juniper_Transit": "Juniper Transit",
    "02_Meridian_Venue_Works": "Meridian Venue Works",
    "03_Cedar_Fulfilment": "Cedar Fulfilment",
    "04_OCR_And_Recovery": None,  # test client, created below
}


def _ensure_user(conn, email: str, name: str) -> int:
    row = conn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    if row:
        return int(row["id"])
    return int(
        conn.execute(
            "INSERT INTO users(email,password_hash,full_name) VALUES (?,?,?)",
            (email.lower(), auth.hash_password(DEMO_PASSWORD), name),
        ).lastrowid
    )


def _ensure_firm(conn, name: str, owner_id: int) -> int:
    row = conn.execute("SELECT id FROM firms WHERE name=?", (name,)).fetchone()
    if row:
        firm_id = int(row["id"])
    else:
        firm_id = int(
            conn.execute("INSERT INTO firms(name,created_by) VALUES (?,?)", (name, owner_id)).lastrowid
        )
    conn.execute(
        "INSERT OR IGNORE INTO memberships(firm_id,user_id,role) VALUES (?,?,'owner')",
        (firm_id, owner_id),
    )
    return firm_id


def _ensure_client(conn, firm_id: int, name: str, description: str = "") -> int:
    row = conn.execute("SELECT id FROM clients WHERE firm_id=? AND name=?", (firm_id, name)).fetchone()
    if row:
        return int(row["id"])
    client_id = int(
        conn.execute(
            "INSERT INTO clients(firm_id,name,description) VALUES (?,?,?)",
            (firm_id, name, description),
        ).lastrowid
    )
    conn.execute(
        "INSERT OR IGNORE INTO index_versions(firm_id,client_id,version) VALUES (?,?,1)",
        (firm_id, client_id),
    )
    return client_id


def _ensure_membership(conn, firm_id: int, user_id: int, role: str) -> None:
    conn.execute(
        """INSERT INTO memberships(firm_id,user_id,role) VALUES (?,?,?)
           ON CONFLICT(firm_id,user_id) DO UPDATE SET role=excluded.role""",
        (firm_id, user_id, role),
    )


def _ensure_assignment(conn, client_id: int, user_id: int, role: str) -> None:
    conn.execute(
        """INSERT INTO client_assignments(client_id,user_id,role) VALUES (?,?,?)
           ON CONFLICT(client_id,user_id) DO UPDATE SET role=excluded.role""",
        (client_id, user_id, role),
    )


def _add_document(conn, firm_id: int, client_id: int, user_id: int, path: Path) -> int:
    data = path.read_bytes()
    digest = storage.sha256_bytes(data)
    row = conn.execute(
        "SELECT id FROM documents WHERE firm_id=? AND client_id=? AND sha256=?",
        (firm_id, client_id, digest),
    ).fetchone()
    if row:
        return int(row["id"])
    ext = path.suffix.lower()
    cursor = conn.execute(
        """INSERT INTO documents(firm_id,client_id,uploader_id,original_name,sha256,file_size,
           content_type,storage_path,status,extraction_status,indexing_status,max_attempts)
           VALUES (?,?,?,?,?,?,?,?,'queued','queued','queued',?)""",
        (
            firm_id,
            client_id,
            user_id,
            path.name,
            digest,
            len(data),
            "application/pdf" if ext == ".pdf" else "image/png" if ext == ".png" else "image/jpeg",
            "pending",
            config.MAX_ATTEMPTS,
        ),
    )
    doc_id = int(cursor.lastrowid)
    stored = storage.upload_path(firm_id, client_id, doc_id, ext)
    stored.write_bytes(data)
    conn.execute("UPDATE documents SET storage_path=? WHERE id=?", (str(stored), doc_id))
    conn.execute("INSERT INTO jobs(document_id,status) VALUES (?,'queued')", (doc_id,))
    return doc_id


def seed(with_documents: bool = False) -> dict:
    db.init_db()
    result: dict = {}
    with db.db_scope() as conn:
        owner = _ensure_user(conn, "owner@atlas.demo", "Avery Owner")
        admin = _ensure_user(conn, "admin@atlas.demo", "Riley Admin")
        accountant = _ensure_user(conn, "accountant@atlas.demo", "Sam Accountant")
        outsider = _ensure_user(conn, "unassigned@atlas.demo", "Una Assigned")
        jc = _ensure_user(conn, "client.juniper@atlas.demo", "Juniper Client")
        mc = _ensure_user(conn, "client.meridian@atlas.demo", "Meridian Client")
        cc = _ensure_user(conn, "client.cedar@atlas.demo", "Cedar Client")

        firm_a = _ensure_firm(conn, FIRM_A, owner)
        _ensure_membership(conn, firm_a, admin, "admin")
        _ensure_membership(conn, firm_a, accountant, "accountant")
        _ensure_membership(conn, firm_a, outsider, "accountant")
        _ensure_membership(conn, firm_a, jc, "client")
        _ensure_membership(conn, firm_a, mc, "client")
        _ensure_membership(conn, firm_a, cc, "client")

        juniper = _ensure_client(conn, firm_a, "Juniper Transit", "Steel, timber and footwear paperwork")
        meridian = _ensure_client(conn, firm_a, "Meridian Venue Works", "Distributor, credit notes and GST register")
        cedar = _ensure_client(conn, firm_a, "Cedar Fulfilment", "Cold-chain agreement and incident notices")
        recovery = _ensure_client(conn, firm_a, "OCR and Recovery", "Scans, rotated images and failure fixture")
        # The unassigned accountant is deliberately NOT assigned to Meridian.
        _ensure_assignment(conn, juniper, accountant, "accountant")
        _ensure_assignment(conn, cedar, accountant, "accountant")
        _ensure_assignment(conn, juniper, jc, "client")
        _ensure_assignment(conn, meridian, mc, "client")
        _ensure_assignment(conn, cedar, cc, "client")
        _ensure_assignment(conn, recovery, owner, "admin")

        other_owner = _ensure_user(conn, "owner@summit.demo", "Blake Otherfirm")
        other_accountant = _ensure_user(conn, "accountant@summit.demo", "Casey Other")
        firm_b = _ensure_firm(conn, FIRM_B, other_owner)
        _ensure_membership(conn, firm_b, other_accountant, "accountant")
        other_client = _ensure_client(conn, firm_b, "Orchard Studio", "Second independent tenant")
        _ensure_assignment(conn, other_client, other_accountant, "accountant")

        result = {
            "firm_a": firm_a,
            "firm_b": firm_b,
            "clients": {
                "juniper": juniper,
                "meridian": meridian,
                "cedar": cedar,
                "recovery": recovery,
                "orchard": other_client,
            },
            "users": [owner["id"] if isinstance(owner, dict) else owner],
        }

        if with_documents:
            fixtures_root = config.PROJECT_ROOT / "demo_data" / "UBI_SDE_Dense_Demo_Fixtures"
            client_by_folder = {
                "01_Juniper_Transit": juniper,
                "02_Meridian_Venue_Works": meridian,
                "03_Cedar_Fulfilment": cedar,
                "04_OCR_And_Recovery": recovery,
            }
            for folder, client_id in client_by_folder.items():
                for path in sorted((fixtures_root / folder).iterdir()):
                    if path.suffix.lower() in config.ALLOWED_EXTENSIONS and path.is_file():
                        doc_id = _add_document(conn, firm_a, client_id, owner, path)
                        worker.enqueue(doc_id)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Practice Desk demo data")
    parser.add_argument("--documents", action="store_true", help="Also enqueue demo fixtures")
    args = parser.parse_args()
    summary = seed(with_documents=args.documents)
    print("Seed complete:", summary)
    print("Demo password for all demo users:", DEMO_PASSWORD)


if __name__ == "__main__":
    main()

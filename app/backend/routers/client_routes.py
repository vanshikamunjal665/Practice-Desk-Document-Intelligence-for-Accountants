"""Client workspaces and accountant/client assignments."""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from .. import auth, db, security
from ..schemas import AssignmentCreate, ClientCreate

router = APIRouter(prefix="/api/clients", tags=["clients"])


@router.post("", status_code=status.HTTP_201_CREATED)
def create_client(
    payload: ClientCreate,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_admin(conn, int(user["id"]), payload.firm_id)
    name = payload.name.strip()
    if conn.execute("SELECT 1 FROM clients WHERE firm_id=? AND name=?", (payload.firm_id, name)).fetchone():
        raise HTTPException(status_code=400, detail="Client workspace already exists")
    with db.write_lock:
        client_id = int(
            conn.execute(
                "INSERT INTO clients(firm_id,name,description) VALUES (?,?,?)",
                (payload.firm_id, name, payload.description.strip()),
            ).lastrowid
        )
        conn.execute(
            "INSERT OR IGNORE INTO index_versions(firm_id,client_id,version) VALUES (?,?,1)",
            (payload.firm_id, client_id),
        )
        conn.commit()
    return {"id": client_id, "firm_id": payload.firm_id, "name": name}


@router.get("")
def list_clients(
    firm_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_firm_access(conn, int(user["id"]), firm_id)
    ids = security.accessible_client_ids(conn, int(user["id"]), firm_id)
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT * FROM clients WHERE id IN ({placeholders}) ORDER BY id", ids
    ).fetchall()
    return [dict(row) for row in rows]


@router.get("/{client_id}")
def get_client(
    client_id: int,
    firm_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_client_access(conn, int(user["id"]), firm_id, client_id)
    row = conn.execute(
        "SELECT * FROM clients WHERE id=? AND firm_id=?", (client_id, firm_id)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Client not found")
    return dict(row)


@router.get("/{client_id}/assignments")
def list_assignments(
    client_id: int,
    firm_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_admin(conn, int(user["id"]), firm_id)
    rows = conn.execute(
        """SELECT a.id, a.role, u.id AS user_id, u.email, u.full_name
           FROM client_assignments a JOIN users u ON u.id=a.user_id
           WHERE a.client_id=? AND ?=(SELECT firm_id FROM clients WHERE id=?)""",
        (client_id, firm_id, client_id),
    ).fetchall()
    return [dict(row) for row in rows]


@router.post("/{client_id}/assignments", status_code=status.HTTP_201_CREATED)
def assign_user(
    client_id: int,
    payload: AssignmentCreate,
    firm_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_admin(conn, int(user["id"]), firm_id)
    row = conn.execute("SELECT firm_id FROM clients WHERE id=?", (client_id,)).fetchone()
    if row is None or int(row["firm_id"]) != firm_id:
        raise HTTPException(status_code=404, detail="Client not found in this firm")
    email = payload.email.strip().lower()
    existing = conn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    with db.write_lock:
        if existing:
            user_id = int(existing["id"])
        else:
            if not payload.password:
                raise HTTPException(status_code=400, detail="password is required for a new user")
            user_id = int(
                conn.execute(
                    "INSERT INTO users(email,password_hash,full_name) VALUES (?,?,?)",
                    (email, auth.hash_password(payload.password), (payload.full_name or email).strip()),
                ).lastrowid
            )
        if payload.role not in ("accountant", "client", "admin"):
            raise HTTPException(status_code=400, detail="Invalid assignment role")
        conn.execute(
            """INSERT INTO client_assignments(client_id,user_id,role) VALUES (?,?,?)
               ON CONFLICT(client_id,user_id) DO UPDATE SET role=excluded.role""",
            (client_id, user_id, payload.role),
        )
        # A client assignment also implies firm membership. INSERT OR IGNORE
        # preserves an existing (possibly higher) firm role such as owner.
        conn.execute(
            """INSERT OR IGNORE INTO memberships(firm_id,user_id,role) VALUES (?,?,?)""",
            (firm_id, user_id, payload.role),
        )
        conn.commit()
    return {"client_id": client_id, "user_id": user_id, "email": email, "role": payload.role}

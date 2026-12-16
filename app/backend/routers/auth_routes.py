"""Authentication and active-context endpoints."""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from .. import auth, db, security
from ..schemas import ActiveContext, LoginRequest, RegisterRequest

router = APIRouter(prefix="/api/auth", tags=["auth"])


def firm_list(conn: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT f.id, f.name, m.role FROM firms f
           JOIN memberships m ON m.firm_id = f.id
           WHERE m.user_id = ? ORDER BY f.id""",
        (user_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def client_list(conn: sqlite3.Connection, user_id: int, firm_id: int) -> list[dict[str, Any]]:
    ids = security.accessible_client_ids(conn, user_id, firm_id)
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT id, firm_id, name, description FROM clients WHERE id IN ({placeholders}) ORDER BY id",
        ids,
    ).fetchall()
    return [dict(row) for row in rows]


def me_payload(conn: sqlite3.Connection, user: dict[str, Any]) -> dict[str, Any]:
    firms = firm_list(conn, int(user["id"]))
    active_firm = int(user["active_firm_id"]) if user.get("active_firm_id") else None
    if active_firm and not any(f["id"] == active_firm for f in firms):
        active_firm = firms[0]["id"] if firms else None
    clients = client_list(conn, int(user["id"]), active_firm) if active_firm else []
    active_client = int(user["active_client_id"]) if user.get("active_client_id") else None
    if active_client and not any(c["id"] == active_client for c in clients):
        active_client = None
    return {
        "user": {
            "id": user["id"],
            "email": user["email"],
            "full_name": user["full_name"],
        },
        "firms": firms,
        "clients": clients,
        "active_firm_id": active_firm,
        "active_client_id": active_client,
        "firm_role": next((f["role"] for f in firms if f["id"] == active_firm), None),
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, conn: sqlite3.Connection = Depends(db.db_session)):
    email = payload.email.strip().lower()
    if conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
        raise HTTPException(status_code=400, detail="Email already registered")
    with db.write_lock:
        cursor = conn.execute(
            "INSERT INTO users(email,password_hash,full_name) VALUES (?,?,?)",
            (email, auth.hash_password(payload.password), payload.full_name.strip()),
        )
        user_id = int(cursor.lastrowid)
        firm_id = int(
            conn.execute(
                "INSERT INTO firms(name,created_by) VALUES (?,?)",
                (payload.firm_name.strip(), user_id),
            ).lastrowid
        )
        conn.execute(
            "INSERT INTO memberships(firm_id,user_id,role) VALUES (?,?,'owner')",
            (firm_id, user_id),
        )
        token = auth.create_session(conn, user_id)
        conn.execute("UPDATE sessions SET active_firm_id=? WHERE token=?", (firm_id, token))
        conn.commit()
    user = dict(conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())
    return {"token": token, **me_payload(conn, {**user, "active_firm_id": firm_id, "active_client_id": None})}


@router.post("/login")
def login(payload: LoginRequest, conn: sqlite3.Connection = Depends(db.db_session)):
    row = conn.execute(
        "SELECT * FROM users WHERE email=?", (payload.email.strip().lower(),)
    ).fetchone()
    if row is None or not auth.verify_password(payload.password, row["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    user = dict(row)
    token = auth.create_session(conn, int(user["id"]))
    firms = firm_list(conn, int(user["id"]))
    if firms:
        with db.write_lock:
            conn.execute(
                "UPDATE sessions SET active_firm_id=? WHERE token=?", (firms[0]["id"], token)
            )
            conn.commit()
    user["active_firm_id"] = firms[0]["id"] if firms else None
    user["active_client_id"] = None
    return {"token": token, **me_payload(conn, user)}


@router.post("/logout")
def logout(
    request: Request,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    auth.destroy_session(conn, user["session_token"])
    return {"message": "Logged out"}


@router.get("/me")
def me(user: dict[str, Any] = Depends(auth.current_user), conn: sqlite3.Connection = Depends(db.db_session)):
    return me_payload(conn, user)


@router.post("/active-context")
def set_active_context(
    payload: ActiveContext,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_firm_access(conn, int(user["id"]), payload.firm_id)
    client_id = payload.client_id
    if client_id is not None:
        security.assert_client_access(conn, int(user["id"]), payload.firm_id, client_id)
    with db.write_lock:
        conn.execute(
            "UPDATE sessions SET active_firm_id=?, active_client_id=? WHERE token=?",
            (payload.firm_id, client_id, user["session_token"]),
        )
        conn.commit()
    updated = {**user, "active_firm_id": payload.firm_id, "active_client_id": client_id}
    return me_payload(conn, updated)

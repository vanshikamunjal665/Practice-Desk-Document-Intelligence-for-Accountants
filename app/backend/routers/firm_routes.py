"""Firm creation, listing and member management."""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from .. import auth, db, security
from ..schemas import FirmCreate, MemberCreate

router = APIRouter(prefix="/api/firms", tags=["firms"])


@router.post("", status_code=status.HTTP_201_CREATED)
def create_firm(
    payload: FirmCreate,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    name = payload.name.strip()
    if conn.execute("SELECT 1 FROM firms WHERE name=? AND created_by=?", (name, user["id"])).fetchone():
        raise HTTPException(status_code=400, detail="A firm with this name already exists")
    with db.write_lock:
        firm_id = int(
            conn.execute(
                "INSERT INTO firms(name,created_by) VALUES (?,?)", (name, user["id"])
            ).lastrowid
        )
        conn.execute(
            "INSERT OR IGNORE INTO memberships(firm_id,user_id,role) VALUES (?,?,'owner')",
            (firm_id, user["id"]),
        )
        conn.execute(
            "INSERT OR IGNORE INTO index_versions(firm_id,client_id,version) VALUES (?,0,1)",
            (firm_id,),
        )
        conn.commit()
    return {"id": firm_id, "name": name, "role": "owner"}


@router.get("")
def list_firms(
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    rows = conn.execute(
        """SELECT f.id, f.name, m.role FROM firms f JOIN memberships m ON m.firm_id=f.id
           WHERE m.user_id=? ORDER BY f.id""",
        (user["id"],),
    ).fetchall()
    return [dict(row) for row in rows]


@router.get("/{firm_id}/members")
def list_members(
    firm_id: int,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_firm_access(conn, int(user["id"]), firm_id)
    rows = conn.execute(
        """SELECT u.id, u.email, u.full_name, m.role FROM memberships m
           JOIN users u ON u.id=m.user_id WHERE m.firm_id=? ORDER BY m.id""",
        (firm_id,),
    ).fetchall()
    return [dict(row) for row in rows]


@router.post("/{firm_id}/members", status_code=status.HTTP_201_CREATED)
def add_member(
    firm_id: int,
    payload: MemberCreate,
    user: dict[str, Any] = Depends(auth.current_user),
    conn: sqlite3.Connection = Depends(db.db_session),
):
    security.assert_admin(conn, int(user["id"]), firm_id)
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
        conn.execute(
            """INSERT INTO memberships(firm_id,user_id,role) VALUES (?,?,?)
               ON CONFLICT(firm_id,user_id) DO UPDATE SET role=excluded.role""",
            (firm_id, user_id, payload.role),
        )
        conn.commit()
    return {"user_id": user_id, "firm_id": firm_id, "role": payload.role, "email": email}

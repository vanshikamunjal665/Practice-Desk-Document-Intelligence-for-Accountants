"""Authentication, password hashing and session helpers."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
from fastapi import Depends, HTTPException, Request, status

from . import config, db


def hash_password(password: str) -> str:
    """Pre-hash with SHA-256 so bcrypt's 72-byte limit can never truncate."""
    digest = hashlib.sha256(password.encode("utf-8")).hexdigest().encode("utf-8")
    return bcrypt.hashpw(digest, bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        digest = hashlib.sha256(password.encode("utf-8")).hexdigest().encode("utf-8")
        return bcrypt.checkpw(digest, password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(hours=config.SESSION_HOURS)).isoformat()
    with db.write_lock:
        conn.execute(
            "INSERT INTO sessions(token, user_id, expires_at) VALUES (?,?,?)",
            (token, user_id, expires),
        )
        conn.commit()
    return token


def destroy_session(conn: sqlite3.Connection, token: str) -> None:
    with db.write_lock:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()


def token_from_request(request: Request) -> str | None:
    header = request.headers.get("X-Session-Token")
    if header:
        return header
    cookie = request.cookies.get("practice_desk_session")
    if cookie:
        return cookie
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def current_user(
    request: Request, conn: sqlite3.Connection = Depends(db.db_session)
) -> dict[str, Any]:
    """FastAPI dependency: resolve the session token into a user row."""
    token = token_from_request(request)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    row = conn.execute(
        """SELECT u.*, s.token AS session_token, s.active_firm_id, s.active_client_id,
                  s.expires_at AS session_expires_at
           FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token = ?""",
        (token,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")
    expiry = datetime.fromisoformat(row["session_expires_at"])
    if expiry.tzinfo is None:  # sessions created by older naive-timestamp builds
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry < datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired")
    return dict(row)


def optional_user(
    request: Request, conn: sqlite3.Connection = Depends(db.db_session)
) -> dict[str, Any] | None:
    """Same as current_user but returns None instead of raising (for register)."""
    try:
        return current_user(request, conn)
    except HTTPException:
        return None

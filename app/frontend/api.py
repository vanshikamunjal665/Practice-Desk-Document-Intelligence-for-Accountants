"""Small HTTP client used by the Streamlit frontend.

The backend URL comes from Streamlit secrets or the PRACTICE_DESK_API_URL
environment variable; no deployment URL is hardcoded.
"""
from __future__ import annotations

import os
from typing import Any

import requests


class ApiError(Exception):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def configured_api_url() -> str:
    try:
        import streamlit as st

        secrets_url = st.secrets.get("api_url") or st.secrets.get("default", {}).get("api_url")
        if secrets_url:
            return str(secrets_url).rstrip("/")
    except Exception:
        pass
    return os.getenv("PRACTICE_DESK_API_URL", "http://localhost:8000").rstrip("/")


class ApiClient:
    def __init__(self, base_url: str | None = None, token: str | None = None, timeout: int = 120):
        self.base_url = (base_url or configured_api_url()).rstrip("/")
        self.token = token
        self.timeout = timeout

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = dict(kwargs.pop("headers", {}))
        if self.token:
            headers["X-Session-Token"] = self.token
        url = f"{self.base_url}{path}"
        try:
            response = requests.request(
                method, url, headers=headers, timeout=self.timeout, **kwargs
            )
        except requests.RequestException as exc:
            raise ApiError(f"Cannot reach the API at {self.base_url}: {exc}") from exc
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise ApiError(str(detail), response.status_code)
        if not response.content:
            return None
        return response.json()

    # Convenience wrappers -------------------------------------------------
    def register(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/auth/register", json=payload)

    def login(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/auth/login", json=payload)

    def logout(self) -> None:
        self.request("POST", "/api/auth/logout")

    def me(self) -> dict[str, Any]:
        return self.request("GET", "/api/auth/me")

    def set_context(self, firm_id: int, client_id: int | None) -> dict[str, Any]:
        return self.request("POST", "/api/auth/active-context", json={"firm_id": firm_id, "client_id": client_id})

    def health(self) -> dict[str, Any]:
        return self.request("GET", "/api/health")

    def raw_url(self, path: str) -> str:
        return f"{self.base_url}{path}"

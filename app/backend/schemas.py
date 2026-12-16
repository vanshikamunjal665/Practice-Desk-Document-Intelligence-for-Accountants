"""Request/response contracts shared by the API and the Streamlit client."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, EmailStr, Field

# EmailStr requires email-validator; use a simple str to keep dependencies small.
EmailText = str


class RegisterRequest(BaseModel):
    email: EmailText
    password: str = Field(min_length=8)
    full_name: str = Field(min_length=1)
    firm_name: str = Field(min_length=1)


class LoginRequest(BaseModel):
    email: EmailText
    password: str


class SessionResponse(BaseModel):
    token: str
    user: dict[str, Any]
    firms: list[dict[str, Any]]
    active_firm_id: int | None = None
    active_client_id: int | None = None


class FirmCreate(BaseModel):
    name: str = Field(min_length=1)


class MemberCreate(BaseModel):
    email: EmailText
    full_name: str | None = None
    password: str | None = Field(default=None, min_length=8)
    role: str = Field(default="accountant", pattern="^(owner|admin|accountant|client)$")


class ClientCreate(BaseModel):
    firm_id: int
    name: str = Field(min_length=1)
    description: str = ""


class AssignmentCreate(BaseModel):
    email: EmailText
    role: str = Field(default="accountant", pattern="^(accountant|client|admin)$")
    full_name: str | None = None
    password: str | None = Field(default=None, min_length=8)


class ActiveContext(BaseModel):
    firm_id: int
    client_id: int | None = None


class SearchRequest(BaseModel):
    firm_id: int
    client_id: int
    query: str = Field(min_length=1)
    document_id: int | None = None
    top_k: int = Field(default=5, ge=1, le=20)


class ChatRequest(SearchRequest):
    pass


class MessageResponse(BaseModel):
    message: str
    data: dict[str, Any] | None = None

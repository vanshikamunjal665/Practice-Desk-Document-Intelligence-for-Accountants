"""Persistent file storage helpers.

Uploaded bytes live under DATA_DIR/uploads and extracted JSON under
DATA_DIR/extracted. Nothing depends on a process-local temporary folder.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .. import config


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def upload_path(firm_id: int, client_id: int, document_id: int, extension: str) -> Path:
    folder = config.UPLOAD_DIR / str(firm_id) / str(client_id)
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{document_id}{extension.lower()}"


def extracted_path(document_id: int) -> Path:
    config.EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
    return config.EXTRACTED_DIR / f"document_{document_id}.json"


def write_extracted_bundle(document_id: int, bundle: dict) -> Path:
    path = extracted_path(document_id)
    path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def read_extracted_bundle(document_id: int) -> dict:
    path = extracted_path(document_id)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}

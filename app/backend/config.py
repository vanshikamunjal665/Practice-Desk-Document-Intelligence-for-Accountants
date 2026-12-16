"""Configuration read from environment variables.

Nothing deployment-specific (host names, credentials) is hardcoded here.
Locally the default data directory is ./data; on Railway the volume is /data.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def _env(name: str, default: str) -> str:
    value = os.getenv(name, "").strip()
    return value if value else default


PROJECT_ROOT = Path(__file__).resolve().parents[2]

IS_PRODUCTION = _env("PRACTICE_DESK_PRODUCTION", "0") == "1" or bool(
    os.getenv("RAILWAY_ENVIRONMENT")
)

_default_data_dir = "/data" if IS_PRODUCTION else str(PROJECT_ROOT / "data")
DATA_DIR = Path(_env("PRACTICE_DESK_DATA_DIR", _default_data_dir)).expanduser().resolve()

# A single SQLite file. Railway users must mount a volume at /data.
DATABASE_PATH = Path(
    _env("PRACTICE_DESK_DB_PATH", str(DATA_DIR / "practice_desk.db"))
).expanduser().resolve()

UPLOAD_DIR = DATA_DIR / "uploads"
EXTRACTED_DIR = DATA_DIR / "extracted"

MAX_FILE_MB = int(_env("PRACTICE_DESK_MAX_FILE_MB", "25"))
MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024
MAX_FILES_PER_UPLOAD = int(_env("PRACTICE_DESK_MAX_FILES_PER_UPLOAD", "50"))
MAX_ATTEMPTS = int(_env("PRACTICE_DESK_MAX_ATTEMPTS", "3"))

OCR_DPI = int(_env("PRACTICE_DESK_OCR_DPI", "200"))
CHUNK_CHARS = int(_env("PRACTICE_DESK_CHUNK_CHARS", "900"))
CHUNK_OVERLAP = int(_env("PRACTICE_DESK_CHUNK_OVERLAP", "120"))
MIN_SCORE = float(_env("PRACTICE_DESK_MIN_SCORE", "0.05"))
CACHE_MAX_ENTRIES = int(_env("PRACTICE_DESK_CACHE_MAX_ENTRIES", "500"))

SESSION_HOURS = int(_env("PRACTICE_DESK_SESSION_HOURS", "24"))

ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
ALLOWED_MIME_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    # Browsers sometimes send a generic type; extension validation still applies.
    "application/octet-stream",
}


def find_tesseract() -> str:
    """Return a usable tesseract executable path (or the plain command name)."""
    configured = os.getenv("TESSERACT_CMD", "").strip()
    if configured:
        return configured
    found = shutil.which("tesseract")
    if found:
        return found
    candidates = [
        Path.home() / "AppData/Local/Tesseract-OCR/tesseract.exe",
        Path("C:/Program Files/Tesseract-OCR/tesseract.exe"),
        Path("C:/Program Files (x86)/Tesseract-OCR/tesseract.exe"),
        Path("/usr/bin/tesseract"),
        Path("/usr/local/bin/tesseract"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return "tesseract"


TESSERACT_CMD = find_tesseract()


def ensure_directories() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

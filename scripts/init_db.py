"""Initialise the SQLite schema (safe to run repeatedly)."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.backend import config, db  # noqa: E402

if __name__ == "__main__":
    db.init_db()
    print(f"Database ready at {config.DATABASE_PATH}")

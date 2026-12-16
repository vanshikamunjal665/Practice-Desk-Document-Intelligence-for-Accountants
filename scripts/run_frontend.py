"""Convenience launcher for the Streamlit frontend."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    subprocess.run(
        [sys.executable, "-m", "streamlit", "run", str(ROOT / "app/frontend/app.py")],
        cwd=str(ROOT),
        check=True,
    )

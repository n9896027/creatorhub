from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def version() -> str:
    resources = Path(getattr(sys, "_MEIPASS", ROOT))
    return (resources / "desktop-version.txt").read_text(encoding="utf-8").strip()

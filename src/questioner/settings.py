"""Where things are. Everything can be overridden with environment variables."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    d = Path(os.environ.get("QUESTIONER_DATA_DIR") or REPO_ROOT / ".questioner_data")
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_db_path() -> Path:
    return data_dir() / "questioner.sqlite3"


def default_covr_dir() -> Path:
    """Covr's checkout (cover letters; reached only through its CLI): a sibling folder by default."""
    return Path(os.environ.get("QUESTIONER_COVR_DIR") or REPO_ROOT.parent / "Covr")


def default_static_dir() -> Path:
    return Path(os.environ.get("QUESTIONER_GUI_STATIC") or REPO_ROOT / "ui" / "dist")

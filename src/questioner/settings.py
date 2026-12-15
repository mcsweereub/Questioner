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


def default_informant_dir() -> Path:
    """The Informant's checkout (company research; reached only through its CLI): a sibling folder by default."""
    return Path(os.environ.get("QUESTIONER_INFORMANT_DIR") or REPO_ROOT.parent / "TheInformant")


def default_transcript_dir() -> Path:
    """Where saved transcripts go unless the user picks a folder: Documents\\Questioner transcripts."""
    env = os.environ.get("QUESTIONER_TRANSCRIPT_DIR")
    if env:
        return Path(env)
    docs = Path.home() / "Documents"
    return (docs if docs.is_dir() else Path.home()) / "Questioner transcripts"


def default_static_dir() -> Path:
    return Path(os.environ.get("QUESTIONER_GUI_STATIC") or REPO_ROOT / "ui" / "dist")

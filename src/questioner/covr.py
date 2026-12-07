"""Covr (../Covr, the cover letter writer) through its public `--json` CLI, never its database.

Questioner runs `uv run -q --project <covr> covr <command> --json` with Covr's folder as the working
folder and reads one JSON object back (`{"ok": true, ...}` or `{"ok": false, "error": {...}}`).

- applications() / application(id): to start a mock interview from a Covr application (its job advert,
  company research and CV become resources of the space).
- add_facts(facts): practice answers the user reviewed go into Covr's memory with source "practice", so
  its cover letters can use them.

COVR_DATA_DIR passes through, so a smoke test can point Covr at a scratch database. The session token
and the hub origin don't. Tests pass a fake `run`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import settings as paths

TIMEOUT = 60  # the CLI answers in about a second warm; a cold `uv run` may sync first
_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # type: ignore[attr-defined]


class CovrError(Exception):
    pass


def folder(setting: str = "") -> Path:
    return Path(setting) if setting.strip() else paths.default_covr_dir()


def valid_dir(d: Path) -> bool:
    return (d / "pyproject.toml").is_file() and (d / "src" / "covr" / "cli.py").is_file()


def check(d: Path) -> tuple[bool, str]:
    if not d.is_dir():
        return False, f"Covr wasn't found at {d}. Set its folder in Settings."
    if not (d / "src" / "covr").is_dir():
        return False, f"{d} isn't a Covr folder."
    if not valid_dir(d):
        return False, "This Covr is too old: it has no command line yet (update Covr)."
    return True, ""


def _env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in ("HUB_TOKEN", "HUB_ORIGIN", "VIRTUAL_ENV")}


def _parse(out: str, err: str, code: int) -> dict[str, Any]:
    data: Any = None
    for line in reversed((out or "").strip().splitlines()):
        if line.strip().startswith("{"):
            try:
                data = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    if not isinstance(data, dict):
        tail = " ".join((err or "").strip().splitlines()[-2:])[:300]
        raise CovrError("Covr gave no answer" + (f": {tail}" if tail else f" (exit {code})."))
    if not data.get("ok"):
        e = data.get("error")
        raise CovrError(str((e.get("message") if isinstance(e, dict) else e) or "Covr reported an error."))
    return data


def run_json(d: Path, *args: str, stdin: str | None = None, run=subprocess.run) -> dict[str, Any]:
    ok, why = check(d)
    if not ok:
        raise CovrError(why)
    cmd = [shutil.which("uv") or "uv", "run", "-q", "--project", str(d), "covr", *args, "--json"]
    try:
        p = run(cmd, input=(stdin or "").encode("utf-8"), capture_output=True, timeout=TIMEOUT, cwd=str(d),
                env=_env(), creationflags=_FLAGS)
    except subprocess.TimeoutExpired as e:
        raise CovrError(f"Covr didn't answer within {TIMEOUT} seconds.") from e
    except OSError as e:
        raise CovrError(f"Couldn't run Covr ({e.__class__.__name__}). Is uv installed?") from e
    return _parse(_text(p.stdout), _text(p.stderr), p.returncode)


def _text(b: bytes | str | None) -> str:
    return b.decode("utf-8", "replace") if isinstance(b, bytes) else (b or "")


class Covr:
    """The CLI calls, bound to a folder getter (Settings can change it) and a runner (tests fake it)."""

    def __init__(self, get_dir, run=subprocess.run):
        self.get_dir = get_dir
        self.run = run

    def status(self) -> dict[str, Any]:
        d = self.get_dir()
        ok, why = check(d)
        return {"available": ok, "reason": why, "dir": str(d)}

    def applications(self) -> list[dict[str, Any]]:
        return run_json(self.get_dir(), "applications", run=self.run).get("applications") or []

    def application(self, app_id: int) -> dict[str, Any]:
        return run_json(self.get_dir(), "application", str(int(app_id)), run=self.run)

    def add_facts(self, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        payload = json.dumps({"source": "practice", "facts": facts}, ensure_ascii=False)
        return run_json(self.get_dir(), "facts", "add", stdin=payload, run=self.run).get("facts") or []

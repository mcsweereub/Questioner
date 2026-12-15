"""Company research from The Informant (../TheInformant), only through its public `--json` CLI.

Questioner never imports The Informant or reads its database: it runs
`uv run -q --project <dir> informant <command> --json` with the Informant's folder as the working folder
(its .env, output/ and caches are relative paths there), the same way Covr does. Saved profiles are read
as files only through the CLI's `list` (the index names each file, inside its output folder).

- saved(): the companies already researched. search(): Companies House matches for a name.
- lookup(): a new research run (minutes: registry, website, news, an LLM), saved to the Informant's own
  output folder so it also shows in TheInformantGUI. Progress streams from stderr; it can be cancelled.
- brief(profile): a short factual summary that becomes a "Company research" resource. People (officers,
  controllers) are left out on purpose. Profiles can be old schemas: every field is optional.

The session token and hub origin are stripped from its environment. Tests pass a fake `run` / `popen`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import settings as paths

COMPANY_NUMBER_RX = r"^[A-Za-z0-9]{6,10}$"
# Its CLI imports a lot at startup: ~15 s warm on the user's laptop, up to ~2 min cold.
CLI_TIMEOUT = 300
SAVED_TTL = 300  # seconds the saved-profiles list is reused (cleared after a lookup)
_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # type: ignore[attr-defined]


class InformantError(Exception):
    pass


class Cancelled(InformantError):
    pass


def folder(setting: str = "") -> Path:
    return Path(setting) if setting.strip() else paths.default_informant_dir()


def valid_dir(d: Path) -> bool:
    return (d / "pyproject.toml").is_file() and (d / "src" / "informant").is_dir()


def check(d: Path) -> tuple[bool, str]:
    if not d.is_dir():
        return False, f"The Informant wasn't found at {d}. Set its folder in Settings."
    if not valid_dir(d):
        return False, f"{d} isn't The Informant's folder."
    return True, ""


def _env() -> dict[str, str]:
    # The Informant reads HUB_CLAUDE_MODEL / HUB_USAGE_FILE itself; it has no business with our token.
    return {k: v for k, v in os.environ.items() if k not in ("HUB_TOKEN", "HUB_ORIGIN", "VIRTUAL_ENV")}


def _cmd(d: Path, *args: str) -> list[str]:
    return [shutil.which("uv") or "uv", "run", "-q", "--project", str(d), "informant", *args, "--json"]


def _parse(out: str, err: str, code: int) -> dict[str, Any]:
    out = (out or "").strip()
    data: Any = None
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    if data is None and out.startswith("{"):
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            data = None
    if not isinstance(data, dict):
        tail = (err or "").strip().splitlines()[-3:]
        raise InformantError("The Informant gave no answer" + (f": {' '.join(tail)[:300]}" if tail else f" (exit {code})."))
    if not data.get("ok", True):
        e = data.get("error")
        msg = e.get("message") if isinstance(e, dict) else e
        raise InformantError(str(msg or "The Informant reported an error."))
    return data


STAGE_WORDS = {  # TheInformant progress.py stages (others are shown with underscores as spaces)
    "resolve": "Finding the company", "companies_house": "Companies House", "website_discovery": "Finding the website",
    "crawl": "Reading the website", "extract": "Extracting facts", "llm": "Summarising with the LLM", "news": "News",
    "wikipedia": "Wikipedia", "pdf_accounts": "Filed accounts", "jobs": "Job listings", "save": "Saving",
}


def _progress_line(line: str) -> str | None:
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        ev = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(ev, dict):
        return None
    stage, status, msg = str(ev.get("stage") or ""), str(ev.get("status") or ""), str(ev.get("message") or "")
    if status not in ("started", "done", "failed", "skipped") and not msg:
        return None
    label = STAGE_WORDS.get(stage, stage.replace("_", " "))
    return f"{label}: {msg or status}" if label else (msg or status)


class Informant:
    """The CLI calls, bound to a folder getter (Settings can change it) and runners (tests fake them)."""

    def __init__(self, get_dir: Callable[[], Path], run=subprocess.run, popen=subprocess.Popen):
        self.get_dir = get_dir
        self.run = run
        self.popen = popen
        self._saved: tuple[str, float, dict[str, Any]] | None = None
        self._lock = threading.Lock()

    def status(self) -> dict[str, Any]:
        d = self.get_dir()
        ok, why = check(d)
        return {"available": ok, "reason": why, "dir": str(d)}

    def run_json(self, *args: str) -> dict[str, Any]:
        d = self.get_dir()
        ok, why = check(d)
        if not ok:
            raise InformantError(why)
        try:
            p = self.run(_cmd(d, *args), capture_output=True, text=True, encoding="utf-8", errors="replace",
                         timeout=CLI_TIMEOUT, cwd=str(d), env=_env(), creationflags=_FLAGS)
        except subprocess.TimeoutExpired as e:
            raise InformantError(f"The Informant didn't answer within {CLI_TIMEOUT} seconds.") from e
        except OSError as e:
            raise InformantError(f"Couldn't run The Informant ({e.__class__.__name__}). Is uv installed?") from e
        return _parse(p.stdout, p.stderr, p.returncode)

    def search(self, query: str, *, limit: int = 8) -> list[dict[str, Any]]:
        return self.run_json("search", query, "--limit", str(limit)).get("results") or []

    def saved(self, *, fresh: bool = False) -> dict[str, Any]:
        key = str(self.get_dir())
        with self._lock:
            hit = self._saved
            if hit and not fresh and hit[0] == key and time.monotonic() - hit[1] < SAVED_TTL:
                return hit[2]
        data = self.run_json("list")
        out = {"folder": data.get("folder") or "", "companies": data.get("companies") or []}
        with self._lock:
            self._saved = (key, time.monotonic(), out)
        return out

    def forget_saved(self) -> None:
        with self._lock:
            self._saved = None

    def profile(self, number: str) -> dict[str, Any] | None:
        """The saved profile for a company number, or None. Read through the index, inside the output folder."""
        info = self.saved()
        base = Path(info["folder"]).resolve() if info["folder"] else None
        for c in info["companies"]:
            if str(c.get("company_number") or "").upper() == number.upper() and c.get("file") and base:
                path = (base / c["file"]).resolve()
                if path.parent != base or not path.is_file():
                    return None
                try:
                    return json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    return None
        return None

    def lookup(self, number: str, *, website: str = "", progress: Callable[[str], None] = lambda _m: None,
               cancel: threading.Event | None = None, timeout: float = 3600) -> dict[str, Any]:
        """A quick research run (who they are, what they make, recent news: what an interview needs; no
        property, donations, contracts or scanned accounts). Returns the CLI's JSON (with "profile")."""
        d = self.get_dir()
        ok, why = check(d)
        if not ok:
            raise InformantError(why)
        args = ["lookup", number, "--progress", "--registry", "basic", "--no-pdf-accounts", "--skip", "all"]
        if website:
            args += ["--website", website]
        try:
            proc = self.popen(_cmd(d, *args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              encoding="utf-8", errors="replace", cwd=str(d), env=_env(), creationflags=_FLAGS)
        except OSError as e:
            raise InformantError(f"Couldn't run The Informant ({e.__class__.__name__}). Is uv installed?") from e
        out_chunks: list[str] = []
        err_tail: list[str] = []

        def read_out() -> None:
            out_chunks.append(proc.stdout.read() if proc.stdout else "")

        def read_err() -> None:
            for line in proc.stderr or []:
                msg = _progress_line(line)
                if msg:
                    progress(msg)
                elif line.strip():
                    err_tail.append(line.strip())
                    del err_tail[:-5]

        threads = [threading.Thread(target=read_out, daemon=True), threading.Thread(target=read_err, daemon=True)]
        for t in threads:
            t.start()
        started = time.monotonic()
        while proc.poll() is None:
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.wait()
                raise Cancelled("Research cancelled.")
            if time.monotonic() - started > timeout:
                proc.kill()
                proc.wait()
                raise InformantError(f"The research took longer than {timeout / 60:.0f} minutes and was stopped.")
            time.sleep(0.25)
        for t in threads:
            t.join(timeout=10)
        self.forget_saved()  # the lookup saved (or replaced) a profile
        return _parse("".join(out_chunks), "\n".join(err_tail), proc.returncode or 0)


def company_name(p: dict[str, Any]) -> str:
    ident = p.get("identity") if isinstance(p.get("identity"), dict) else {}
    wiki = p.get("wikipedia") if isinstance(p.get("wikipedia"), dict) else {}
    return str(wiki.get("title") or ident.get("name") or "the company").strip()


# -- the brief -------------------------------------------------------------------------------------


def _get(d: Any, *path: str) -> Any:
    for p in path:
        if not isinstance(d, dict):
            return None
        d = d.get(p)
    return d


def _items(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _money(v: Any) -> str:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return ""
    for div, suffix in ((1e9, "bn"), (1e6, "m"), (1e3, "k")):
        if abs(n) >= div:
            return f"£{n / div:.1f}{suffix}"
    return f"£{n:.0f}"


def brief(p: dict[str, Any]) -> str:
    """A short, factual summary of a saved Informant profile (Covr's brief, kept in step)."""
    lines: list[str] = []
    name = _get(p, "identity", "name") or ""
    wiki_title = _get(p, "wikipedia", "title")
    lines.append(f"Company: {wiki_title + ' (' + name + ')' if wiki_title and wiki_title.upper() != name.upper() else name}")
    for label, val in (("Website", _get(p, "identity", "website") or _get(p, "website", "url")),
                       ("Incorporated", _get(p, "identity", "incorporated_on")),
                       ("Status", _get(p, "identity", "status"))):
        if val:
            lines.append(f"{label}: {val}")
    desc = _get(p, "identity", "description") or _get(p, "website", "description")
    if desc:
        lines.append(f"\nWhat they do: {desc}")
    wiki = _get(p, "wikipedia", "summary")
    if wiki and wiki != desc:
        lines.append(f"\nWikipedia: {str(wiki)[:1200]}")
    meta = _get(p, "website", "meta_description")
    if meta:
        lines.append(f"\nHow they describe themselves: {meta}")
    sectors = _items(_get(p, "classification", "sectors")) or _items(_get(p, "website", "sectors"))
    tags = _items(_get(p, "classification", "tags")) or _items(_get(p, "website", "tags"))
    if sectors:
        lines.append("Sectors: " + ", ".join(map(str, sectors)))
    if tags:
        lines.append("Topics: " + ", ".join(map(str, tags[:15])))
    bm = _get(p, "website", "business_model")
    markets = _items(_get(p, "website", "target_markets"))
    if bm or markets:
        lines.append("Business model: " + ", ".join(x for x in [str(bm or ""), "; ".join(map(str, markets))] if x))

    products = [x for x in _items(p.get("products")) if isinstance(x, dict) and x.get("name")]
    if products:
        lines.append("\nProducts and services:")
        lines += [f"- {x['name']}" + (f": {x['description']}" if x.get("description") else "") for x in products[:12]]
    facts = [x.get("text") for x in _items(p.get("key_facts")) if isinstance(x, dict) and x.get("text")]
    if facts:
        lines.append("\nKey facts:")
        lines += [f"- {t}" for t in facts[:12]]
    history = [x for x in _items(p.get("history")) if isinstance(x, dict) and x.get("event")]
    if history:
        lines.append("\nHistory (most recent last):")
        lines += [f"- {x.get('year') or ''} {x['event']}".replace("-  ", "- ") for x in history[-10:]]
    rounds = [x for x in _items(_get(p, "funding", "rounds")) if isinstance(x, dict)]
    if rounds:
        lines.append("\nFunding: " + "; ".join(
            " ".join(str(x.get(k) or "") for k in ("year", "round", "amount")).strip() for x in rounds[-4:]))

    periods = [x for x in _items(_get(p, "financials", "periods")) if isinstance(x, dict)]
    if periods:
        latest = max(periods, key=lambda x: str(x.get("period_end") or ""))
        bits = []
        if latest.get("turnover") is not None:
            bits.append(f"turnover {_money(latest['turnover'])}")
        if latest.get("employees") is not None:
            bits.append(f"{latest['employees']} employees")
        if bits:
            lines.append(f"\nLatest accounts ({latest.get('period_end') or 'latest'}): " + ", ".join(bits))
    hiring = p.get("hiring")
    if isinstance(hiring, dict) and hiring.get("total"):
        depts = hiring.get("departments") if isinstance(hiring.get("departments"), dict) else {}
        top = ", ".join(f"{k} ({v})" for k, v in sorted(depts.items(), key=lambda kv: -int(kv[1] or 0))[:5])
        lines.append(f"Hiring: {hiring['total']} open roles" + (f", mostly {top}" if top else ""))

    news = [x for x in _items(_get(p, "news", "items")) if isinstance(x, dict) and x.get("title") and x.get("relevant", True)]
    if news:
        lines.append("\nRecent news:")
        lines += [f"- {str(x.get('published_at') or '')[:10]} {x['title']}" + (f" ({x['publisher']})" if x.get("publisher") else "")
                  for x in news[:6]]
    summary = _get(p, "insights", "summary")
    if summary:
        lines.append(f"\nAnalyst summary: {summary}")
    lines.append(f"\n(From The Informant, researched {str(p.get('generated_at') or '')[:10]}.)")
    return "\n".join(lines).strip()

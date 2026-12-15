"""Save to Notes: a session's topics go to MyHub Notes through the hub's notes inbox.

MyHub gives every module HUB_NOTES_INBOX (a folder for this module alone) and HUB_NOTES_DIR (the notes
folder, read-only for us). A request is a JSON file written under a temporary name and then renamed to
`.json`; MyHub picks it up within a second, even after Questioner has stopped:

    {"action": "append", "topic": "Hydroponics", "title": "pH for lettuce", "markdown": "...", "tags": [...]}

`append` adds a section to the note called `topic` (created in `folder`, default Topics, if missing).
Run standalone (no MyHub) there is no inbox, and saving is unavailable. Tests set the variables to
temporary folders.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any

INBOX_ENV = "HUB_NOTES_INBOX"
DIR_ENV = "HUB_NOTES_DIR"
MAX_TOPICS = 300


def inbox() -> Path | None:
    v = os.environ.get(INBOX_ENV, "").strip()
    return Path(v) if v else None


def status() -> dict[str, Any]:
    box = inbox()
    if not box:
        return {"available": False, "reason": "Saving to Notes works when Questioner runs inside MyHub.", "topics": []}
    return {"available": True, "reason": "", "topics": topics()}


_TITLE = re.compile(r"^title:\s*(.+?)\s*$", re.MULTILINE)


def topics() -> list[str]:
    """Existing note titles (Topics folder first), so the user can add to a note that's already there."""
    root = os.environ.get(DIR_ENV, "").strip()
    if not root or not Path(root).is_dir():
        return []
    base = Path(root)
    files = sorted(base.glob("Topics/*.md")) + sorted(p for p in base.glob("*.md") if p.name.lower() != "inbox.md")
    out: list[str] = []
    for p in files[:MAX_TOPICS]:
        title = p.stem
        try:
            head = p.read_text(encoding="utf-8", errors="replace")[:1000]
            if head.startswith("---"):
                m = _TITLE.search(head.split("---", 2)[1] if head.count("---") >= 2 else head)
                if m:
                    title = m.group(1).strip().strip("'\"")
        except OSError:
            continue
        if title and title not in out:
            out.append(title)
    return out


def tag(text: str) -> str:
    """A tag from a name: accents folded (Kōwhai Labs -> kowhai-labs)."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9-]+", "-", plain.lower()).strip("-")[:40]


def send(requests: list[dict[str, Any]]) -> int:
    """Write each request into the inbox atomically. Returns how many were written."""
    box = inbox()
    if not box:
        raise OSError("Saving to Notes works when Questioner runs inside MyHub.")
    box.mkdir(parents=True, exist_ok=True)
    for req in requests:
        tmp = box / f"questioner-{uuid.uuid4().hex}.tmp"
        tmp.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, tmp.with_suffix(".json"))
    return len(requests)


def segment_markdown(seg: dict[str, Any], session: dict[str, Any]) -> str:
    lines = [seg.get("summary", "").strip(), ""]
    lines += [f"- {k}" for k in seg.get("key_points") or []]
    lines += ["", f"*From the practice session \"{session['title']}\" ({session.get('space_name') or 'Questioner'}).*"]
    return "\n".join(lines).strip()


def session_markdown(session: dict[str, Any], segments: list[dict[str, Any]]) -> str:
    rep = session.get("report") or {}
    out = [rep.get("summary", "").strip()]
    for seg in segments:
        out += ["", f"### {seg['title']}", "", seg.get("summary", "").strip(), ""]
        out += [f"- {k}" for k in seg.get("key_points") or []]
    if rep.get("next_steps"):
        out += ["", "**Next time**", ""] + [f"- {s}" for s in rep["next_steps"]]
    return "\n".join(out).strip()

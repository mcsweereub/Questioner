"""Transcripts: render a session's transcript, save it as a Markdown file, and search across all of them.

Turns are stored in the database as they happen (store.turns), so every session's transcript is kept;
this module is about reading them. Saved files go to the transcripts folder (Settings; by default
Documents\\Questioner transcripts) and never overwrite: "name (2).md" if the name is taken. Orpheus's
module browser doesn't handle downloads, so saving happens on the backend.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .spaces import MODES
from .store import Store

KIND_NOTES = {"hint": "asked for a hint", "skip": "skipped the question"}
MAX_RESULTS = 50


def offset(start: str | None, at: str | None) -> str:
    """"+m:ss" from the session's start ("" if unknown)."""
    try:
        s = int((datetime.fromisoformat(at) - datetime.fromisoformat(start)).total_seconds())  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ""
    if s < 0:
        return ""
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def words(text: str) -> int:
    return len(re.findall(r"[\w']+", text or ""))


def markdown(session: dict[str, Any], turns: list[dict[str, Any]], *, name: str = "") -> str:
    setup = session.get("setup") or {}
    mode = MODES.get(session.get("mode") or "")
    when = (session.get("started_at") or "")[:16].replace("T", " ")
    lines = [f"# {session['title']}", ""]
    meta = [f"**{session.get('space_name') or 'Questioner'}**", mode.name if mode else session.get("mode", ""), when]
    lines.append(" · ".join(x for x in meta if x))
    if setup.get("context"):
        lines.append(f"\n{setup['context'].strip()}")
    if setup.get("focus"):
        lines.append(f"\nFocus: {', '.join(setup['focus'])}")
    rep = session.get("report") or {}
    if rep.get("overall_score"):
        lines.append(f"\nOverall score: {rep['overall_score']}/10")
    lines += ["", "---", ""]
    you = name.strip() or "You"
    for t in turns:
        stamp = offset(session.get("started_at"), t.get("created_at"))
        stamp = f" ({stamp})" if stamp else ""
        if t["speaker"] == "you" and t.get("kind") in KIND_NOTES:
            lines += [f"*{you} {KIND_NOTES[t['kind']]}.{stamp}*", ""]
            continue
        text = (t.get("text") or "").strip()
        if not text:
            continue
        who = "Claude" if t["speaker"] == "claude" else you
        extra = []
        if t["speaker"] == "you":
            if t.get("spoken"):
                extra.append("spoken")
            if t.get("lead_ms") is not None:
                extra.append(f"{t['lead_ms'] / 1000:.1f} s to start")
            if t.get("edited"):
                extra.append("corrected")
        note = f" · {', '.join(extra)}" if extra else ""
        lines += [f"**{who}**{stamp}{note}", "", text, ""]
    lines.append("*Saved from Questioner.*")
    return "\n".join(lines).strip() + "\n"


def filename(session: dict[str, Any]) -> str:
    day = (session.get("started_at") or "")[:10]
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", session.get("title") or "Session")
    title = re.sub(r"\s+", " ", title).strip(" .")[:80] or "Session"
    return f"{day} {title}.md".strip()


def save(folder: Path, name: str, text: str) -> Path:
    """Write into `folder` without overwriting: "name (2).md" if the name is taken."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    stem, suffix = path.stem, path.suffix
    n = 2
    while path.exists():
        path = folder / f"{stem} ({n}){suffix}"
        n += 1
    path.write_text(text, encoding="utf-8")
    return path


def _snippet(text: str, terms: list[str], width: int = 160) -> str:
    low = text.lower()
    pos = min((low.find(t) for t in terms if t in low), default=0)
    start = max(0, pos - width // 3)
    end = min(len(text), start + width)
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def search(store: Store, query: str, space_id: int | None = None) -> list[dict[str, Any]]:
    """Sessions whose transcript (or title / setup) contains every word of the query, newest first,
    each with up to three matching turns."""
    terms = [t for t in re.findall(r"[\w'’-]+", query.lower()) if len(t) > 1][:8]
    if not terms:
        return []
    rows = store.sessions(space_id, limit=1000)
    by_session: dict[int, list[dict[str, Any]]] = {}
    for t in store.all("SELECT session_id, idx, speaker, text FROM turns WHERE text <> '' ORDER BY session_id, idx"):
        by_session.setdefault(t["session_id"], []).append(t)
    out = []
    for s in rows:
        turns = by_session.get(s["id"], [])
        haystack = " ".join([s["title"], s.get("space_name") or "", (s.get("setup") or {}).get("context", ""),
                             *(t["text"] for t in turns)]).lower()
        if not all(term in haystack for term in terms):
            continue
        hits = [t for t in turns if any(term in t["text"].lower() for term in terms)]
        hits.sort(key=lambda t: -sum(term in t["text"].lower() for term in terms))
        out.append({**s, "matches": [{"idx": t["idx"], "speaker": t["speaker"], "snippet": _snippet(t["text"], terms)}
                                     for t in sorted(hits[:3], key=lambda t: t["idx"])],
                    "match_count": len(hits)})
        if len(out) >= MAX_RESULTS:
            break
    return out

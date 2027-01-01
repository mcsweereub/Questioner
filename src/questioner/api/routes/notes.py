"""MyHub Notes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import Field

from ... import notes
from ..deps import Strict, Svc, session_or_404

router = APIRouter()


class NoteItem(Strict):
    segment_idx: int | None = Field(default=None, ge=1, le=200)  # None = the whole session
    topic: str = Field(min_length=1, max_length=120)


class NotesIn(Strict):
    items: list[NoteItem] = Field(min_length=1, max_length=50)


@router.get("/api/notes")
def notes_status() -> dict[str, Any]:
    return notes.status()


@router.post("/api/sessions/{session_id}/notes")
def save_notes(svc: Svc, session_id: int, body: NotesIn) -> dict[str, Any]:
    """Each item appends a section to a MyHub note (topic): one topic segment, or the whole session."""
    s = session_or_404(svc, session_id)
    if not s.get("report"):
        raise HTTPException(409, "Write the report first: the topics come from it.")
    if not notes.inbox():
        raise HTTPException(503, notes.status()["reason"])
    segs = {g["idx"]: g for g in svc.store.segments(session_id)}
    space_tag = notes.tag(s.get("space_name") or "")
    reqs, done = [], []
    for it in body.items:
        topic = it.topic.strip()
        if it.segment_idx is None:
            title, md = s["title"], notes.session_markdown(s, list(segs.values()))
            tags = sorted({space_tag, "practice"} - {""})
        else:
            g = segs.get(it.segment_idx)
            if not g:
                raise HTTPException(422, f"No topic {it.segment_idx} in this session.")
            title, md = g["title"], notes.segment_markdown(g, s)
            tags = sorted(({notes.tag(t) for t in g.get("tags") or []} | {space_tag}) - {""})[:6]
        reqs.append({"action": "append", "topic": topic, "title": title, "markdown": md, "tags": tags,
                     "folder": "Topics", "date": s["started_at"][:10]})
        done.append((it.segment_idx, topic))
    try:
        notes.send(reqs)
    except OSError as e:
        raise HTTPException(503, f"Couldn't write to the notes inbox: {e}") from e
    for idx, topic in done:
        svc.store.add_notes_export(session_id, idx, topic)
    return {"notes_exports": svc.store.notes_exports(session_id)}

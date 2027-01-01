"""Turns in a session: the live call, and one-way answers."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import Field

from ... import one_way
from ...live import Busy
from ..deps import Strict, Svc, keep_answer, session_or_404

router = APIRouter()


class TurnIn(Strict):
    kind: Literal["speech", "start", "hint", "skip", "wrap", "retry"] = "speech"
    text: str = Field(default="", max_length=20_000)
    spoken: bool = False
    audio_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    lead_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    recording_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{12}$")  # spoken: re-check it afterwards


class AnswerIn(Strict):
    """One-way mode: your answer to question number `question` (from 0; empty text = no answer)."""
    question: int = Field(ge=0, le=60)
    text: str = Field(default="", max_length=20_000)
    spoken: bool = False
    audio_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    lead_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    used_ms: int | None = Field(default=None, ge=0, le=3_600_000)  # typed answers only
    recording_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{12}$")


@router.post("/api/sessions/{session_id}/turn")
def turn(svc: Svc, session_id: int, body: TurnIn) -> StreamingResponse:
    """One turn, streamed as NDJSON events (see live.py)."""
    s = session_or_404(svc, session_id)
    if s["status"] != "live":
        raise HTTPException(409, "This session has ended.")
    if s["mode"] == one_way.MODE:
        raise HTTPException(409, "One-way practice has no live call.")
    if body.kind == "speech" and not body.text.strip():
        raise HTTPException(422, "Say or type something first.")
    try:
        events = svc.live.turn(s, kind=body.kind, text=body.text, spoken=body.spoken, audio_ms=body.audio_ms,
                               lead_ms=body.lead_ms)
    except Busy as e:
        raise HTTPException(409, str(e)) from e

    def lines() -> Iterator[bytes]:
        for ev in events:
            if ev["type"] == "user" and body.recording_id:
                keep_answer(svc, body.recording_id, session_id, ev["turn"]["id"])
            yield (json.dumps(ev) + "\n").encode()

    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})


@router.post("/api/sessions/{session_id}/answer")
def answer(svc: Svc, session_id: int, body: AnswerIn) -> dict[str, Any]:
    """One-way practice: store a question and your answer. Claude isn't called."""
    s = session_or_404(svc, session_id)
    if s["status"] != "live":
        raise HTTPException(409, "This session has ended.")
    try:
        turns = one_way.record_answer(svc.store, s, body.question, text=body.text, spoken=body.spoken,
                                      audio_ms=body.audio_ms, lead_ms=body.lead_ms, used_ms=body.used_ms)
    except one_way.OneWayError as e:
        raise HTTPException(409, str(e)) from e
    if body.recording_id:
        keep_answer(svc, body.recording_id, session_id, turns[1]["id"])
    return {"turns": turns}

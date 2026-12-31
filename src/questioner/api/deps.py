"""What the route files are given: the app's services, and the helpers more than one feature uses."""

from __future__ import annotations

import base64
import binascii
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from .. import covr, informant, report, tts, voice
from ..jobs import Jobs, QueueFull
from ..live import Live
from ..store import Store

MODEL = r"^([A-Za-z0-9._:\[\]-]{1,100})?$"
ModeKey = Literal["interview", "one_way", "discussion", "teach", "quiz", "pitch", "think_aloud"]
KEEP_DAYS = 14  # recordings of sessions never reported go after this long (unless you keep recordings)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass
class Services:
    """One per app (`app.state.services`)."""

    store: Store
    complete: Callable[..., Any]  # the structured Claude call
    jobs: Jobs
    live: Live
    mic: voice.Voice
    engines: dict[str, tts.Engine]
    opener: Callable[[Path, bool], None]  # opens a saved transcript
    audio: voice.AudioStore
    covr: covr.Covr
    informant: informant.Informant
    generating: set[int] = field(default_factory=set)  # roles whose likely questions are being worked out


async def services(request: Request) -> Services:  # async: no worker-thread hop just to read it
    return request.app.state.services


Svc = Annotated[Services, Depends(services)]


def space_or_404(svc: Services, space_id: int) -> dict[str, Any]:
    s = svc.store.space(space_id)
    if not s:
        raise HTTPException(404, "No such space.")
    return s


def role_or_404(svc: Services, role_id: int) -> dict[str, Any]:
    r = svc.store.role(role_id)
    if not r:
        raise HTTPException(404, "No such interview.")
    return r


def resource_or_404(svc: Services, res_id: int) -> dict[str, Any]:
    r = svc.store.resource(res_id)
    if not r:
        raise HTTPException(404, "No such resource.")
    return r


def session_or_404(svc: Services, session_id: int) -> dict[str, Any]:
    s = svc.store.session(session_id)
    if not s:
        raise HTTPException(404, "No such session.")
    return s


def submit(svc: Services, kind: str, label: str, work, *, lane: str = "write",
           session_id: int | None = None) -> dict[str, Any]:
    try:
        return {"job": svc.jobs.submit(kind, label, work, lane=lane, session_id=session_id)}
    except QueueFull as e:
        raise HTTPException(429, str(e)) from e


def covr_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except covr.CovrError as e:
        raise HTTPException(502, str(e)) from e


def decode_upload(b64: str) -> bytes:
    try:
        return base64.b64decode(b64.split(",", 1)[-1], validate=False)
    except (binascii.Error, ValueError) as e:
        raise HTTPException(422, "The file couldn't be decoded.") from e


# -- recordings -------------------------------------------------------------------------------
def heard_done(svc: Services, turn_id: int):
    """Store a re-check's result unless you corrected the answer yourself (it clears Claude's fixes)."""
    def done(h: voice.Heard) -> None:
        t = svc.store.turn(turn_id)
        if t and not t["edited"] and h.text:
            svc.store.update_turn(turn_id, {"text": h.text, "heard_by": h.model, "doubts": h.doubts, "heard": "",
                                            "fixes": []})
    return done


def keep_answer(svc: Services, rec_id: str, session_id: int, turn_id: int) -> None:
    """A spoken answer was stored as a turn: keep its audio (on this PC, until the report unless you keep
    recordings) and re-check it with the accurate model."""
    rec = svc.mic.take(rec_id)
    if rec is None:
        return
    try:
        svc.audio.save(session_id, turn_id, rec.audio)
    except OSError:
        pass  # a full disk mustn't stop the call
    if svc.store.settings().get("polish", True):
        svc.mic.polish(rec, heard_done(svc, turn_id))


def session_vocab(svc: Services, s: dict[str, Any]) -> str:
    setup = s.get("setup") or {}
    return voice.vocabulary(" ".join([setup.get("context", ""), *(setup.get("focus") or [])]),
                            *(r["text"][:20_000] for r in report.session_resources(svc.store, s)),
                            own=svc.store.settings().get("my_words", ""))


def purge_audio(svc: Services) -> None:
    """Recordings go once the report is written (unless you keep them), and after KEEP_DAYS regardless
    of the report if you don't keep them. Recordings of deleted sessions always go."""
    keep = bool(svc.store.settings().get("keep_audio"))
    for sid in svc.audio.sessions():
        s = svc.store.session(sid)
        folder = svc.audio.folder / str(sid)
        old = (time.time() - folder.stat().st_mtime) > KEEP_DAYS * 86400
        if not s or (not keep and (s["status"] == "reported" or old)):
            svc.audio.delete_session(sid)

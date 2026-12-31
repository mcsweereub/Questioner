"""Voice: microphone + local speech recognition."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import Field

from ... import one_way, voice
from ..deps import Strict, Svc, session_or_404, session_vocab

router = APIRouter()


class VoiceStartIn(Strict):
    session_id: int


class VoiceIdIn(Strict):
    id: str = Field(pattern=r"^[a-f0-9]{12}$")


@router.get("/api/voice")
def voice_info(svc: Svc) -> dict[str, Any]:
    ok, why = svc.mic.available()
    t = svc.mic.transcriber
    return {"available": ok, "reason": why, "devices": voice.input_devices() if ok else [],
            "models": [{"id": m, "label": label} for m, label in voice.MODELS],
            "model": t.model_name, "model_status": t.status, "model_error": t.error,
            "polish_model": svc.mic.polisher.transcriber.model_name, "polish_status": svc.mic.polisher.transcriber.status,
            "polish_error": svc.mic.polisher.transcriber.error,
            "recheck_models": [{"id": m, "label": label} for m, label in voice.RECHECK_MODELS],
            "models_dir": str(voice.models_dir())}


@router.post("/api/voice/prepare")
def voice_prepare(svc: Svc) -> dict[str, Any]:
    """Load the speech model in the background (the first time, it downloads)."""
    ok, why = svc.mic.available()
    if not ok:
        raise HTTPException(503, why)
    settings = svc.store.settings()
    svc.mic.polisher.transcriber.set_model(settings.get("recheck_model") or voice.POLISH_MODEL)
    svc.mic.prepare(settings.get("stt_model") or voice.DEFAULT_MODEL, recheck=bool(settings.get("polish", True)))
    return {"model": svc.mic.transcriber.model_name, "model_status": svc.mic.transcriber.status}


@router.post("/api/voice/start")
def voice_start(svc: Svc, body: VoiceStartIn) -> dict[str, Any]:
    s = session_or_404(svc, body.session_id)
    if s["status"] != "live":
        raise HTTPException(409, "This session has ended.")
    ok, why = svc.mic.available()
    if not ok:
        raise HTTPException(503, why)
    settings = svc.store.settings()
    svc.mic.polisher.transcriber.set_model(settings.get("recheck_model") or voice.POLISH_MODEL)
    vocab = session_vocab(svc, s)
    auto_end, limit_ms = int(settings.get("auto_end_seconds") or voice.AUTO_END_SECONDS), 0
    timed = s["setup"].get(one_way.MODE)
    if timed:  # silence doesn't end a one-way answer; the clock does
        auto_end, limit_ms = 0, timed["answer_seconds"] * 1000
    try:
        rec = svc.mic.start(s["id"], model=settings.get("stt_model") or voice.DEFAULT_MODEL,
                            device=settings.get("input_device") or "", vocab=vocab,
                            auto_end_seconds=auto_end, limit_ms=limit_ms)
    except voice.VoiceError as e:
        raise HTTPException(503, str(e)) from e
    return {"recording": rec.snapshot()}


@router.get("/api/voice/state")
def voice_state(svc: Svc) -> dict[str, Any]:
    """Polled while recording: level, speaking, silence, the transcript so far."""
    rec = svc.mic.current
    return {"recording": rec.snapshot() if rec else None}


@router.post("/api/voice/stop")
def voice_stop(svc: Svc, body: VoiceIdIn) -> dict[str, Any]:
    """Stop listening and return the answer's text (transcribing the last phrase first)."""
    try:
        return svc.mic.stop(body.id)
    except voice.VoiceError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/api/voice/cancel")
def voice_cancel(svc: Svc, body: VoiceIdIn) -> dict[str, Any]:
    svc.mic.cancel(body.id)
    return {"ok": True}

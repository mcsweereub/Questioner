"""Claude's voice: Phonon / Piper (local neural voices, tts.py)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import Field

from ... import tts
from ..deps import Services, Strict, Svc

router = APIRouter()


ANY_VOICE = r"^[A-Za-z][A-Za-z_-]{0,60}$"  # the engine checks it's one of its voices


class SpeakIn(Strict):
    engine: Literal["piper", "phonon"] = "piper"
    text: str = Field(min_length=1, max_length=2000)
    voice: str = Field(pattern=ANY_VOICE)
    rate: float = Field(default=1.0, ge=0.7, le=1.4)


class VoiceIdOnly(Strict):
    engine: Literal["piper", "phonon"] = "piper"
    voice: str = Field(pattern=ANY_VOICE)


def engine_for(svc: Services, name: str) -> tts.Engine:
    e = svc.engines[name]
    ok, why = e.available()
    if not ok:
        raise HTTPException(503, why)
    return e


@router.get("/api/tts")
def tts_info(svc: Svc) -> dict[str, Any]:
    return {"engines": [e.info() for e in svc.engines.values()]}


@router.post("/api/tts/prepare")
def tts_prepare(svc: Svc, body: VoiceIdOnly) -> dict[str, Any]:
    e = engine_for(svc, body.engine)
    try:
        e.prepare(body.voice)
    except tts.TtsError as err:
        raise HTTPException(422, str(err)) from err
    return {"status": e.status(body.voice)}


@router.post("/api/tts/speak")
def tts_speak(svc: Svc, body: SpeakIn) -> Response:
    """One sentence (or a sample) as a whole WAV."""
    e = engine_for(svc, body.engine)
    try:
        audio = e.synth(body.voice, body.text, body.rate)
    except tts.TtsError as err:
        raise HTTPException(422, str(err)) from err
    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.post("/api/tts/stream")
def tts_stream(svc: Svc, body: SpeakIn) -> StreamingResponse:
    """One sentence as raw 16-bit mono PCM, sent as it's made (X-Sample-Rate says the rate): the UI
    plays each piece with the Web Audio API as it arrives, so speech starts in a few milliseconds."""
    e = engine_for(svc, body.engine)
    try:
        pcm = e.live(body.voice, body.text, body.rate)
    except tts.TtsError as err:
        raise HTTPException(422, str(err)) from err
    return StreamingResponse(pcm, media_type="application/octet-stream",
                             headers={"Cache-Control": "no-store", "X-Sample-Rate": str(e.sample_rate)})

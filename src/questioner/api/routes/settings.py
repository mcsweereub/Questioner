"""The computer's set-up, your settings, and what the setup screen offers."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import Field

from ... import claude
from ... import settings as paths
from ...spaces import DIFFICULTY, MODES, QUIZ_FEEDBACK
from ..deps import MODEL, Strict, Svc

router = APIRouter()


PIPER_VOICE = r"^[A-Za-z_]+-[a-z_]+-(low|medium|high)$"


PHONON_VOICE = r"^[A-Za-z][A-Za-z-]{0,40}$"


class SettingsIn(Strict):
    turn_model: str | None = Field(default=None, pattern=MODEL)
    report_model: str | None = Field(default=None, pattern=MODEL)
    spelling: Literal["british", "american"] | None = None
    speak_replies: bool | None = None
    voice: str | None = Field(default=None, max_length=200)
    speech_rate: float | None = Field(default=None, ge=0.7, le=1.4)
    name: str | None = Field(default=None, max_length=80)
    voice_input: bool | None = None
    hands_free: bool | None = None
    stt_model: Literal["small.en", "base.en", "tiny.en"] | None = None
    polish: bool | None = None
    recheck_model: Literal["large-v3-turbo", "medium.en", "small.en"] | None = None
    keep_audio: bool | None = None
    my_words: str | None = Field(default=None, max_length=3000)
    fix_transcript: bool | None = None
    input_device: str | None = Field(default=None, max_length=200)
    auto_end_seconds: int | None = Field(default=None, ge=5, le=60)
    covr_dir: str | None = Field(default=None, max_length=400)
    transcript_dir: str | None = Field(default=None, max_length=400)
    informant_dir: str | None = Field(default=None, max_length=400)
    tts_engine: Literal["browser", "piper", "phonon"] | None = None
    piper_voice: str | None = Field(default=None, pattern=PIPER_VOICE)
    phonon_voice: str | None = Field(default=None, pattern=PHONON_VOICE)


@router.get("/api/system")
def system() -> dict[str, Any]:
    return {"claude_cli": claude.find_cli(), "models": [{"id": m, "label": label} for m, label in claude.MODELS],
            "data_dir": str(paths.data_dir()), "default_turn_model": claude.DEFAULT_TURN_MODEL,
            "default_report_model": claude.DEFAULT_MODEL}


@router.get("/api/settings")
def get_settings(svc: Svc) -> dict[str, Any]:
    return {"settings": svc.store.settings()}


@router.put("/api/settings")
def put_settings(svc: Svc, body: SettingsIn) -> dict[str, Any]:
    return {"settings": svc.store.save_settings(body.model_dump(exclude_none=True))}


@router.get("/api/catalogue")
def catalogue() -> dict[str, Any]:
    """The modes and options the setup screen offers."""
    return {"modes": [{"key": m.key, "name": m.name, "blurb": m.blurb, "report": m.report, "counts": m.counts}
                      for m in MODES.values()],
            "difficulty": list(DIFFICULTY), "feedback": list(QUIZ_FEEDBACK)}

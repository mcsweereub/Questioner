"""Questioner's local API (hub backend contract v1: loopback only, /health open, token on the rest)."""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .. import (
    APP_ID,
    actions,
    claude,
    covr,
    extract,
    fixes,
    informant,
    interviews,
    notes,
    one_way,
    progress,
    prompts,
    report,
    transcripts,
    tts,
    voice,
)
from .. import settings as paths
from ..delivery import delivery as measure_delivery
from ..hubcontract import HubGuard, SecurityHeaders
from ..jobs import Job, JobError, Jobs, QueueFull
from ..live import Busy, Live
from ..spaces import BUILTIN_BY_KEY, DIFFICULTY, MODES, QUIZ_FEEDBACK
from ..store import Store, now
from ..turn import LOG_NAME, ShadowLog

MODEL = r"^([A-Za-z0-9._:\[\]-]{1,100})?$"
PIPER_VOICE = r"^[A-Za-z_]+-[a-z_]+-(low|medium|high)$"
PHONON_VOICE = r"^[A-Za-z][A-Za-z-]{0,40}$"
ANY_VOICE = r"^[A-Za-z][A-Za-z_-]{0,60}$"  # the engine checks it's one of its voices
ModeKey = Literal["interview", "one_way", "discussion", "teach", "quiz", "pitch", "think_aloud"]
Short = Field(max_length=200)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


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


class RubricIn(Strict):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=300)


class SpaceIn(Strict):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=400)
    persona: str = Field(default="", max_length=2000)
    modes: list[ModeKey] = Field(min_length=1, max_length=6)
    default_mode: ModeKey | None = None
    rubric: list[RubricIn] = Field(default_factory=list, max_length=8)
    focus_areas: list[str] = Field(default_factory=list, max_length=20)
    context_label: str = Field(default="", max_length=200)
    turn_model: str = Field(default="", pattern=MODEL)
    report_model: str = Field(default="", pattern=MODEL)
    color: int = Field(default=0, ge=0, le=7)


class SpacePatch(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=400)
    persona: str | None = Field(default=None, max_length=2000)
    modes: list[ModeKey] | None = Field(default=None, min_length=1, max_length=6)
    default_mode: ModeKey | None = None
    rubric: list[RubricIn] | None = Field(default=None, max_length=8)
    focus_areas: list[str] | None = Field(default=None, max_length=20)
    context_label: str | None = Field(default=None, max_length=200)
    memory: str | None = Field(default=None, max_length=prompts.MAX_MEMORY_CHARS)
    turn_model: str | None = Field(default=None, pattern=MODEL)
    report_model: str | None = Field(default=None, pattern=MODEL)
    color: int | None = Field(default=None, ge=0, le=7)
    archived: bool | None = None


class DraftIn(Strict):
    description: str = Field(min_length=3, max_length=500)


ResourceKind = Literal["", "cv"]


class ResourceIn(Strict):
    title: str = Field(default="", max_length=200)
    text: str = Field(min_length=1, max_length=200_000)
    use_by_default: bool = True
    kind: ResourceKind = ""  # "cv": this interview's CV (replaces the one it had)


class ResourcePatch(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    text: str | None = Field(default=None, min_length=1, max_length=200_000)
    use_by_default: bool | None = None
    general: bool | None = None  # generally useful: found first in the library
    kind: ResourceKind | None = None


class RoleIn(Strict):
    company: str = Field(default="", max_length=120)
    title: str = Field(default="", max_length=150)
    details: str = Field(default="", max_length=4000)
    copy_ids: list[int] = Field(default_factory=list, max_length=30)  # library resources to copy in
    covr_application_id: int | None = Field(default=None, ge=1)     # make it from a Covr application
    with_cv: bool = True  # start with your latest CV
    file_session_id: int | None = Field(default=None, ge=1)          # file this practice session under it


class RolePatch(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    details: str | None = Field(default=None, max_length=4000)
    archived: bool | None = None


class CompanyPatch(Strict):
    name: str = Field(min_length=1, max_length=120)


class CopyIn(Strict):
    resource_id: int
    kind: ResourceKind | None = None  # None: as the original


class GenerateIn(Strict):
    replace: bool = False  # regenerate: replace the questions you haven't answered
    answered: Literal["keep", "save", "remove"] = "keep"  # what regenerating does with answered ones


class PrepIn(Strict):
    question: str = Field(min_length=3, max_length=400)


class PrepPatch(Strict):
    question: str | None = Field(default=None, min_length=3, max_length=400)
    bullets: str | None = Field(default=None, max_length=6000)


class FileSessionIn(Strict):
    role_id: int | None = None  # None = not filed under an interview


class FileIn(Strict):
    filename: str = Field(min_length=1, max_length=200)
    data_base64: str = Field(min_length=1, max_length=21_000_000)
    title: str = Field(default="", max_length=200)
    use_by_default: bool = True
    kind: ResourceKind = ""


class SessionIn(Strict):
    space_id: int
    mode: ModeKey
    focus: list[str] = Field(default_factory=list, max_length=20)
    resource_ids: list[int] = Field(default_factory=list, max_length=50)
    context: str = Field(default="", max_length=2000)
    length: int = Field(default=6, ge=1, le=60)
    difficulty: Literal["gentle", "realistic", "tough"] = "realistic"
    feedback: Literal["as_you_go", "end"] = "as_you_go"
    covr_application_id: int | None = Field(default=None, ge=1)  # started from a Covr application
    covr_label: str = Field(default="", max_length=200)
    role_id: int | None = None  # Interview prep: practise for this company and role
    use_prep: bool = True       # bring the role's prepared questions (and your bullets, for the report)
    prep_seconds: int | None = Field(default=None, ge=5, le=300)     # one-way mode; None = as last time
    answer_seconds: int | None = Field(default=None, ge=15, le=600)
    rerecord: bool | None = None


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


class VoiceStartIn(Strict):
    session_id: int


class VoiceIdIn(Strict):
    id: str = Field(pattern=r"^[a-f0-9]{12}$")


class EndIn(Strict):
    report: bool = True


class TurnPatch(Strict):
    text: str = Field(max_length=20_000)


class CompanyIn(Strict):
    space_id: int
    company_number: str = Field(pattern=informant.COMPANY_NUMBER_RX)
    role_id: int | None = None  # add the research to this interview's resources


class LookupIn(CompanyIn):
    website: str = Field(default="", max_length=300, pattern=r"^(https?://\S+)?$")


class CovrImportIn(Strict):
    space_id: int
    application_id: int = Field(ge=1)
    role_id: int | None = None


class CovrSendItem(Strict):
    item: int = Field(ge=1, le=200)
    question: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=4000)


class CovrSendIn(Strict):
    items: list[CovrSendItem] = Field(min_length=1, max_length=50)
    scope: Literal["general", "application"] = "general"
    application_id: int | None = Field(default=None, ge=1)


class NoteItem(Strict):
    segment_idx: int | None = Field(default=None, ge=1, le=200)  # None = the whole session
    topic: str = Field(min_length=1, max_length=120)


class NotesIn(Strict):
    items: list[NoteItem] = Field(min_length=1, max_length=50)


class SpeakIn(Strict):
    engine: Literal["piper", "phonon"] = "piper"
    text: str = Field(min_length=1, max_length=2000)
    voice: str = Field(pattern=ANY_VOICE)
    rate: float = Field(default=1.0, ge=0.7, le=1.4)


class VoiceIdOnly(Strict):
    engine: Literal["piper", "phonon"] = "piper"
    voice: str = Field(pattern=ANY_VOICE)


class AskIn(Strict):
    question: str = Field(min_length=2, max_length=1000)


class OpenIn(Strict):
    path: str = Field(min_length=1, max_length=600)
    reveal: bool = False


class SessionPatch(Strict):
    title: str = Field(min_length=1, max_length=120)


def _decode(b64: str) -> bytes:
    try:
        return base64.b64decode(b64.split(",", 1)[-1], validate=False)
    except (binascii.Error, ValueError) as e:
        raise HTTPException(422, "The file couldn't be decoded.") from e


KEEP_DAYS = 14  # recordings of sessions never reported go after this long (unless you keep recordings)


def default_opener(path: Path, reveal: bool) -> None:
    """Open a saved transcript, or show it in Explorer. An argument list, never a shell."""
    if sys.platform == "win32":
        if reveal:
            subprocess.Popen(["explorer", f"/select,{path}"])  # noqa: S603,S607
        else:
            os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(path.parent if reveal else path)])  # noqa: S603,S607


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[\w']+", text.lower().replace("’", "'")))


def checked_quotes(quotes: list[dict[str, Any]], turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep only quotes that really are in the transcript (fixing the turn number if it's wrong)."""
    texts = {t["idx"]: _norm(t.get("text") or "") for t in turns}
    out = []
    for q in quotes:
        n = _norm(q.get("quote") or "")
        if len(n) < 3:
            continue
        turn = q.get("turn") if n in texts.get(q.get("turn"), "") else next((i for i, t in texts.items() if n in t), None)
        if turn is not None and not any(o["turn"] == turn and o["quote"] == q["quote"] for o in out):
            out.append({"turn": turn, "quote": q["quote"].strip()})
    return out


def create_app(store: Store, *, token: str, origins: list[str] | None = None, docs: bool = False,
               static_dir: Path | None = None, complete=None, jobs: Jobs | None = None, live: Live | None = None,
               speech: voice.Voice | None = None, covr_app: covr.Covr | None = None, piper: tts.Piper | None = None,
               phonon: tts.Phonon | None = None, opener=None, informant_app: informant.Informant | None = None, audio: voice.AudioStore | None = None):
    """`complete`: the structured Claude call (claude.complete; tests pass a fake). `live`: the live-call
    manager (tests pass one with a fake conversation factory). `speech`: microphone + Whisper (tests pass
    one with a fake microphone and transcriber). `covr_app` / `informant_app`: Covr's and The Informant's CLIs
    (tests pass them with fake runners)."""
    complete_fn = complete or claude.complete
    job_runner = jobs or Jobs()
    calls = live or Live(store)
    mic = speech or voice.Voice(shadow=ShadowLog(paths.data_dir() / LOG_NAME))
    engines: dict[str, tts.Engine] = {"phonon": phonon or tts.Phonon(), "piper": piper or tts.Piper()}
    open_fn = opener or default_opener
    audio_store = audio or voice.AudioStore(paths.data_dir() / "audio")

    def transcript_dir() -> Path:
        d = store.settings().get("transcript_dir") or ""
        return Path(d) if d else paths.default_transcript_dir()
    cv_link = covr_app or covr.Covr(lambda: covr.folder(store.settings().get("covr_dir") or ""))
    inf = informant_app or informant.Informant(lambda: informant.folder(store.settings().get("informant_dir") or ""))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        mic.cancel()
        calls.close_all()
        store.close()

    app = FastAPI(title="Questioner API", version=version("questioner"), lifespan=lifespan,
                  docs_url="/docs" if docs else None, redoc_url=None, openapi_url="/openapi.json" if docs else None)

    def space_or_404(space_id: int) -> dict[str, Any]:
        s = store.space(space_id)
        if not s:
            raise HTTPException(404, "No such space.")
        return s

    def role_or_404(role_id: int) -> dict[str, Any]:
        r = store.role(role_id)
        if not r:
            raise HTTPException(404, "No such interview.")
        return r

    def resource_or_404(res_id: int) -> dict[str, Any]:
        r = store.resource(res_id)
        if not r:
            raise HTTPException(404, "No such resource.")
        return r

    def session_or_404(session_id: int) -> dict[str, Any]:
        s = store.session(session_id)
        if not s:
            raise HTTPException(404, "No such session.")
        return s

    def submit(kind: str, label: str, work, *, lane: str = "write", session_id: int | None = None) -> dict[str, Any]:
        try:
            return {"job": job_runner.submit(kind, label, work, lane=lane, session_id=session_id)}
        except QueueFull as e:
            raise HTTPException(429, str(e)) from e

    def drop_recording(session_id: int) -> None:
        rec = mic.current
        if rec and rec.session_id == session_id:
            mic.cancel(rec.id)

    def heard_done(turn_id: int):
        """Store a re-check's result unless you corrected the answer yourself (it clears Claude's fixes)."""
        def done(h: voice.Heard) -> None:
            t = store.turn(turn_id)
            if t and not t["edited"] and h.text:
                store.update_turn(turn_id, {"text": h.text, "heard_by": h.model, "doubts": h.doubts, "heard": "",
                                            "fixes": []})
        return done

    def keep_answer(rec_id: str, session_id: int, turn_id: int) -> None:
        """A spoken answer was stored as a turn: keep its audio (on this PC, until the report unless you keep
        recordings) and re-check it with the accurate model."""
        rec = mic.take(rec_id)
        if rec is None:
            return
        try:
            audio_store.save(session_id, turn_id, rec.audio)
        except OSError:
            pass  # a full disk mustn't stop the call
        if store.settings().get("polish", True):
            mic.polish(rec, heard_done(turn_id))

    def session_vocab(s: dict[str, Any]) -> str:
        setup = s.get("setup") or {}
        return voice.vocabulary(" ".join([setup.get("context", ""), *(setup.get("focus") or [])]),
                                *(r["text"][:20_000] for r in report.session_resources(store, s)),
                                own=store.settings().get("my_words", ""))

    def purge_audio() -> None:
        """Recordings go once the report is written (unless you keep them), and after KEEP_DAYS regardless
        of the report if you don't keep them. Recordings of deleted sessions always go."""
        keep = bool(store.settings().get("keep_audio"))
        for sid in audio_store.sessions():
            s = store.session(sid)
            folder = audio_store.folder / str(sid)
            old = (time.time() - folder.stat().st_mtime) > KEEP_DAYS * 86400
            if not s or (not keep and (s["status"] == "reported" or old)):
                audio_store.delete_session(sid)

    purge_audio()

    def session_detail(s: dict[str, Any]) -> dict[str, Any]:
        return {"session": s, "turns": store.turns(s["id"]), "segments": store.segments(s["id"]),
                "busy": calls.busy(s["id"]), "polishing": mic.polisher.busy(s["id"]),
                "audio_turns": sorted(audio_store.turn_ids(s["id"])), "jobs": job_runner.recent(s["id"])[:5],
                "covr_exports": store.covr_exports(s["id"]), "notes_exports": store.notes_exports(s["id"]),
                "questions": store.questions(s["id"]),
                "space": store.space(s["space_id"]) if s.get("space_id") else None}

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "app": APP_ID, "version": version("questioner")}

    # -- status & settings ---------------------------------------------------------------------
    @app.get("/api/status")
    def status() -> dict[str, Any]:
        """Cheap: the UI polls it to notice changes made by background jobs."""
        s = store.settings()
        counts = store.one("SELECT (SELECT COUNT(*) FROM spaces WHERE archived = 0) AS spaces,"
                           " (SELECT COUNT(*) FROM sessions) AS sessions,"
                           " (SELECT COUNT(*) FROM sessions WHERE status = 'live') AS live") or {}
        return {"app": APP_ID, "version": version("questioner"), "revision": store.revision(), "counts": counts,
                "jobs": job_runner.active(), "settings": s,
                "turn_model": claude.choose_turn_model(s.get("turn_model")),
                "report_model": claude.choose_model(s.get("report_model")), "hub_model": claude.hub_model(),
                "open_session": store.meta("open_session") or None}

    @app.post("/api/open-session/done")
    def open_session_done() -> dict[str, Any]:
        """The UI opened the session the CLI asked for (`questioner prepare`): clear the request."""
        if store.meta("open_session"):
            store.set_meta("open_session", 0)
        return {"ok": True}

    @app.get("/api/progress")
    def get_progress(space_id: int | None = None) -> dict[str, Any]:
        if space_id is not None:
            space_or_404(space_id)
        return progress.progress(store, space_id)

    @app.get("/api/system")
    def system() -> dict[str, Any]:
        return {"claude_cli": claude.find_cli(), "models": [{"id": m, "label": label} for m, label in claude.MODELS],
                "data_dir": str(paths.data_dir()), "default_turn_model": claude.DEFAULT_TURN_MODEL,
                "default_report_model": claude.DEFAULT_MODEL}

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return {"settings": store.settings()}

    @app.put("/api/settings")
    def put_settings(body: SettingsIn) -> dict[str, Any]:
        return {"settings": store.save_settings(body.model_dump(exclude_none=True))}

    @app.get("/api/catalogue")
    def catalogue() -> dict[str, Any]:
        """The modes and options the setup screen offers."""
        return {"modes": [{"key": m.key, "name": m.name, "blurb": m.blurb, "report": m.report, "counts": m.counts}
                          for m in MODES.values()],
                "difficulty": list(DIFFICULTY), "feedback": list(QUIZ_FEEDBACK)}

    # -- spaces --------------------------------------------------------------------------------
    @app.get("/api/spaces")
    def list_spaces() -> dict[str, Any]:
        return {"spaces": store.spaces()}

    @app.post("/api/spaces")
    def add_space(body: SpaceIn) -> dict[str, Any]:
        v = body.model_dump()
        v["rubric"] = [r for r in v["rubric"] if r["name"].strip()]
        v["focus_areas"] = [f.strip()[:80] for f in v["focus_areas"] if f.strip()]
        v["default_mode"] = v["default_mode"] if v["default_mode"] in v["modes"] else v["modes"][0]
        return {"space": store.add_space(v)}

    @app.post("/api/spaces/draft")
    def draft_space(body: DraftIn) -> dict[str, Any]:
        """Claude drafts a new space from a one-line description (returned in the job's result, not saved)."""
        settings = store.settings()

        def work(job: Job) -> dict[str, Any]:
            job.note("Claude is drafting the space…")
            r = complete_fn(prompts.draft_space_system(settings.get("spelling", "british")),
                            f"<description>\n{body.description}\n</description>", prompts.SpaceDraft,
                            model=claude.choose_turn_model(settings.get("turn_model")), feature="draft-space")
            if r.value is None:
                raise JobError(r.error or "Drafting failed.")
            return {"draft": r.value.model_dump()}

        return submit("draft", "Drafting a space", work, lane="research")

    @app.get("/api/spaces/{space_id}")
    def get_space(space_id: int) -> dict[str, Any]:
        s = space_or_404(space_id)
        return {"space": s, "resources": store.resources(space_id), "sessions": store.sessions(space_id, limit=50)}

    @app.put("/api/spaces/{space_id}")
    def put_space(space_id: int, body: SpacePatch) -> dict[str, Any]:
        s = space_or_404(space_id)
        v = body.model_dump(exclude_none=True)
        if "rubric" in v:
            v["rubric"] = [r for r in v["rubric"] if r["name"].strip()]
        if "focus_areas" in v:
            v["focus_areas"] = [f.strip()[:80] for f in v["focus_areas"] if f.strip()]
        modes = v.get("modes", s["modes"])
        if v.get("default_mode", s["default_mode"]) not in modes:
            v["default_mode"] = modes[0]
        return {"space": store.update_space(space_id, v)}

    @app.post("/api/spaces/{space_id}/reset")
    def reset_space(space_id: int) -> dict[str, Any]:
        s = space_or_404(space_id)
        if s["key"] not in BUILTIN_BY_KEY:
            raise HTTPException(422, "Only built-in spaces can be reset.")
        return {"space": store.reset_space(space_id)}

    @app.post("/api/spaces/{space_id}/copy")
    def copy_space(space_id: int) -> dict[str, Any]:
        """Your own copy of a space (with its resources; memory and sessions stay with the original)."""
        s = space_or_404(space_id)
        v = {k: s[k] for k in ("description", "persona", "modes", "default_mode", "rubric", "focus_areas",
                               "context_label", "turn_model", "report_model", "color")}
        v["name"] = f"{s['name']} (copy)"[:60]
        v["modes"] = [m for m in v["modes"] if m != one_way.MODE] or ["interview"]  # Interview prep only
        v["default_mode"] = v["default_mode"] if v["default_mode"] in v["modes"] else v["modes"][0]
        new = store.add_space(v)
        for r in store.resources(space_id):
            store.add_resource(new["id"], r["title"], r["text"], filename=r["filename"], use_by_default=r["use_by_default"])
        return {"space": store.space(new["id"])}

    @app.delete("/api/spaces/{space_id}")
    def delete_space(space_id: int) -> dict[str, Any]:
        s = space_or_404(space_id)
        if s["builtin"]:
            raise HTTPException(422, "Built-in spaces can be hidden, not deleted.")
        store.delete_space(space_id)
        return {"ok": True}

    # -- resources -----------------------------------------------------------------------------
    @app.post("/api/spaces/{space_id}/resources")
    def add_resource(space_id: int, body: ResourceIn) -> dict[str, Any]:
        space_or_404(space_id)
        title = body.title.strip() or body.text.strip().splitlines()[0][:60]
        return {"resource": store.add_resource(space_id, title, body.text.strip(), use_by_default=body.use_by_default)}

    @app.post("/api/spaces/{space_id}/resources/upload")
    def upload_resource(space_id: int, body: FileIn) -> dict[str, Any]:
        space_or_404(space_id)
        try:
            text = extract.text_from_file(body.filename, _decode(body.data_base64))
        except extract.ExtractError as e:
            raise HTTPException(422, str(e)) from e
        title = body.title.strip() or Path(body.filename).stem
        return {"resource": store.add_resource(space_id, title, text, filename=body.filename,
                                               use_by_default=body.use_by_default)}

    @app.put("/api/resources/{res_id}")
    def put_resource(res_id: int, body: ResourcePatch) -> dict[str, Any]:
        res = resource_or_404(res_id)
        v = body.model_dump(exclude_none=True)
        if v.get("kind") == "cv" and res.get("role_id"):
            interviews.set_cv(store, res["role_id"], resource_id=res_id)  # an interview has one CV
        return {"resource": store.update_resource(res_id, v)}

    @app.delete("/api/resources/{res_id}")
    def delete_resource(res_id: int) -> dict[str, Any]:
        resource_or_404(res_id)
        store.delete_resource(res_id)
        return {"ok": True}

    # -- sessions ------------------------------------------------------------------------------
    @app.get("/api/sessions")
    def list_sessions(space_id: int | None = None) -> dict[str, Any]:
        return {"sessions": store.sessions(space_id)}

    @app.post("/api/sessions")
    def start_session(body: SessionIn) -> dict[str, Any]:
        space = space_or_404(body.space_id)
        if body.role_id is not None:
            role_or_404(body.role_id)
        try:
            s = actions.create_session(store, space, body.mode, body.model_dump(exclude={"space_id", "mode"}))
        except actions.ActionError as e:
            raise HTTPException(422, str(e)) from e
        if s["mode"] != one_way.MODE:  # one-way has no live call
            calls.warm(s)
        out = session_detail(s)
        if body.role_id is not None:
            # Your prepared answers go to Notes as you start practising (new and changed ones only).
            try:
                out["notes"] = interviews.send_notes(store, body.role_id)
            except (OSError, interviews.InterviewError) as e:
                out["notes"] = {"available": True, "sent": 0, "reason": f"Couldn't save to Notes: {e}"}
        return out

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: int) -> dict[str, Any]:
        return session_detail(session_or_404(session_id))

    @app.put("/api/sessions/{session_id}")
    def put_session(session_id: int, body: SessionPatch) -> dict[str, Any]:
        session_or_404(session_id)
        return {"session": store.update_session(session_id, {"title": body.title.strip()})}

    @app.post("/api/sessions/{session_id}/file")
    def file_session(session_id: int, body: FileSessionIn) -> dict[str, Any]:
        """File a practice interview under a company and role (or take it out again)."""
        session_or_404(session_id)
        if body.role_id is not None:
            role_or_404(body.role_id)
        return {"session": store.update_session(session_id, {"role_id": body.role_id})}

    # -- Interview prep: companies, roles, their resources and likely questions ---------------------
    def iv_space() -> dict[str, Any]:
        s = interviews.interview_space(store)
        if not s:
            raise HTTPException(404, "The Interview prep space is missing.")
        return s

    def role_detail(role_id: int) -> dict[str, Any]:
        role = role_or_404(role_id)
        notes_on = notes.inbox() is not None
        questions = store.prep_questions(role_id)
        cv = interviews.role_cv(store, role_id)
        return {"role": role, "resources": store.role_resources(role_id), "questions": questions,
                "cv": interviews.cv_summary(cv),
                # The CV to offer when this interview has none: your latest, from another interview.
                "latest_cv": None if cv else interviews.cv_summary(
                    interviews.latest_cv(store, iv_space()["id"], not_role=role_id)),
                "stale": interviews.questions_stale(store, role_id, questions),
                "sessions": store.role_sessions(role_id), "generating": role_id in generating,
                "notes": {"available": notes_on, "topic": interviews.notes_topic(role),
                          "pending": len(interviews.pending_notes(store, role_id)),
                          "reason": "" if notes_on else "Saving to Notes works when Questioner runs inside Orpheus."}}

    generating: set[int] = set()

    @app.get("/api/interviews")
    def list_interviews() -> dict[str, Any]:
        space = iv_space()
        return {"space_id": space["id"], "companies": store.companies(), "unfiled": store.unfiled_sessions(space["id"]),
                "cv": interviews.cv_summary(interviews.latest_cv(store, space["id"]))}

    @app.post("/api/roles")
    def add_role(body: RoleIn) -> dict[str, Any]:
        """A new interview: a role at a company (new or existing), optionally from a Covr application."""
        iv_space()
        try:
            if body.covr_application_id:
                role = covr_call(actions.role_from_covr, store, cv_link, body.covr_application_id, body.details,
                                 body.copy_ids, with_cv=body.with_cv)
            else:
                role = interviews.create_role(store, body.company, body.title, body.details, copy_ids=body.copy_ids,
                                              with_cv=body.with_cv)
        except (actions.ActionError, interviews.InterviewError) as e:
            raise HTTPException(422, str(e)) from e
        if body.file_session_id and store.session(body.file_session_id):
            store.update_session(body.file_session_id, {"role_id": role["id"]})
        return role_detail(role["id"])

    @app.get("/api/roles/{role_id}")
    def get_role(role_id: int) -> dict[str, Any]:
        return role_detail(role_id)

    @app.put("/api/roles/{role_id}")
    def put_role(role_id: int, body: RolePatch) -> dict[str, Any]:
        role_or_404(role_id)
        store.update_role(role_id, body.model_dump(exclude_none=True))
        return role_detail(role_id)

    @app.delete("/api/roles/{role_id}")
    def delete_role(role_id: int) -> dict[str, Any]:
        """The role, its resources and questions go; its practice interviews stay (unfiled)."""
        role = role_or_404(role_id)
        store.delete_role(role_id)
        if not any(c["id"] == role["company_id"] and c["roles"] for c in store.companies()):
            store.delete_company(role["company_id"])
        return {"ok": True}

    @app.put("/api/companies/{company_id}")
    def put_company(company_id: int, body: CompanyPatch) -> dict[str, Any]:
        if not store.company(company_id):
            raise HTTPException(404, "No such company.")
        other = store.company_named(body.name)
        if other and other["id"] != company_id:
            raise HTTPException(409, f"There's already a company called {other['name']}.")
        return {"company": store.update_company(company_id, {"name": " ".join(body.name.split())})}

    @app.post("/api/roles/{role_id}/resources")
    def add_role_resource(role_id: int, body: ResourceIn) -> dict[str, Any]:
        role_or_404(role_id)
        title = body.title.strip() or body.text.strip().splitlines()[0][:60]
        if body.kind == "cv":
            return {"resource": interviews.set_cv(store, role_id, title=body.title or "CV", text=body.text)}
        return {"resource": store.add_resource(iv_space()["id"], title, body.text.strip(),
                                               use_by_default=body.use_by_default, role_id=role_id)}

    @app.post("/api/roles/{role_id}/resources/upload")
    def upload_role_resource(role_id: int, body: FileIn) -> dict[str, Any]:
        role_or_404(role_id)
        try:
            text = extract.text_from_file(body.filename, _decode(body.data_base64))
        except extract.ExtractError as e:
            raise HTTPException(422, str(e)) from e
        title = body.title.strip() or Path(body.filename).stem
        if body.kind == "cv":
            return {"resource": interviews.set_cv(store, role_id, title=title, text=text, filename=body.filename)}
        return {"resource": store.add_resource(iv_space()["id"], title, text, filename=body.filename,
                                               use_by_default=body.use_by_default, role_id=role_id)}

    @app.post("/api/roles/{role_id}/resources/copy")
    def copy_role_resource(role_id: int, body: CopyIn) -> dict[str, Any]:
        """Copy a resource from the library (another interview, or a generally useful one) into this role."""
        role_or_404(role_id)
        res = resource_or_404(body.resource_id)
        if res["space_id"] != iv_space()["id"]:
            raise HTTPException(422, "Only Interview prep resources can be added here.")
        return {"resource": interviews.copy_resource(store, res, role_id, kind=body.kind)}

    @app.get("/api/library")
    def library(q: str = "", role_id: int | None = None) -> dict[str, Any]:
        """Interview prep resources to add from: generally useful first, then newest; searched by title,
        company, role or text."""
        return {"resources": store.library(iv_space()["id"], q.strip()[:120], exclude_role=role_id)}

    @app.post("/api/roles/{role_id}/questions/generate")
    def generate_questions(role_id: int, body: GenerateIn | None = None) -> dict[str, Any]:
        """Claude lists the likely questions (15 the first time, 8 more after that). With replace, the new list
        replaces the questions you haven't answered; answered ones are kept, saved to Notes and removed, or
        removed."""
        role_or_404(role_id)
        body = body or GenerateIn()
        if role_id in generating:
            raise HTTPException(409, "Claude is already working on this interview's questions.")
        plan = None
        if body.replace:
            if body.answered == "save":
                try:
                    sent = interviews.send_notes(store, role_id)
                except OSError as e:
                    raise HTTPException(502, f"Couldn't save to Notes, so nothing was removed: {e}") from e
                if not sent["available"]:
                    raise HTTPException(409, sent["reason"])
            plan = interviews.replace_plan(store, role_id, body.answered)
        generating.add(role_id)

        def work(job: Job) -> dict[str, Any]:
            try:
                return interviews.generate(store, complete_fn, role_id, job=job, replace=plan)
            finally:
                generating.discard(role_id)

        try:
            return submit("prep", "Working out the likely questions", work, lane="research")
        except HTTPException:
            generating.discard(role_id)
            raise

    @app.post("/api/roles/{role_id}/questions")
    def add_prep(role_id: int, body: PrepIn) -> dict[str, Any]:
        role_or_404(role_id)
        return {"question": store.add_prep_question(role_id, " ".join(body.question.split()), mine=True)}

    @app.put("/api/prep/{qid}")
    def put_prep(qid: int, body: PrepPatch) -> dict[str, Any]:
        if not store.prep_question(qid):
            raise HTTPException(404, "No such question.")
        v = body.model_dump(exclude_none=True)
        if "question" in v:
            v["question"] = " ".join(v["question"].split())
        return {"question": store.update_prep_question(qid, v)}

    @app.delete("/api/prep/{qid}")
    def delete_prep(qid: int) -> dict[str, Any]:
        store.delete_prep_question(qid)
        return {"ok": True}

    @app.post("/api/roles/{role_id}/notes")
    def role_notes(role_id: int) -> dict[str, Any]:
        """Send new and changed answers to Orpheus Notes (one note per role)."""
        role_or_404(role_id)
        try:
            return interviews.send_notes(store, role_id)
        except OSError as e:
            raise HTTPException(502, f"Couldn't save to Notes: {e}") from e

    @app.post("/api/sessions/{session_id}/turn")
    def turn(session_id: int, body: TurnIn) -> StreamingResponse:
        """One turn, streamed as NDJSON events (see live.py)."""
        s = session_or_404(session_id)
        if s["status"] != "live":
            raise HTTPException(409, "This session has ended.")
        if s["mode"] == one_way.MODE:
            raise HTTPException(409, "One-way practice has no live call.")
        if body.kind == "speech" and not body.text.strip():
            raise HTTPException(422, "Say or type something first.")
        try:
            events = calls.turn(s, kind=body.kind, text=body.text, spoken=body.spoken, audio_ms=body.audio_ms,
                                lead_ms=body.lead_ms)
        except Busy as e:
            raise HTTPException(409, str(e)) from e

        def lines() -> Iterator[bytes]:
            for ev in events:
                if ev["type"] == "user" and body.recording_id:
                    keep_answer(body.recording_id, session_id, ev["turn"]["id"])
                yield (json.dumps(ev) + "\n").encode()

        return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/sessions/{session_id}/answer")
    def answer(session_id: int, body: AnswerIn) -> dict[str, Any]:
        """One-way practice: store a question and your answer. Claude isn't called."""
        s = session_or_404(session_id)
        if s["status"] != "live":
            raise HTTPException(409, "This session has ended.")
        try:
            turns = one_way.record_answer(store, s, body.question, text=body.text, spoken=body.spoken,
                                          audio_ms=body.audio_ms, lead_ms=body.lead_ms, used_ms=body.used_ms)
        except one_way.OneWayError as e:
            raise HTTPException(409, str(e)) from e
        if body.recording_id:
            keep_answer(body.recording_id, session_id, turns[1]["id"])
        return {"turns": turns}

    # -- the transcript's accuracy: fixes, re-checks from recordings, playback ---------------------
    @app.post("/api/sessions/{session_id}/transcript/fix")
    def transcript_fix(session_id: int) -> dict[str, Any]:
        """Claude looks for words the speech model clearly mis-heard and fixes them (each can be undone)."""
        s = session_or_404(session_id)
        if s["status"] == "live":
            raise HTTPException(409, "End the session first.")

        def work(job: Job) -> dict[str, Any]:
            if mic.polisher.busy(session_id):
                job.note("Waiting for the re-check of your answers…")
                mic.polisher.wait(session_id)
            return fixes.run(store, complete_fn, session_id, force=True, job=job)

        return submit("fix", "Fixing mis-heard words", work, lane="research", session_id=session_id)

    @app.delete("/api/turns/{turn_id}/fixes/{n}")
    def undo_fix(turn_id: int, n: int) -> dict[str, Any]:
        if not store.turn(turn_id):
            raise HTTPException(404, "No such turn.")
        try:
            return {"turn": fixes.undo(store, turn_id, n)}
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/sessions/{session_id}/transcript/recheck")
    def transcript_recheck(session_id: int) -> dict[str, Any]:
        """Transcribe the kept recordings again (after changing the model or your words), then fix."""
        s = session_or_404(session_id)
        if s["status"] == "live":
            raise HTTPException(409, "End the session first.")
        ids = audio_store.turn_ids(session_id)
        if not ids:
            raise HTTPException(409, "No recordings are kept for this session.")
        settings = store.settings()
        vocab = session_vocab(s)

        def work(job: Job) -> dict[str, Any]:
            t = mic.polisher.transcriber
            t.set_model(settings.get("recheck_model") or voice.POLISH_MODEL)
            mic.polisher.wait(session_id)
            done = 0
            for turn_row in store.turns(session_id):
                if job.cancel.is_set():
                    break
                if turn_row["id"] not in ids or turn_row["speaker"] != "you" or turn_row["edited"]:
                    continue
                phrases = audio_store.load(session_id, turn_row["id"])
                if not phrases:
                    continue
                job.note(f"Listening to T{turn_row['idx']} again with {t.model_name}…")
                heard = voice.hear(t, phrases, vocab)
                if heard:
                    heard_done(turn_row["id"])(heard)
                    done += 1
            out: dict[str, Any] = {"rechecked": done}
            if settings.get("fix_transcript", True) and done:
                try:
                    out.update(fixes.run(store, complete_fn, session_id, job=job))
                except JobError as e:
                    job.note(f"Skipped fixing mis-heard words: {e}")
            return out

        return submit("recheck", "Re-checking your answers from the recordings", work, session_id=session_id)

    @app.get("/api/turns/{turn_id}/audio")
    def turn_audio(turn_id: int) -> Response:
        t = store.turn(turn_id)
        data = audio_store.bytes(t["session_id"], turn_id) if t else None
        if not data:
            raise HTTPException(404, "No recording is kept for this answer.")
        return Response(data, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.put("/api/turns/{turn_id}")
    def put_turn(turn_id: int, body: TurnPatch) -> dict[str, Any]:
        """Correct the transcript of one of your turns (speech recognition gets words wrong)."""
        t = store.turn(turn_id)
        if not t:
            raise HTTPException(404, "No such turn.")
        if t["speaker"] != "you":
            raise HTTPException(422, "Only your own turns can be corrected.")
        return {"turn": store.update_turn(turn_id, {"text": body.text.strip(), "edited": 1})}

    def report_job(session_id: int) -> dict[str, Any]:
        def work(job: Job) -> dict[str, Any]:
            if mic.polisher.busy(session_id):
                job.note("Re-checking your spoken answers…")
                mic.polisher.wait(session_id)
            if store.settings().get("fix_transcript", True):
                try:
                    fixes.run(store, complete_fn, session_id, job=job)
                except JobError as e:
                    job.note(f"Skipped fixing mis-heard words: {e}")
            out = report.build(store, complete_fn, session_id, job)
            if not store.settings().get("keep_audio"):
                audio_store.delete_session(session_id)
            return out

        return submit("report", "Writing your report", work, session_id=session_id)

    @app.post("/api/sessions/{session_id}/end")
    def end_session(session_id: int, body: EndIn) -> dict[str, Any]:
        s = session_or_404(session_id)
        if calls.busy(session_id):
            raise HTTPException(409, "Claude is still answering; end the session when it has finished.")
        drop_recording(session_id)
        calls.close(session_id)
        if s["status"] == "live":
            s = store.update_session(session_id, {"status": "ended", "ended_at": now()}) or s
        out = session_detail(s)
        if body.report and s["status"] == "ended":
            out.update(report_job(session_id))
        return out

    @app.post("/api/sessions/{session_id}/report")
    def rerun_report(session_id: int) -> dict[str, Any]:
        s = session_or_404(session_id)
        if s["status"] == "live":
            raise HTTPException(409, "End the session first.")
        return report_job(session_id)

    @app.post("/api/sessions/{session_id}/reopen")
    def reopen_session(session_id: int) -> dict[str, Any]:
        """Carry on talking in an ended session (Claude gets the transcript so far)."""
        s = session_or_404(session_id)
        if s["status"] != "live":
            s = store.update_session(session_id, {"status": "live", "ended_at": None}) or s
        return session_detail(s)

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: int) -> dict[str, Any]:
        session_or_404(session_id)
        drop_recording(session_id)
        calls.close(session_id)
        store.delete_session(session_id)
        audio_store.delete_session(session_id)
        return {"ok": True}

    # -- Covr: start from an application, send answers to its memory --------------------------------
    def covr_call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except covr.CovrError as e:
            raise HTTPException(502, str(e)) from e

    @app.get("/api/covr")
    def covr_status() -> dict[str, Any]:
        return cv_link.status()

    @app.get("/api/covr/applications")
    def covr_applications() -> dict[str, Any]:
        return {"applications": covr_call(cv_link.applications)}

    @app.post("/api/covr/import")
    def covr_import(body: CovrImportIn) -> dict[str, Any]:
        """A Covr application's job advert, company research and CV become resources of the space
        (updated in place if imported before), ready to tick for a mock interview."""
        space = space_or_404(body.space_id)
        if body.role_id is not None:
            role_or_404(body.role_id)
        return covr_call(actions.import_covr_application, store, cv_link, space, body.application_id, body.role_id)

    # -- The Informant: company research as a resource ----------------------------------------------
    def informant_call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except informant.InformantError as e:
            raise HTTPException(502, str(e)) from e

    @app.get("/api/informant")
    def informant_status() -> dict[str, Any]:
        return inf.status()

    @app.get("/api/informant/saved")
    def informant_saved(fresh: bool = False) -> dict[str, Any]:
        """Companies The Informant has already researched (its index, newest first)."""
        data = informant_call(inf.saved, fresh=fresh)
        rows = [{k: c.get(k) for k in ("company_number", "name", "status", "website", "description", "sectors",
                                        "generated_at")} | {"title": (c.get("wikipedia") or {}).get("title")
                                                            if isinstance(c.get("wikipedia"), dict) else None}
                for c in data["companies"] if isinstance(c, dict) and c.get("company_number")]
        rows.sort(key=lambda c: str(c.get("generated_at") or ""), reverse=True)
        return {"companies": rows}

    @app.get("/api/informant/search")
    def informant_search(q: str) -> dict[str, Any]:
        """Companies House matches for a name (to research one that isn't saved yet)."""
        q = q.strip()
        if not 2 <= len(q) <= 120:
            raise HTTPException(422, "Type 2 to 120 characters.")
        return {"results": informant_call(inf.search, q)}

    @app.post("/api/informant/use")
    def informant_use(body: CompanyIn) -> dict[str, Any]:
        """A saved profile becomes a resource of the space (updated in place if added before)."""
        space = space_or_404(body.space_id)
        profile = informant_call(inf.profile, body.company_number)
        if not profile:
            raise HTTPException(404, "The Informant has no saved profile for that company.")
        return actions.add_company_research(store, space, profile, body.role_id)

    @app.post("/api/informant/lookup")
    def informant_lookup(body: LookupIn) -> dict[str, Any]:
        """Research a company now (a few minutes), then add it as a resource. One at a time."""
        space = space_or_404(body.space_id)
        ok, why = informant.check(inf.get_dir())
        if not ok:
            raise HTTPException(409, why)
        if any(j["kind"] == "company" for j in job_runner.active()):
            raise HTTPException(409, "A company is already being researched; wait for it to finish.")

        def work(job: Job) -> dict[str, Any]:
            job.note("Starting The Informant (it can take a minute to load)…")
            try:
                result = inf.lookup(body.company_number, website=body.website, progress=job.note, cancel=job.cancel)
            except informant.InformantError as e:
                raise JobError(str(e)) from e
            profile = result.get("profile")
            if not isinstance(profile, dict):
                raise JobError("The Informant returned no profile.")
            return actions.add_company_research(store, space, profile, body.role_id)

        return submit("company", f"Researching company {body.company_number}", work, lane="lookup")

    def answer_items(s: dict[str, Any]) -> list[dict[str, Any]]:
        """The report's answers with the user's exact words (only items where they said something)."""
        rep = s.get("report") or {}
        by_idx = {t["idx"]: t for t in store.turns(s["id"])}
        out = []
        for n, it in enumerate(rep.get("items") or [], 1):
            words = [by_idx[i]["text"].strip() for i in it.get("turns") or []
                     if i in by_idx and by_idx[i]["speaker"] == "you" and by_idx[i]["kind"] == "speech"
                     and by_idx[i]["text"].strip()]
            if words:
                out.append({"item": n, "prompt": it.get("prompt", ""), "general_question": it.get("general_question", ""),
                            "words": "\n\n".join(words)})
        return out

    @app.post("/api/sessions/{session_id}/covr/draft")
    def covr_draft(session_id: int) -> dict[str, Any]:
        """Claude tidies each answer into a memory entry (nothing invented, no placeholders), for review."""
        s = session_or_404(session_id)
        if not s.get("report"):
            raise HTTPException(409, "Write the report first.")
        if MODES[s["mode"]].report != "answers":
            raise HTTPException(422, "Only question-and-answer sessions (interviews, pitches) can go to Covr.")
        items = answer_items(s)
        if not items:
            raise HTTPException(422, "There are no answers to send.")
        space = store.space(s["space_id"]) if s.get("space_id") else None
        settings = store.settings()
        model = claude.choose_model((space or {}).get("report_model") or settings.get("report_model"))

        def work(job: Job) -> dict[str, Any]:
            job.note(f"Claude is writing up your answers with {model.replace('claude-', '')}…")
            r = complete_fn(prompts.covr_draft_system(settings.get("spelling", "british")), prompts.covr_draft_user(items),
                            prompts.CovrDraft, model=model, feature="covr-draft")
            if r.value is None:
                raise JobError(r.error or "Drafting failed.")
            valid = {i["item"] for i in items}
            answers = [a.model_dump() for a in r.value.answers if a.item in valid and a.answer.strip()]
            store.update_session(session_id, {"covr_draft": {"answers": answers, "model": model, "generated_at": now()}})
            return {"session_id": session_id, "answers": len(answers)}

        return submit("covr-draft", "Writing up answers for Covr", work, session_id=session_id)

    @app.post("/api/sessions/{session_id}/covr/send")
    def covr_send(session_id: int, body: CovrSendIn) -> dict[str, Any]:
        """Add the reviewed answers to Covr's memory (source "practice"). Each answer goes once."""
        s = session_or_404(session_id)
        if body.scope == "application" and not body.application_id:
            raise HTTPException(422, "Pick the Covr application these answers are for.")
        sent = {e["item"] for e in store.covr_exports(session_id)}
        again = sorted({i.item for i in body.items} & sent)
        if again:
            raise HTTPException(409, f"Already sent to Covr: answer {', '.join(map(str, again))}.")
        if len({i.item for i in body.items}) != len(body.items):
            raise HTTPException(422, "Each answer can only be sent once.")
        app_id = body.application_id if body.scope == "application" else None
        facts = [{"question": i.question.strip(), "answer": i.answer.strip(), "scope": body.scope,
                  **({"application_id": app_id} if app_id else {})} for i in body.items]
        added = covr_call(cv_link.add_facts, facts)
        for i, f in zip(body.items, added + [{}] * (len(body.items) - len(added)), strict=True):
            store.add_covr_export(session_id, i.item, i.question.strip(), i.answer.strip(), scope=body.scope,
                                  application_id=app_id, fact_id=f.get("id"))
        return {"covr_exports": store.covr_exports(s["id"])}

    # -- transcripts: search, save as a file, ask about a session ------------------------------------
    @app.get("/api/transcripts")
    def search_transcripts(q: str = "", space_id: int | None = None) -> dict[str, Any]:
        """Sessions whose transcript contains every word of `q`, with the matching turns."""
        return {"results": transcripts.search(store, q[:200], space_id)}

    @app.post("/api/sessions/{session_id}/transcript/save")
    def save_transcript(session_id: int) -> dict[str, Any]:
        s = session_or_404(session_id)
        text = transcripts.markdown(s, store.turns(session_id), name=store.settings().get("name", ""))
        try:
            path = transcripts.save(transcript_dir(), transcripts.filename(s), text)
        except OSError as e:
            raise HTTPException(500, f"Couldn't save the transcript: {e}") from e
        return {"path": str(path), "folder": str(path.parent)}

    @app.post("/api/open")
    def open_path(body: OpenIn) -> dict[str, Any]:
        """Open a transcript Questioner saved (or show it in its folder). Only files inside that folder."""
        folder = transcript_dir().resolve()
        try:
            path = Path(body.path).resolve()
        except OSError as e:
            raise HTTPException(422, "Not a valid path.") from e
        if folder not in path.parents or not path.is_file():
            raise HTTPException(403, "Only transcripts saved by Questioner can be opened.")
        open_fn(path, body.reveal)
        return {"ok": True}

    @app.post("/api/sessions/{session_id}/ask")
    def ask(session_id: int, body: AskIn) -> dict[str, Any]:
        """A question about how the session went, answered by Claude from the transcript, report and
        measured delivery. The answer (with quotes checked against the transcript) is stored."""
        s = session_or_404(session_id)
        turns = store.turns(session_id)
        if not any(t["speaker"] == "you" and (t.get("text") or "").strip() for t in turns):
            raise HTTPException(422, "There's nothing of yours in this transcript to ask about yet.")
        if any(j["kind"] == "ask" and j["state"] in ("queued", "running") for j in job_runner.recent(session_id)):
            raise HTTPException(409, "Claude is still answering your last question.")
        space = store.space(s["space_id"]) if s.get("space_id") else None
        settings = store.settings()
        model = claude.choose_turn_model((space or {}).get("turn_model"), settings.get("turn_model"))
        question = body.question.strip()

        def work(job: Job) -> dict[str, Any]:
            job.note("Claude is reading the transcript…")
            history = [h for h in store.questions(session_id) if h["answer"]]
            r = complete_fn(prompts.ask_system(space, s["mode"], settings.get("spelling", "british")),
                            prompts.ask_user(s, turns, measure_delivery(turns), history, question),
                            prompts.SessionAnswer, model=model, feature="ask")
            if r.value is None:
                raise JobError(r.error or "Claude couldn't answer.")
            quotes = checked_quotes([q.model_dump() for q in r.value.quotes], turns)
            qid = store.add_question(session_id, question, r.value.answer.strip(), quotes, model=model)
            return {"session_id": session_id, "question_id": qid}

        return submit("ask", "Answering your question", work, lane="research", session_id=session_id)

    @app.delete("/api/questions/{question_id}")
    def delete_question(question_id: int) -> dict[str, Any]:
        store.delete_question(question_id)
        return {"ok": True}

    # -- MyHub Notes ----------------------------------------------------------------------------------
    @app.get("/api/notes")
    def notes_status() -> dict[str, Any]:
        return notes.status()

    @app.post("/api/sessions/{session_id}/notes")
    def save_notes(session_id: int, body: NotesIn) -> dict[str, Any]:
        """Each item appends a section to a MyHub note (topic): one topic segment, or the whole session."""
        s = session_or_404(session_id)
        if not s.get("report"):
            raise HTTPException(409, "Write the report first: the topics come from it.")
        if not notes.inbox():
            raise HTTPException(503, notes.status()["reason"])
        segs = {g["idx"]: g for g in store.segments(session_id)}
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
            store.add_notes_export(session_id, idx, topic)
        return {"notes_exports": store.notes_exports(session_id)}

    # -- Claude's voice: Phonon / Piper (local neural voices, tts.py) --------------------------------
    def engine_for(name: str) -> tts.Engine:
        e = engines[name]
        ok, why = e.available()
        if not ok:
            raise HTTPException(503, why)
        return e

    @app.get("/api/tts")
    def tts_info() -> dict[str, Any]:
        return {"engines": [e.info() for e in engines.values()]}

    @app.post("/api/tts/prepare")
    def tts_prepare(body: VoiceIdOnly) -> dict[str, Any]:
        e = engine_for(body.engine)
        try:
            e.prepare(body.voice)
        except tts.TtsError as err:
            raise HTTPException(422, str(err)) from err
        return {"status": e.status(body.voice)}

    @app.post("/api/tts/speak")
    def tts_speak(body: SpeakIn) -> Response:
        """One sentence (or a sample) as a whole WAV."""
        e = engine_for(body.engine)
        try:
            audio = e.synth(body.voice, body.text, body.rate)
        except tts.TtsError as err:
            raise HTTPException(422, str(err)) from err
        return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.post("/api/tts/stream")
    def tts_stream(body: SpeakIn) -> StreamingResponse:
        """One sentence as raw 16-bit mono PCM, sent as it's made (X-Sample-Rate says the rate): the UI
        plays each piece with the Web Audio API as it arrives, so speech starts in a few milliseconds."""
        e = engine_for(body.engine)
        try:
            pcm = e.live(body.voice, body.text, body.rate)
        except tts.TtsError as err:
            raise HTTPException(422, str(err)) from err
        return StreamingResponse(pcm, media_type="application/octet-stream",
                                 headers={"Cache-Control": "no-store", "X-Sample-Rate": str(e.sample_rate)})

    # -- voice: microphone + local speech recognition --------------------------------------------
    @app.get("/api/voice")
    def voice_info() -> dict[str, Any]:
        ok, why = mic.available()
        t = mic.transcriber
        return {"available": ok, "reason": why, "devices": voice.input_devices() if ok else [],
                "models": [{"id": m, "label": label} for m, label in voice.MODELS],
                "model": t.model_name, "model_status": t.status, "model_error": t.error,
                "polish_model": mic.polisher.transcriber.model_name, "polish_status": mic.polisher.transcriber.status,
                "polish_error": mic.polisher.transcriber.error,
                "recheck_models": [{"id": m, "label": label} for m, label in voice.RECHECK_MODELS],
                "models_dir": str(voice.models_dir())}

    @app.post("/api/voice/prepare")
    def voice_prepare() -> dict[str, Any]:
        """Load the speech model in the background (the first time, it downloads)."""
        ok, why = mic.available()
        if not ok:
            raise HTTPException(503, why)
        settings = store.settings()
        mic.polisher.transcriber.set_model(settings.get("recheck_model") or voice.POLISH_MODEL)
        mic.prepare(settings.get("stt_model") or voice.DEFAULT_MODEL, recheck=bool(settings.get("polish", True)))
        return {"model": mic.transcriber.model_name, "model_status": mic.transcriber.status}

    @app.post("/api/voice/start")
    def voice_start(body: VoiceStartIn) -> dict[str, Any]:
        s = session_or_404(body.session_id)
        if s["status"] != "live":
            raise HTTPException(409, "This session has ended.")
        ok, why = mic.available()
        if not ok:
            raise HTTPException(503, why)
        settings = store.settings()
        mic.polisher.transcriber.set_model(settings.get("recheck_model") or voice.POLISH_MODEL)
        vocab = session_vocab(s)
        auto_end, limit_ms = int(settings.get("auto_end_seconds") or voice.AUTO_END_SECONDS), 0
        timed = s["setup"].get(one_way.MODE)
        if timed:  # silence doesn't end a one-way answer; the clock does
            auto_end, limit_ms = 0, timed["answer_seconds"] * 1000
        try:
            rec = mic.start(s["id"], model=settings.get("stt_model") or voice.DEFAULT_MODEL,
                            device=settings.get("input_device") or "", vocab=vocab,
                            auto_end_seconds=auto_end, limit_ms=limit_ms)
        except voice.VoiceError as e:
            raise HTTPException(503, str(e)) from e
        return {"recording": rec.snapshot()}

    @app.get("/api/voice/state")
    def voice_state() -> dict[str, Any]:
        """Polled while recording: level, speaking, silence, the transcript so far."""
        rec = mic.current
        return {"recording": rec.snapshot() if rec else None}

    @app.post("/api/voice/stop")
    def voice_stop(body: VoiceIdIn) -> dict[str, Any]:
        """Stop listening and return the answer's text (transcribing the last phrase first)."""
        try:
            return mic.stop(body.id)
        except voice.VoiceError as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/voice/cancel")
    def voice_cancel(body: VoiceIdIn) -> dict[str, Any]:
        mic.cancel(body.id)
        return {"ok": True}

    # -- jobs ----------------------------------------------------------------------------------
    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        j = job_runner.get(job_id)
        if not j:
            raise HTTPException(404, "No such job (Questioner may have restarted).")
        return {"job": j}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict[str, Any]:
        return {"ok": job_runner.cancel(job_id)}

    # The page shell and assets hold no data and must load before the UI can send the token.
    if static_dir and (static_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")
    guarded = HubGuard(app, token, open_paths={"/", "/index.html", "/favicon.svg"}, open_prefixes=("/assets/",))
    origins = list(origins or [])
    secured = SecurityHeaders(guarded, origins=origins)
    if not origins:
        return secured  # same origin only (the desktop window loads the UI from this server)
    # The hub (or Vite dev server) is another loopback origin. CORS sits outside the guard so
    # preflights, which never carry the token, are answered.
    return CORSMiddleware(secured, allow_origins=origins, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                          allow_headers=["X-Hub-Token", "Content-Type"], expose_headers=["X-Sample-Rate"])

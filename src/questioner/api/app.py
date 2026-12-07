"""Questioner's local API (hub backend contract v1: loopback only, /health open, token on the rest)."""

from __future__ import annotations

import base64
import binascii
import json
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

from .. import APP_ID, actions, claude, covr, extract, notes, progress, prompts, report, tts, voice
from .. import settings as paths
from ..hubcontract import HubGuard, SecurityHeaders
from ..jobs import Job, JobError, Jobs, QueueFull
from ..live import Busy, Live
from ..spaces import BUILTIN_BY_KEY, DIFFICULTY, MODES, QUIZ_FEEDBACK
from ..store import Store, now

MODEL = r"^([A-Za-z0-9._:\[\]-]{1,100})?$"
ModeKey = Literal["interview", "discussion", "teach", "quiz", "pitch", "think_aloud"]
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
    input_device: str | None = Field(default=None, max_length=200)
    auto_end_seconds: int | None = Field(default=None, ge=5, le=60)
    covr_dir: str | None = Field(default=None, max_length=400)
    tts_engine: Literal["browser", "piper"] | None = None
    piper_voice: str | None = Field(default=None, pattern=r"^[A-Za-z_]+-[a-z_]+-(low|medium|high)$")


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


class ResourceIn(Strict):
    title: str = Field(default="", max_length=200)
    text: str = Field(min_length=1, max_length=200_000)
    use_by_default: bool = True


class ResourcePatch(Strict):
    title: str | None = Field(default=None, max_length=200)
    text: str | None = Field(default=None, min_length=1, max_length=200_000)
    use_by_default: bool | None = None


class FileIn(Strict):
    filename: str = Field(min_length=1, max_length=200)
    data_base64: str = Field(min_length=1, max_length=21_000_000)
    title: str = Field(default="", max_length=200)
    use_by_default: bool = True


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


class TurnIn(Strict):
    kind: Literal["speech", "start", "hint", "skip", "wrap", "retry"] = "speech"
    text: str = Field(default="", max_length=20_000)
    spoken: bool = False
    audio_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    lead_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    recording_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{12}$")  # spoken: re-check it afterwards


class VoiceStartIn(Strict):
    session_id: int


class VoiceIdIn(Strict):
    id: str = Field(pattern=r"^[a-f0-9]{12}$")


class EndIn(Strict):
    report: bool = True


class TurnPatch(Strict):
    text: str = Field(max_length=20_000)


class CovrImportIn(Strict):
    space_id: int
    application_id: int = Field(ge=1)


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
    text: str = Field(min_length=1, max_length=2000)
    voice: str = Field(pattern=r"^[A-Za-z_]+-[a-z_]+-(low|medium|high)$")
    rate: float = Field(default=1.0, ge=0.7, le=1.4)


class VoiceIdOnly(Strict):
    voice: str = Field(pattern=r"^[A-Za-z_]+-[a-z_]+-(low|medium|high)$")


class SessionPatch(Strict):
    title: str = Field(min_length=1, max_length=120)


def _decode(b64: str) -> bytes:
    try:
        return base64.b64decode(b64.split(",", 1)[-1], validate=False)
    except (binascii.Error, ValueError) as e:
        raise HTTPException(422, "The file couldn't be decoded.") from e


def create_app(store: Store, *, token: str, origins: list[str] | None = None, docs: bool = False,
               static_dir: Path | None = None, complete=None, jobs: Jobs | None = None, live: Live | None = None,
               speech: voice.Voice | None = None, covr_app: covr.Covr | None = None, piper: tts.Piper | None = None):
    """`complete`: the structured Claude call (claude.complete; tests pass a fake). `live`: the live-call
    manager (tests pass one with a fake conversation factory). `speech`: microphone + Whisper (tests pass
    one with a fake microphone and transcriber). `covr_app`: Covr's CLI (tests pass one with a fake runner)."""
    complete_fn = complete or claude.complete
    job_runner = jobs or Jobs()
    calls = live or Live(store)
    mic = speech or voice.Voice()
    synth = piper or tts.Piper()
    cv_link = covr_app or covr.Covr(lambda: covr.folder(store.settings().get("covr_dir") or ""))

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

    def recheck(rec_id: str, turn_id: int) -> None:
        """Re-transcribe a spoken answer with the accurate model; replace the text unless you fixed it."""
        def done(text: str) -> None:
            t = store.turn(turn_id)
            if t and not t["edited"] and text and text != t["text"]:
                store.update_turn(turn_id, {"text": text})
        mic.polish(rec_id, done)

    def session_detail(s: dict[str, Any]) -> dict[str, Any]:
        return {"session": s, "turns": store.turns(s["id"]), "segments": store.segments(s["id"]),
                "busy": calls.busy(s["id"]), "polishing": mic.polisher.busy(s["id"]), "jobs": job_runner.recent(s["id"])[:5],
                "covr_exports": store.covr_exports(s["id"]), "notes_exports": store.notes_exports(s["id"]),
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
        resource_or_404(res_id)
        return {"resource": store.update_resource(res_id, body.model_dump(exclude_none=True))}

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
        try:
            s = actions.create_session(store, space, body.mode, body.model_dump(exclude={"space_id", "mode"}))
        except actions.ActionError as e:
            raise HTTPException(422, "This space doesn't offer that mode.") from e
        calls.warm(s)
        return session_detail(s)

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: int) -> dict[str, Any]:
        return session_detail(session_or_404(session_id))

    @app.put("/api/sessions/{session_id}")
    def put_session(session_id: int, body: SessionPatch) -> dict[str, Any]:
        session_or_404(session_id)
        return {"session": store.update_session(session_id, {"title": body.title.strip()})}

    @app.post("/api/sessions/{session_id}/turn")
    def turn(session_id: int, body: TurnIn) -> StreamingResponse:
        """One turn, streamed as NDJSON events (see live.py)."""
        s = session_or_404(session_id)
        if s["status"] != "live":
            raise HTTPException(409, "This session has ended.")
        if body.kind == "speech" and not body.text.strip():
            raise HTTPException(422, "Say or type something first.")
        try:
            events = calls.turn(s, kind=body.kind, text=body.text, spoken=body.spoken, audio_ms=body.audio_ms,
                                lead_ms=body.lead_ms)
        except Busy as e:
            raise HTTPException(409, str(e)) from e

        def lines() -> Iterator[bytes]:
            for ev in events:
                if ev["type"] == "user" and body.recording_id and store.settings().get("polish", True):
                    recheck(body.recording_id, ev["turn"]["id"])
                yield (json.dumps(ev) + "\n").encode()

        return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})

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
            return report.build(store, complete_fn, session_id, job)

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
        return {"ok": True}

    # -- Covr: start from an application, send answers to its memory --------------------------------
    def covr_call(fn, *args):
        try:
            return fn(*args)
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
        return covr_call(actions.import_covr_application, store, cv_link, space, body.application_id)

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

    # -- Claude's voice: Piper (local neural voices) ------------------------------------------------
    @app.get("/api/tts")
    def tts_info() -> dict[str, Any]:
        ok, why = tts.available()
        return {"available": ok, "reason": why, "voices": synth.info(), "default": tts.DEFAULT_VOICE,
                "folder": str(synth.folder())}

    @app.post("/api/tts/prepare")
    def tts_prepare(body: VoiceIdOnly) -> dict[str, Any]:
        ok, why = tts.available()
        if not ok:
            raise HTTPException(503, why)
        try:
            synth.prepare(body.voice)
        except tts.TtsError as e:
            raise HTTPException(422, str(e)) from e
        return {"status": synth.status(body.voice)}

    @app.post("/api/tts/speak")
    def tts_speak(body: SpeakIn) -> Response:
        """One sentence as WAV (the UI plays it with the Web Audio API)."""
        ok, why = tts.available()
        if not ok:
            raise HTTPException(503, why)
        try:
            audio = synth.synth(body.voice, body.text, body.rate)
        except tts.TtsError as e:
            raise HTTPException(422, str(e)) from e
        return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    # -- voice: microphone + local speech recognition --------------------------------------------
    @app.get("/api/voice")
    def voice_info() -> dict[str, Any]:
        ok, why = mic.available()
        t = mic.transcriber
        return {"available": ok, "reason": why, "devices": voice.input_devices() if ok else [],
                "models": [{"id": m, "label": label} for m, label in voice.MODELS],
                "model": t.model_name, "model_status": t.status, "model_error": t.error,
                "polish_model": voice.POLISH_MODEL, "polish_status": mic.polisher.transcriber.status,
                "models_dir": str(voice.models_dir())}

    @app.post("/api/voice/prepare")
    def voice_prepare() -> dict[str, Any]:
        """Load the speech model in the background (the first time, it downloads)."""
        ok, why = mic.available()
        if not ok:
            raise HTTPException(503, why)
        settings = store.settings()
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
        setup = s.get("setup") or {}
        vocab = voice.vocabulary(" ".join([setup.get("context", ""), *(setup.get("focus") or [])]),
                                 *(r["text"][:20_000] for r in report.session_resources(store, s)))
        try:
            rec = mic.start(s["id"], model=settings.get("stt_model") or voice.DEFAULT_MODEL,
                            device=settings.get("input_device") or "", vocab=vocab,
                            auto_end_seconds=int(settings.get("auto_end_seconds") or voice.AUTO_END_SECONDS))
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
                          allow_headers=["X-Hub-Token", "Content-Type"])

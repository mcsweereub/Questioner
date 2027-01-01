"""Practice sessions: starting and reading them, then ending, reporting and deleting them."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from ... import actions, fixes, interviews, one_way, report
from ...jobs import Job, JobError
from ...store import now
from ..deps import ModeKey, Services, Strict, Svc, role_or_404, session_or_404, space_or_404, submit

router = APIRouter()
lifecycle_router = APIRouter()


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


class FileSessionIn(Strict):
    role_id: int | None = None  # None = not filed under an interview


class EndIn(Strict):
    report: bool = True


class SessionPatch(Strict):
    title: str = Field(min_length=1, max_length=120)


def drop_recording(svc: Services, session_id: int) -> None:
    rec = svc.mic.current
    if rec and rec.session_id == session_id:
        svc.mic.cancel(rec.id)


def session_detail(svc: Services, s: dict[str, Any]) -> dict[str, Any]:
    return {"session": s, "turns": svc.store.turns(s["id"]), "segments": svc.store.segments(s["id"]),
            "busy": svc.live.busy(s["id"]), "polishing": svc.mic.polisher.busy(s["id"]),
            "audio_turns": sorted(svc.audio.turn_ids(s["id"])), "jobs": svc.jobs.recent(s["id"])[:5],
            "covr_exports": svc.store.covr_exports(s["id"]), "notes_exports": svc.store.notes_exports(s["id"]),
            "questions": svc.store.questions(s["id"]),
            "space": svc.store.space(s["space_id"]) if s.get("space_id") else None}


@router.get("/api/sessions")
def list_sessions(svc: Svc, space_id: int | None = None) -> dict[str, Any]:
    return {"sessions": svc.store.sessions(space_id)}


@router.post("/api/sessions")
def start_session(svc: Svc, body: SessionIn) -> dict[str, Any]:
    space = space_or_404(svc, body.space_id)
    if body.role_id is not None:
        role_or_404(svc, body.role_id)
    try:
        s = actions.create_session(svc.store, space, body.mode, body.model_dump(exclude={"space_id", "mode"}))
    except actions.ActionError as e:
        raise HTTPException(422, str(e)) from e
    if s["mode"] != one_way.MODE:  # one-way has no live call
        svc.live.warm(s)
    out = session_detail(svc, s)
    if body.role_id is not None:
        # Your prepared answers go to Notes as you start practising (new and changed ones only).
        try:
            out["notes"] = interviews.send_notes(svc.store, body.role_id)
        except (OSError, interviews.InterviewError) as e:
            out["notes"] = {"available": True, "sent": 0, "reason": f"Couldn't save to Notes: {e}"}
    return out


@router.get("/api/sessions/{session_id}")
def get_session(svc: Svc, session_id: int) -> dict[str, Any]:
    return session_detail(svc, session_or_404(svc, session_id))


@router.put("/api/sessions/{session_id}")
def put_session(svc: Svc, session_id: int, body: SessionPatch) -> dict[str, Any]:
    session_or_404(svc, session_id)
    return {"session": svc.store.update_session(session_id, {"title": body.title.strip()})}


@router.post("/api/sessions/{session_id}/file")
def file_session(svc: Svc, session_id: int, body: FileSessionIn) -> dict[str, Any]:
    """File a practice interview under a company and role (or take it out again)."""
    session_or_404(svc, session_id)
    if body.role_id is not None:
        role_or_404(svc, body.role_id)
    return {"session": svc.store.update_session(session_id, {"role_id": body.role_id})}


def report_job(svc: Services, session_id: int) -> dict[str, Any]:
    def work(job: Job) -> dict[str, Any]:
        if svc.mic.polisher.busy(session_id):
            job.note("Re-checking your spoken answers…")
            svc.mic.polisher.wait(session_id)
        if svc.store.settings().get("fix_transcript", True):
            try:
                fixes.run(svc.store, svc.complete, session_id, job=job)
            except JobError as e:
                job.note(f"Skipped fixing mis-heard words: {e}")
        out = report.build(svc.store, svc.complete, session_id, job)
        if not svc.store.settings().get("keep_audio"):
            svc.audio.delete_session(session_id)
        return out

    return submit(svc, "report", "Writing your report", work, session_id=session_id)


@lifecycle_router.post("/api/sessions/{session_id}/end")
def end_session(svc: Svc, session_id: int, body: EndIn) -> dict[str, Any]:
    s = session_or_404(svc, session_id)
    if svc.live.busy(session_id):
        raise HTTPException(409, "Claude is still answering; end the session when it has finished.")
    drop_recording(svc, session_id)
    svc.live.close(session_id)
    if s["status"] == "live":
        s = svc.store.update_session(session_id, {"status": "ended", "ended_at": now()}) or s
    out = session_detail(svc, s)
    if body.report and s["status"] == "ended":
        out.update(report_job(svc, session_id))
    return out


@lifecycle_router.post("/api/sessions/{session_id}/report")
def rerun_report(svc: Svc, session_id: int) -> dict[str, Any]:
    s = session_or_404(svc, session_id)
    if s["status"] == "live":
        raise HTTPException(409, "End the session first.")
    return report_job(svc, session_id)


@lifecycle_router.post("/api/sessions/{session_id}/reopen")
def reopen_session(svc: Svc, session_id: int) -> dict[str, Any]:
    """Carry on talking in an ended session (Claude gets the transcript so far)."""
    s = session_or_404(svc, session_id)
    if s["status"] != "live":
        s = svc.store.update_session(session_id, {"status": "live", "ended_at": None}) or s
    return session_detail(svc, s)


@lifecycle_router.delete("/api/sessions/{session_id}")
def delete_session(svc: Svc, session_id: int) -> dict[str, Any]:
    session_or_404(svc, session_id)
    drop_recording(svc, session_id)
    svc.live.close(session_id)
    svc.store.delete_session(session_id)
    svc.audio.delete_session(session_id)
    return {"ok": True}

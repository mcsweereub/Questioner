"""The transcript's accuracy: fixes, re-checks from recordings, playback and your corrections."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import Field

from ... import fixes, voice
from ...jobs import Job, JobError
from ..deps import Strict, Svc, heard_done, session_or_404, session_vocab, submit

router = APIRouter()


class TurnPatch(Strict):
    text: str = Field(max_length=20_000)


@router.post("/api/sessions/{session_id}/transcript/fix")
def transcript_fix(svc: Svc, session_id: int) -> dict[str, Any]:
    """Claude looks for words the speech model clearly mis-heard and fixes them (each can be undone)."""
    s = session_or_404(svc, session_id)
    if s["status"] == "live":
        raise HTTPException(409, "End the session first.")

    def work(job: Job) -> dict[str, Any]:
        if svc.mic.polisher.busy(session_id):
            job.note("Waiting for the re-check of your answers…")
            svc.mic.polisher.wait(session_id)
        return fixes.run(svc.store, svc.complete, session_id, force=True, job=job)

    return submit(svc, "fix", "Fixing mis-heard words", work, lane="research", session_id=session_id)


@router.delete("/api/turns/{turn_id}/fixes/{n}")
def undo_fix(svc: Svc, turn_id: int, n: int) -> dict[str, Any]:
    if not svc.store.turn(turn_id):
        raise HTTPException(404, "No such turn.")
    try:
        return {"turn": fixes.undo(svc.store, turn_id, n)}
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/api/sessions/{session_id}/transcript/recheck")
def transcript_recheck(svc: Svc, session_id: int) -> dict[str, Any]:
    """Transcribe the kept recordings again (after changing the model or your words), then fix."""
    s = session_or_404(svc, session_id)
    if s["status"] == "live":
        raise HTTPException(409, "End the session first.")
    ids = svc.audio.turn_ids(session_id)
    if not ids:
        raise HTTPException(409, "No recordings are kept for this session.")
    settings = svc.store.settings()
    vocab = session_vocab(svc, s)

    def work(job: Job) -> dict[str, Any]:
        t = svc.mic.polisher.transcriber
        t.set_model(settings.get("recheck_model") or voice.POLISH_MODEL)
        svc.mic.polisher.wait(session_id)
        done = 0
        for turn_row in svc.store.turns(session_id):
            if job.cancel.is_set():
                break
            if turn_row["id"] not in ids or turn_row["speaker"] != "you" or turn_row["edited"]:
                continue
            phrases = svc.audio.load(session_id, turn_row["id"])
            if not phrases:
                continue
            job.note(f"Listening to T{turn_row['idx']} again with {t.model_name}…")
            heard = voice.hear(t, phrases, vocab)
            if heard:
                heard_done(svc, turn_row["id"])(heard)
                done += 1
        out: dict[str, Any] = {"rechecked": done}
        if settings.get("fix_transcript", True) and done:
            try:
                out.update(fixes.run(svc.store, svc.complete, session_id, job=job))
            except JobError as e:
                job.note(f"Skipped fixing mis-heard words: {e}")
        return out

    return submit(svc, "recheck", "Re-checking your answers from the recordings", work, session_id=session_id)


@router.get("/api/turns/{turn_id}/audio")
def turn_audio(svc: Svc, turn_id: int) -> Response:
    t = svc.store.turn(turn_id)
    data = svc.audio.bytes(t["session_id"], turn_id) if t else None
    if not data:
        raise HTTPException(404, "No recording is kept for this answer.")
    return Response(data, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.put("/api/turns/{turn_id}")
def put_turn(svc: Svc, turn_id: int, body: TurnPatch) -> dict[str, Any]:
    """Correct the transcript of one of your turns (speech recognition gets words wrong)."""
    t = svc.store.turn(turn_id)
    if not t:
        raise HTTPException(404, "No such turn.")
    if t["speaker"] != "you":
        raise HTTPException(422, "Only your own turns can be corrected.")
    return {"turn": svc.store.update_turn(turn_id, {"text": body.text.strip(), "edited": 1})}

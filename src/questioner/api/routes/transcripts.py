"""Transcripts: search, save as a file, open it, and ask about a session."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import Field

from ... import claude, prompts, transcripts
from ... import settings as paths
from ...delivery import delivery as measure_delivery
from ...jobs import Job, JobError
from ..deps import Services, Strict, Svc, session_or_404, submit

router = APIRouter()


class AskIn(Strict):
    question: str = Field(min_length=2, max_length=1000)


class OpenIn(Strict):
    path: str = Field(min_length=1, max_length=600)
    reveal: bool = False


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


def transcript_dir(svc: Services) -> Path:
    d = svc.store.settings().get("transcript_dir") or ""
    return Path(d) if d else paths.default_transcript_dir()


@router.get("/api/transcripts")
def search_transcripts(svc: Svc, q: str = "", space_id: int | None = None) -> dict[str, Any]:
    """Sessions whose transcript contains every word of `q`, with the matching turns."""
    return {"results": transcripts.search(svc.store, q[:200], space_id)}


@router.post("/api/sessions/{session_id}/transcript/save")
def save_transcript(svc: Svc, session_id: int) -> dict[str, Any]:
    s = session_or_404(svc, session_id)
    text = transcripts.markdown(s, svc.store.turns(session_id), name=svc.store.settings().get("name", ""))
    try:
        path = transcripts.save(transcript_dir(svc), transcripts.filename(s), text)
    except OSError as e:
        raise HTTPException(500, f"Couldn't save the transcript: {e}") from e
    return {"path": str(path), "folder": str(path.parent)}


@router.post("/api/open")
def open_path(svc: Svc, body: OpenIn) -> dict[str, Any]:
    """Open a transcript Questioner saved (or show it in its folder). Only files inside that folder."""
    folder = transcript_dir(svc).resolve()
    try:
        path = Path(body.path).resolve()
    except OSError as e:
        raise HTTPException(422, "Not a valid path.") from e
    if folder not in path.parents or not path.is_file():
        raise HTTPException(403, "Only transcripts saved by Questioner can be opened.")
    svc.opener(path, body.reveal)
    return {"ok": True}


@router.post("/api/sessions/{session_id}/ask")
def ask(svc: Svc, session_id: int, body: AskIn) -> dict[str, Any]:
    """A question about how the session went, answered by Claude from the transcript, report and
    measured delivery. The answer (with quotes checked against the transcript) is stored."""
    s = session_or_404(svc, session_id)
    turns = svc.store.turns(session_id)
    if not any(t["speaker"] == "you" and (t.get("text") or "").strip() for t in turns):
        raise HTTPException(422, "There's nothing of yours in this transcript to ask about yet.")
    if any(j["kind"] == "ask" and j["state"] in ("queued", "running") for j in svc.jobs.recent(session_id)):
        raise HTTPException(409, "Claude is still answering your last question.")
    space = svc.store.space(s["space_id"]) if s.get("space_id") else None
    settings = svc.store.settings()
    model = claude.choose_turn_model((space or {}).get("turn_model"), settings.get("turn_model"))
    question = body.question.strip()

    def work(job: Job) -> dict[str, Any]:
        job.note("Claude is reading the transcript…")
        history = [h for h in svc.store.questions(session_id) if h["answer"]]
        r = svc.complete(prompts.ask_system(space, s["mode"], settings.get("spelling", "british")),
                         prompts.ask_user(s, turns, measure_delivery(turns), history, question),
                         prompts.SessionAnswer, model=model, feature="ask")
        if r.value is None:
            raise JobError(r.error or "Claude couldn't answer.")
        quotes = checked_quotes([q.model_dump() for q in r.value.quotes], turns)
        qid = svc.store.add_question(session_id, question, r.value.answer.strip(), quotes, model=model)
        return {"session_id": session_id, "question_id": qid}

    return submit(svc, "ask", "Answering your question", work, lane="research", session_id=session_id)


@router.delete("/api/questions/{question_id}")
def delete_question(svc: Svc, question_id: int) -> dict[str, Any]:
    svc.store.delete_question(question_id)
    return {"ok": True}

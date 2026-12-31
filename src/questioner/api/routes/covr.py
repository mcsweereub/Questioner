"""Covr: start from an application, send answers to its memory."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from ... import actions, claude, prompts
from ...jobs import Job, JobError
from ...spaces import MODES
from ...store import now
from ..deps import Services, Strict, Svc, covr_call, role_or_404, session_or_404, space_or_404, submit

router = APIRouter()
answers_router = APIRouter()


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


@router.get("/api/covr")
def covr_status(svc: Svc) -> dict[str, Any]:
    return svc.covr.status()


@router.get("/api/covr/applications")
def covr_applications(svc: Svc) -> dict[str, Any]:
    return {"applications": covr_call(svc.covr.applications)}


@router.post("/api/covr/import")
def covr_import(svc: Svc, body: CovrImportIn) -> dict[str, Any]:
    """A Covr application's job advert, company research and CV become resources of the space
    (updated in place if imported before), ready to tick for a mock interview."""
    space = space_or_404(svc, body.space_id)
    if body.role_id is not None:
        role_or_404(svc, body.role_id)
    return covr_call(actions.import_covr_application, svc.store, svc.covr, space, body.application_id, body.role_id)


def answer_items(svc: Services, s: dict[str, Any]) -> list[dict[str, Any]]:
    """The report's answers with the user's exact words (only items where they said something)."""
    rep = s.get("report") or {}
    by_idx = {t["idx"]: t for t in svc.store.turns(s["id"])}
    out = []
    for n, it in enumerate(rep.get("items") or [], 1):
        words = [by_idx[i]["text"].strip() for i in it.get("turns") or []
                 if i in by_idx and by_idx[i]["speaker"] == "you" and by_idx[i]["kind"] == "speech"
                 and by_idx[i]["text"].strip()]
        if words:
            out.append({"item": n, "prompt": it.get("prompt", ""), "general_question": it.get("general_question", ""),
                        "words": "\n\n".join(words)})
    return out


@answers_router.post("/api/sessions/{session_id}/covr/draft")
def covr_draft(svc: Svc, session_id: int) -> dict[str, Any]:
    """Claude tidies each answer into a memory entry (nothing invented, no placeholders), for review."""
    s = session_or_404(svc, session_id)
    if not s.get("report"):
        raise HTTPException(409, "Write the report first.")
    if MODES[s["mode"]].report != "answers":
        raise HTTPException(422, "Only question-and-answer sessions (interviews, pitches) can go to Covr.")
    items = answer_items(svc, s)
    if not items:
        raise HTTPException(422, "There are no answers to send.")
    space = svc.store.space(s["space_id"]) if s.get("space_id") else None
    settings = svc.store.settings()
    model = claude.choose_model((space or {}).get("report_model") or settings.get("report_model"))

    def work(job: Job) -> dict[str, Any]:
        job.note(f"Claude is writing up your answers with {model.replace('claude-', '')}…")
        r = svc.complete(prompts.covr_draft_system(settings.get("spelling", "british")), prompts.covr_draft_user(items),
                         prompts.CovrDraft, model=model, feature="covr-draft")
        if r.value is None:
            raise JobError(r.error or "Drafting failed.")
        valid = {i["item"] for i in items}
        answers = [a.model_dump() for a in r.value.answers if a.item in valid and a.answer.strip()]
        svc.store.update_session(session_id, {"covr_draft": {"answers": answers, "model": model, "generated_at": now()}})
        return {"session_id": session_id, "answers": len(answers)}

    return submit(svc, "covr-draft", "Writing up answers for Covr", work, session_id=session_id)


@answers_router.post("/api/sessions/{session_id}/covr/send")
def covr_send(svc: Svc, session_id: int, body: CovrSendIn) -> dict[str, Any]:
    """Add the reviewed answers to Covr's memory (source "practice"). Each answer goes once."""
    s = session_or_404(svc, session_id)
    if body.scope == "application" and not body.application_id:
        raise HTTPException(422, "Pick the Covr application these answers are for.")
    sent = {e["item"] for e in svc.store.covr_exports(session_id)}
    again = sorted({i.item for i in body.items} & sent)
    if again:
        raise HTTPException(409, f"Already sent to Covr: answer {', '.join(map(str, again))}.")
    if len({i.item for i in body.items}) != len(body.items):
        raise HTTPException(422, "Each answer can only be sent once.")
    app_id = body.application_id if body.scope == "application" else None
    facts = [{"question": i.question.strip(), "answer": i.answer.strip(), "scope": body.scope,
              **({"application_id": app_id} if app_id else {})} for i in body.items]
    added = covr_call(svc.covr.add_facts, facts)
    for i, f in zip(body.items, added + [{}] * (len(body.items) - len(added)), strict=True):
        svc.store.add_covr_export(session_id, i.item, i.question.strip(), i.answer.strip(), scope=body.scope,
                                  application_id=app_id, fact_id=f.get("id"))
    return {"covr_exports": svc.store.covr_exports(s["id"])}

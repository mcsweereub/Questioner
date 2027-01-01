"""Interview prep: companies, roles, their resources and likely questions."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from ... import actions, extract, interviews, notes
from ...jobs import Job
from ..deps import Services, Strict, Svc, covr_call, decode_upload, resource_or_404, role_or_404, submit
from .resources import FileIn, ResourceIn, ResourceKind

router = APIRouter()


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


def iv_space(svc: Services) -> dict[str, Any]:
    s = interviews.interview_space(svc.store)
    if not s:
        raise HTTPException(404, "The Interview prep space is missing.")
    return s


def role_detail(svc: Services, role_id: int) -> dict[str, Any]:
    role = role_or_404(svc, role_id)
    notes_on = notes.inbox() is not None
    questions = svc.store.prep_questions(role_id)
    cv = interviews.role_cv(svc.store, role_id)
    return {"role": role, "resources": svc.store.role_resources(role_id), "questions": questions,
            "cv": interviews.cv_summary(cv),
            # The CV to offer when this interview has none: your latest, from another interview.
            "latest_cv": None if cv else interviews.cv_summary(
                interviews.latest_cv(svc.store, iv_space(svc)["id"], not_role=role_id)),
            "stale": interviews.questions_stale(svc.store, role_id, questions),
            "sessions": svc.store.role_sessions(role_id), "generating": role_id in svc.generating,
            "notes": {"available": notes_on, "topic": interviews.notes_topic(role),
                      "pending": len(interviews.pending_notes(svc.store, role_id)),
                      "reason": "" if notes_on else "Saving to Notes works when Questioner runs inside Orpheus."}}


@router.get("/api/interviews")
def list_interviews(svc: Svc) -> dict[str, Any]:
    space = iv_space(svc)
    return {"space_id": space["id"], "companies": svc.store.companies(), "unfiled": svc.store.unfiled_sessions(space["id"]),
            "cv": interviews.cv_summary(interviews.latest_cv(svc.store, space["id"]))}


@router.post("/api/roles")
def add_role(svc: Svc, body: RoleIn) -> dict[str, Any]:
    """A new interview: a role at a company (new or existing), optionally from a Covr application."""
    iv_space(svc)
    try:
        if body.covr_application_id:
            role = covr_call(actions.role_from_covr, svc.store, svc.covr, body.covr_application_id, body.details,
                             body.copy_ids, with_cv=body.with_cv)
        else:
            role = interviews.create_role(svc.store, body.company, body.title, body.details, copy_ids=body.copy_ids,
                                          with_cv=body.with_cv)
    except (actions.ActionError, interviews.InterviewError) as e:
        raise HTTPException(422, str(e)) from e
    if body.file_session_id and svc.store.session(body.file_session_id):
        svc.store.update_session(body.file_session_id, {"role_id": role["id"]})
    return role_detail(svc, role["id"])


@router.get("/api/roles/{role_id}")
def get_role(svc: Svc, role_id: int) -> dict[str, Any]:
    return role_detail(svc, role_id)


@router.put("/api/roles/{role_id}")
def put_role(svc: Svc, role_id: int, body: RolePatch) -> dict[str, Any]:
    role_or_404(svc, role_id)
    svc.store.update_role(role_id, body.model_dump(exclude_none=True))
    return role_detail(svc, role_id)


@router.delete("/api/roles/{role_id}")
def delete_role(svc: Svc, role_id: int) -> dict[str, Any]:
    """The role, its resources and questions go; its practice interviews stay (unfiled)."""
    role = role_or_404(svc, role_id)
    svc.store.delete_role(role_id)
    if not any(c["id"] == role["company_id"] and c["roles"] for c in svc.store.companies()):
        svc.store.delete_company(role["company_id"])
    return {"ok": True}


@router.put("/api/companies/{company_id}")
def put_company(svc: Svc, company_id: int, body: CompanyPatch) -> dict[str, Any]:
    if not svc.store.company(company_id):
        raise HTTPException(404, "No such company.")
    other = svc.store.company_named(body.name)
    if other and other["id"] != company_id:
        raise HTTPException(409, f"There's already a company called {other['name']}.")
    return {"company": svc.store.update_company(company_id, {"name": " ".join(body.name.split())})}


@router.post("/api/roles/{role_id}/resources")
def add_role_resource(svc: Svc, role_id: int, body: ResourceIn) -> dict[str, Any]:
    role_or_404(svc, role_id)
    title = body.title.strip() or body.text.strip().splitlines()[0][:60]
    if body.kind == "cv":
        return {"resource": interviews.set_cv(svc.store, role_id, title=body.title or "CV", text=body.text)}
    return {"resource": svc.store.add_resource(iv_space(svc)["id"], title, body.text.strip(),
                                               use_by_default=body.use_by_default, role_id=role_id)}


@router.post("/api/roles/{role_id}/resources/upload")
def upload_role_resource(svc: Svc, role_id: int, body: FileIn) -> dict[str, Any]:
    role_or_404(svc, role_id)
    try:
        text = extract.text_from_file(body.filename, decode_upload(body.data_base64))
    except extract.ExtractError as e:
        raise HTTPException(422, str(e)) from e
    title = body.title.strip() or Path(body.filename).stem
    if body.kind == "cv":
        return {"resource": interviews.set_cv(svc.store, role_id, title=title, text=text, filename=body.filename)}
    return {"resource": svc.store.add_resource(iv_space(svc)["id"], title, text, filename=body.filename,
                                               use_by_default=body.use_by_default, role_id=role_id)}


@router.post("/api/roles/{role_id}/resources/copy")
def copy_role_resource(svc: Svc, role_id: int, body: CopyIn) -> dict[str, Any]:
    """Copy a resource from the library (another interview, or a generally useful one) into this role."""
    role_or_404(svc, role_id)
    res = resource_or_404(svc, body.resource_id)
    if res["space_id"] != iv_space(svc)["id"]:
        raise HTTPException(422, "Only Interview prep resources can be added here.")
    return {"resource": interviews.copy_resource(svc.store, res, role_id, kind=body.kind)}


@router.get("/api/library")
def library(svc: Svc, q: str = "", role_id: int | None = None) -> dict[str, Any]:
    """Interview prep resources to add from: generally useful first, then newest; searched by title,
    company, role or text."""
    return {"resources": svc.store.library(iv_space(svc)["id"], q.strip()[:120], exclude_role=role_id)}


@router.post("/api/roles/{role_id}/questions/generate")
def generate_questions(svc: Svc, role_id: int, body: GenerateIn | None = None) -> dict[str, Any]:
    """Claude lists the likely questions (15 the first time, 8 more after that). With replace, the new list
    replaces the questions you haven't answered; answered ones are kept, saved to Notes and removed, or
    removed."""
    role_or_404(svc, role_id)
    body = body or GenerateIn()
    if role_id in svc.generating:
        raise HTTPException(409, "Claude is already working on this interview's questions.")
    plan = None
    if body.replace:
        if body.answered == "save":
            try:
                sent = interviews.send_notes(svc.store, role_id)
            except OSError as e:
                raise HTTPException(502, f"Couldn't save to Notes, so nothing was removed: {e}") from e
            if not sent["available"]:
                raise HTTPException(409, sent["reason"])
        plan = interviews.replace_plan(svc.store, role_id, body.answered)
    svc.generating.add(role_id)

    def work(job: Job) -> dict[str, Any]:
        try:
            return interviews.generate(svc.store, svc.complete, role_id, job=job, replace=plan)
        finally:
            svc.generating.discard(role_id)

    try:
        return submit(svc, "prep", "Working out the likely questions", work, lane="research")
    except HTTPException:
        svc.generating.discard(role_id)
        raise


@router.post("/api/roles/{role_id}/questions")
def add_prep(svc: Svc, role_id: int, body: PrepIn) -> dict[str, Any]:
    role_or_404(svc, role_id)
    return {"question": svc.store.add_prep_question(role_id, " ".join(body.question.split()), mine=True)}


@router.put("/api/prep/{qid}")
def put_prep(svc: Svc, qid: int, body: PrepPatch) -> dict[str, Any]:
    if not svc.store.prep_question(qid):
        raise HTTPException(404, "No such question.")
    v = body.model_dump(exclude_none=True)
    if "question" in v:
        v["question"] = " ".join(v["question"].split())
    return {"question": svc.store.update_prep_question(qid, v)}


@router.delete("/api/prep/{qid}")
def delete_prep(svc: Svc, qid: int) -> dict[str, Any]:
    svc.store.delete_prep_question(qid)
    return {"ok": True}


@router.post("/api/roles/{role_id}/notes")
def role_notes(svc: Svc, role_id: int) -> dict[str, Any]:
    """Send new and changed answers to Orpheus Notes (one note per role)."""
    role_or_404(svc, role_id)
    try:
        return interviews.send_notes(svc.store, role_id)
    except OSError as e:
        raise HTTPException(502, f"Couldn't save to Notes: {e}") from e

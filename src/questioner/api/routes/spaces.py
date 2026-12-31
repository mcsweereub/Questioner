"""Spaces (the fields you practise)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import Field

from ... import claude, one_way, prompts
from ...jobs import Job, JobError
from ...spaces import BUILTIN_BY_KEY
from ..deps import MODEL, ModeKey, Strict, Svc, space_or_404, submit

router = APIRouter()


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


@router.get("/api/spaces")
def list_spaces(svc: Svc) -> dict[str, Any]:
    return {"spaces": svc.store.spaces()}


@router.post("/api/spaces")
def add_space(svc: Svc, body: SpaceIn) -> dict[str, Any]:
    v = body.model_dump()
    v["rubric"] = [r for r in v["rubric"] if r["name"].strip()]
    v["focus_areas"] = [f.strip()[:80] for f in v["focus_areas"] if f.strip()]
    v["default_mode"] = v["default_mode"] if v["default_mode"] in v["modes"] else v["modes"][0]
    return {"space": svc.store.add_space(v)}


@router.post("/api/spaces/draft")
def draft_space(svc: Svc, body: DraftIn) -> dict[str, Any]:
    """Claude drafts a new space from a one-line description (returned in the job's result, not saved)."""
    settings = svc.store.settings()

    def work(job: Job) -> dict[str, Any]:
        job.note("Claude is drafting the space…")
        r = svc.complete(prompts.draft_space_system(settings.get("spelling", "british")),
                         f"<description>\n{body.description}\n</description>", prompts.SpaceDraft,
                         model=claude.choose_turn_model(settings.get("turn_model")), feature="draft-space")
        if r.value is None:
            raise JobError(r.error or "Drafting failed.")
        return {"draft": r.value.model_dump()}

    return submit(svc, "draft", "Drafting a space", work, lane="research")


@router.get("/api/spaces/{space_id}")
def get_space(svc: Svc, space_id: int) -> dict[str, Any]:
    s = space_or_404(svc, space_id)
    return {"space": s, "resources": svc.store.resources(space_id), "sessions": svc.store.sessions(space_id, limit=50)}


@router.put("/api/spaces/{space_id}")
def put_space(svc: Svc, space_id: int, body: SpacePatch) -> dict[str, Any]:
    s = space_or_404(svc, space_id)
    v = body.model_dump(exclude_none=True)
    if "rubric" in v:
        v["rubric"] = [r for r in v["rubric"] if r["name"].strip()]
    if "focus_areas" in v:
        v["focus_areas"] = [f.strip()[:80] for f in v["focus_areas"] if f.strip()]
    modes = v.get("modes", s["modes"])
    if v.get("default_mode", s["default_mode"]) not in modes:
        v["default_mode"] = modes[0]
    return {"space": svc.store.update_space(space_id, v)}


@router.post("/api/spaces/{space_id}/reset")
def reset_space(svc: Svc, space_id: int) -> dict[str, Any]:
    s = space_or_404(svc, space_id)
    if s["key"] not in BUILTIN_BY_KEY:
        raise HTTPException(422, "Only built-in spaces can be reset.")
    return {"space": svc.store.reset_space(space_id)}


@router.post("/api/spaces/{space_id}/copy")
def copy_space(svc: Svc, space_id: int) -> dict[str, Any]:
    """Your own copy of a space (with its resources; memory and sessions stay with the original)."""
    s = space_or_404(svc, space_id)
    v = {k: s[k] for k in ("description", "persona", "modes", "default_mode", "rubric", "focus_areas",
                           "context_label", "turn_model", "report_model", "color")}
    v["name"] = f"{s['name']} (copy)"[:60]
    v["modes"] = [m for m in v["modes"] if m != one_way.MODE] or ["interview"]  # Interview prep only
    v["default_mode"] = v["default_mode"] if v["default_mode"] in v["modes"] else v["modes"][0]
    new = svc.store.add_space(v)
    for r in svc.store.resources(space_id):
        svc.store.add_resource(new["id"], r["title"], r["text"], filename=r["filename"], use_by_default=r["use_by_default"])
    return {"space": svc.store.space(new["id"])}


@router.delete("/api/spaces/{space_id}")
def delete_space(svc: Svc, space_id: int) -> dict[str, Any]:
    s = space_or_404(svc, space_id)
    if s["builtin"]:
        raise HTTPException(422, "Built-in spaces can be hidden, not deleted.")
    svc.store.delete_space(space_id)
    return {"ok": True}

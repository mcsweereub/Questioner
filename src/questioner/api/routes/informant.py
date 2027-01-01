"""The Informant: company research as a resource."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import Field

from ... import actions, informant
from ...jobs import Job, JobError
from ..deps import Services, Strict, Svc, space_or_404, submit

router = APIRouter()


class CompanyIn(Strict):
    space_id: int
    company_number: str = Field(pattern=informant.COMPANY_NUMBER_RX)
    role_id: int | None = None  # add the research to this interview's resources


class LookupIn(CompanyIn):
    website: str = Field(default="", max_length=300, pattern=r"^(https?://\S+)?$")


def informant_call(svc: Services, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except informant.InformantError as e:
        raise HTTPException(502, str(e)) from e


@router.get("/api/informant")
def informant_status(svc: Svc) -> dict[str, Any]:
    return svc.informant.status()


@router.get("/api/informant/saved")
def informant_saved(svc: Svc, fresh: bool = False) -> dict[str, Any]:
    """Companies The Informant has already researched (its index, newest first)."""
    data = informant_call(svc, svc.informant.saved, fresh=fresh)
    rows = [{k: c.get(k) for k in ("company_number", "name", "status", "website", "description", "sectors",
                                    "generated_at")} | {"title": (c.get("wikipedia") or {}).get("title")
                                                        if isinstance(c.get("wikipedia"), dict) else None}
            for c in data["companies"] if isinstance(c, dict) and c.get("company_number")]
    rows.sort(key=lambda c: str(c.get("generated_at") or ""), reverse=True)
    return {"companies": rows}


@router.get("/api/informant/search")
def informant_search(svc: Svc, q: str) -> dict[str, Any]:
    """Companies House matches for a name (to research one that isn't saved yet)."""
    q = q.strip()
    if not 2 <= len(q) <= 120:
        raise HTTPException(422, "Type 2 to 120 characters.")
    return {"results": informant_call(svc, svc.informant.search, q)}


@router.post("/api/informant/use")
def informant_use(svc: Svc, body: CompanyIn) -> dict[str, Any]:
    """A saved profile becomes a resource of the space (updated in place if added before)."""
    space = space_or_404(svc, body.space_id)
    profile = informant_call(svc, svc.informant.profile, body.company_number)
    if not profile:
        raise HTTPException(404, "The Informant has no saved profile for that company.")
    return actions.add_company_research(svc.store, space, profile, body.role_id)


@router.post("/api/informant/lookup")
def informant_lookup(svc: Svc, body: LookupIn) -> dict[str, Any]:
    """Research a company now (a few minutes), then add it as a resource. One at a time."""
    space = space_or_404(svc, body.space_id)
    ok, why = informant.check(svc.informant.get_dir())
    if not ok:
        raise HTTPException(409, why)
    if any(j["kind"] == "company" for j in svc.jobs.active()):
        raise HTTPException(409, "A company is already being researched; wait for it to finish.")

    def work(job: Job) -> dict[str, Any]:
        job.note("Starting The Informant (it can take a minute to load)…")
        try:
            result = svc.informant.lookup(body.company_number, website=body.website, progress=job.note, cancel=job.cancel)
        except informant.InformantError as e:
            raise JobError(str(e)) from e
        profile = result.get("profile")
        if not isinstance(profile, dict):
            raise JobError("The Informant returned no profile.")
        return actions.add_company_research(svc.store, space, profile, body.role_id)

    return submit(svc, "company", f"Researching company {body.company_number}", work, lane="lookup")

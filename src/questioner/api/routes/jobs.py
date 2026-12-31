"""Background jobs."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from ..deps import Svc

router = APIRouter()


@router.get("/api/jobs/{job_id}")
def get_job(svc: Svc, job_id: str) -> dict[str, Any]:
    j = svc.jobs.get(job_id)
    if not j:
        raise HTTPException(404, "No such job (Questioner may have restarted).")
    return {"job": j}


@router.post("/api/jobs/{job_id}/cancel")
def cancel_job(svc: Svc, job_id: str) -> dict[str, Any]:
    return {"ok": svc.jobs.cancel(job_id)}

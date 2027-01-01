"""Progress over past sessions."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ... import progress
from ..deps import Svc, space_or_404

router = APIRouter()


@router.get("/api/progress")
def get_progress(svc: Svc, space_id: int | None = None) -> dict[str, Any]:
    if space_id is not None:
        space_or_404(svc, space_id)
    return progress.progress(svc.store, space_id)

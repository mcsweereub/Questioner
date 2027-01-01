"""Health, the status the UI polls, and the session the CLI asked to open."""

from __future__ import annotations

from importlib.metadata import version
from typing import Any

from fastapi import APIRouter

from ... import APP_ID, claude
from ..deps import Svc

router = APIRouter()


@router.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "app": APP_ID, "version": version("questioner")}


@router.get("/api/status")
def status(svc: Svc) -> dict[str, Any]:
    """Cheap: the UI polls it to notice changes made by background jobs."""
    s = svc.store.settings()
    counts = svc.store.one("SELECT (SELECT COUNT(*) FROM spaces WHERE archived = 0) AS spaces,"
                           " (SELECT COUNT(*) FROM sessions) AS sessions,"
                           " (SELECT COUNT(*) FROM sessions WHERE status = 'live') AS live") or {}
    return {"app": APP_ID, "version": version("questioner"), "revision": svc.store.revision(), "counts": counts,
            "jobs": svc.jobs.active(), "settings": s,
            "turn_model": claude.choose_turn_model(s.get("turn_model")),
            "report_model": claude.choose_model(s.get("report_model")), "hub_model": claude.hub_model(),
            "open_session": svc.store.meta("open_session") or None}


@router.post("/api/open-session/done")
def open_session_done(svc: Svc) -> dict[str, Any]:
    """The UI opened the session the CLI asked for (`questioner prepare`): clear the request."""
    if svc.store.meta("open_session"):
        svc.store.set_meta("open_session", 0)
    return {"ok": True}

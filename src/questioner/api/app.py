"""Questioner's local API (hub backend contract v1: loopback only, /health open, token on the rest)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from .. import (
    claude,
    covr,
    informant,
    tts,
    voice,
)
from .. import settings as paths
from ..hubcontract import HubGuard, SecurityHeaders
from ..jobs import Jobs
from ..live import Live
from ..store import Store
from ..turn import LOG_NAME, ShadowLog
from . import routes
from .deps import (
    Services,
    purge_audio,
)

Short = Field(max_length=200)


def create_app(store: Store, *, token: str, origins: list[str] | None = None, docs: bool = False,
               static_dir: Path | None = None, complete=None, jobs: Jobs | None = None, live: Live | None = None,
               speech: voice.Voice | None = None, covr_app: covr.Covr | None = None, piper: tts.Piper | None = None,
               phonon: tts.Phonon | None = None, opener=None, informant_app: informant.Informant | None = None, audio: voice.AudioStore | None = None):
    """`complete`: the structured Claude call (claude.complete; tests pass a fake). `live`: the live-call
    manager (tests pass one with a fake conversation factory). `speech`: microphone + Whisper (tests pass
    one with a fake microphone and transcriber). `covr_app` / `informant_app`: Covr's and The Informant's CLIs
    (tests pass them with fake runners)."""
    svc = Services(
        store=store,
        complete=complete or claude.complete,
        jobs=jobs or Jobs(),
        live=live or Live(store),
        mic=speech or voice.Voice(shadow=ShadowLog(paths.data_dir() / LOG_NAME)),
        engines={"phonon": phonon or tts.Phonon(), "piper": piper or tts.Piper()},
        opener=opener or routes.transcripts.default_opener,
        audio=audio or voice.AudioStore(paths.data_dir() / "audio"),
        covr=covr_app or covr.Covr(lambda: covr.folder(store.settings().get("covr_dir") or "")),
        informant=informant_app or informant.Informant(
            lambda: informant.folder(store.settings().get("informant_dir") or "")),
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        svc.mic.cancel()
        svc.live.close_all()
        svc.store.close()

    app = FastAPI(title="Questioner API", version=version("questioner"), lifespan=lifespan,
                  docs_url="/docs" if docs else None, redoc_url=None, openapi_url="/openapi.json" if docs else None)
    app.state.services = svc
    purge_audio(svc)

    app.include_router(routes.status.router)
    app.include_router(routes.progress.router)
    app.include_router(routes.settings.router)
    app.include_router(routes.spaces.router)
    app.include_router(routes.resources.router)
    app.include_router(routes.sessions.router)
    app.include_router(routes.interviews.router)
    app.include_router(routes.turns.router)
    app.include_router(routes.accuracy.router)
    app.include_router(routes.sessions.lifecycle_router)
    app.include_router(routes.covr.router)
    app.include_router(routes.informant.router)
    app.include_router(routes.covr.answers_router)
    app.include_router(routes.transcripts.router)
    app.include_router(routes.notes.router)
    app.include_router(routes.tts.router)
    app.include_router(routes.voice.router)
    # -- jobs ----------------------------------------------------------------------------------
    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        j = svc.jobs.get(job_id)
        if not j:
            raise HTTPException(404, "No such job (Questioner may have restarted).")
        return {"job": j}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict[str, Any]:
        return {"ok": svc.jobs.cancel(job_id)}

    # The page shell and assets hold no data and must load before the UI can send the token.
    if static_dir and (static_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")
    guarded = HubGuard(app, token, open_paths={"/", "/index.html", "/favicon.svg"}, open_prefixes=("/assets/",))
    origins = list(origins or [])
    secured = SecurityHeaders(guarded, origins=origins)
    if not origins:
        return secured  # same origin only (the desktop window loads the UI from this server)
    # The hub (or Vite dev server) is another loopback origin. CORS sits outside the guard so
    # preflights, which never carry the token, are answered.
    return CORSMiddleware(secured, allow_origins=origins, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                          allow_headers=["X-Hub-Token", "Content-Type"], expose_headers=["X-Sample-Rate"])

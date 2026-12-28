"""The end-of-session report: measured delivery + Claude's feedback, topics and updated space memory.

Runs as a background job (Opus by default, ~30-60 s). On success the session gets its report (with
the delivery stats alongside), a title, its topic segments, and the space's memory is replaced by
the report's merged memory. On failure the session stays "ended" with report_error set, and the
report can be retried.
"""

from __future__ import annotations

from typing import Any

from . import claude, one_way, prompts
from .delivery import answers, delivery
from .jobs import Job, JobError
from .store import Store, now

MIN_ANSWERS = 1


def session_resources(store: Store, session: dict[str, Any]) -> list[dict[str, Any]]:
    ids = list((session.get("setup") or {}).get("resource_ids") or [])
    if not session.get("space_id") or not ids:
        return []
    return [r for r in store.resources_by_ids(ids) if r["space_id"] == session["space_id"]]


def build(store: Store, complete, session_id: int, job: Job | None = None) -> dict[str, Any]:
    session = store.session(session_id)
    if not session:
        raise JobError("That session no longer exists.")
    space = store.space(session["space_id"]) if session.get("space_id") else None
    if not space:
        raise JobError("This session's space was deleted, so there's no rubric to report against.")
    turns = store.turns(session_id)
    if len(answers(turns)) < MIN_ANSWERS:
        store.update_session(session_id, {"report_error": "Nothing to report on: you didn't answer anything."})
        raise JobError("Nothing to report on: you didn't answer anything.")
    settings = store.settings()
    model = claude.choose_model(space.get("report_model") or settings.get("report_model"))
    stats = delivery(turns)
    if job:
        job.note(f"Writing your report with {model.replace('claude-', '')}…")
    result = complete(prompts.report_system(space, session["mode"], settings.get("spelling", "british")),
                      prompts.report_user(space, session, turns, session_resources(store, session), stats),
                      prompts.Report, model=model, feature="report")
    if result.value is None:
        store.update_session(session_id, {"report_error": result.error or "The report failed."})
        raise JobError(result.error or "The report failed.")
    rep: prompts.Report = result.value  # type: ignore[assignment]
    data = rep.model_dump()
    memory = data.pop("memory", "").strip()
    data["delivery"] = stats
    if session["mode"] == one_way.MODE:
        data["timing"] = one_way.timing(turns)
    data["generated_at"] = now()
    store.update_session(session_id, {"report": data, "report_model": model, "report_error": "", "status": "reported",
                                      "title": rep.title.strip()[:120] or session["title"]})
    store.replace_segments(session_id, [t.model_dump() for t in rep.topics])
    if memory:
        store.update_space(space["id"], {"memory": memory[:prompts.MAX_MEMORY_CHARS]})
    return {"session_id": session_id, "seconds": round(result.seconds, 1)}

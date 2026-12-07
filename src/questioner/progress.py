"""Progress across sessions: scores, rubric criteria and measured delivery over time (per space or overall).

Everything comes from stored reports (Claude's scores) and their measured delivery stats; nothing new is
asked of Claude. Only reported sessions count. Points are in chronological order, oldest first.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from .store import Store

DELIVERY_KEYS = ("avg_words", "wpm", "fillers_per_100", "avg_lead_seconds")


def _minutes(start: str | None, end: str | None) -> float | None:
    try:
        return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60, 1)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _avg(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 1) if xs else None


def progress(store: Store, space_id: int | None = None) -> dict[str, Any]:
    sql = ("SELECT s.id, s.space_id, s.space_name, s.title, s.mode, s.started_at, s.ended_at, s.report FROM sessions s"
           " WHERE s.status = 'reported' AND s.report <> ''")
    params: list[Any] = []
    if space_id is not None:
        sql += " AND s.space_id = ?"
        params.append(space_id)
    rows = store.all(sql + " ORDER BY s.started_at, s.id", params)
    points, criteria = [], []
    for r in rows:
        try:
            rep = json.loads(r["report"])
        except json.JSONDecodeError:
            continue
        rubric = {x["criterion"]: x["score"] for x in rep.get("rubric") or [] if x.get("criterion")}
        for c in rubric:
            if c not in criteria:
                criteria.append(c)
        d = rep.get("delivery") or {}
        points.append({"id": r["id"], "space_id": r["space_id"], "space_name": r["space_name"], "title": r["title"],
                       "mode": r["mode"], "started_at": r["started_at"], "minutes": _minutes(r["started_at"], r["ended_at"]),
                       "score": rep.get("overall_score"), "rubric": rubric, "answers": d.get("answers") or 0,
                       "delivery": {k: d.get(k) for k in DELIVERY_KEYS}})
    # The space's current rubric order first, then criteria only older reports used.
    if space_id is not None:
        space = store.space(space_id)
        current = [x["name"] for x in (space or {}).get("rubric") or []]
        criteria = [c for c in current if c in criteria] + [c for c in criteria if c not in current]

    scores = [p["score"] for p in points if isinstance(p["score"], int | float)]
    k = min(3, len(scores) // 2)
    latest = None
    if points:
        last = store.session(points[-1]["id"]) or {}
        rep = last.get("report") or {}
        latest = {"id": last.get("id"), "title": last.get("title"), "started_at": last.get("started_at"),
                  "improvements": rep.get("improvements") or [], "next_steps": rep.get("next_steps") or []}
    return {
        "points": points,
        "criteria": criteria,
        "summary": {
            "sessions": len(points),
            "answers": sum(p["answers"] for p in points),
            "minutes": round(sum(p["minutes"] or 0 for p in points)),
            "avg_score": _avg(scores),
            # First few vs latest few: only once there are at least two sessions on each side.
            "early_avg": _avg(scores[:k]) if k >= 1 else None,
            "recent_avg": _avg(scores[-k:]) if k >= 1 else None,
            "window": k,
        },
        "latest": latest,
    }

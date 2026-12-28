"""One-way (recorded) interview practice: set questions, a timer, nobody there.

No Claude is involved between questions. When the session is created the questions are picked from the
role's likely questions and stored in `setup.one_way` with the timings. Each answer is then stored as two
turns: the question (speaker claude, kind "question") and your answer (with `used_ms` of `limit_ms`, an
empty text if you said nothing). The report reads those turns like any other interview.

Time used is measured from the start of the answer to your last word (not to when you pressed Done), so
trailing silence doesn't count. Design and evidence: claude-config
research/interview-preparation/one-way-video.md.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .store import Store

MODE = "one_way"
PREP_SECONDS = 30
ANSWER_SECONDS = 120
QUESTIONS = 6
# Speech this close to the limit counts as running out of time.
RAN_OUT_MS = 1500


class OneWayError(Exception):
    pass


def pick_questions(store: Store, role_id: int, count: int) -> list[str]:
    """The role's likely questions, the least practised one-way first, then most likely first (their order)."""
    asked: Counter[str] = Counter()
    for s in store.role_sessions(role_id):
        if s["mode"] == MODE:
            asked.update(t["text"] for t in store.turns(s["id"]) if t["kind"] == "question")
    questions = [q["question"] for q in store.prep_questions(role_id)]
    return sorted(questions, key=lambda q: asked[q])[:max(1, count)]  # stable: ties keep their order


def config(setup: dict[str, Any], remembered: dict[str, Any], questions: list[str]) -> dict[str, Any]:
    """The session's `setup.one_way`: what was chosen now, else last time for this role, else the defaults."""
    def pick(key: str, default: Any) -> Any:
        for source in (setup, remembered):
            if source.get(key) is not None:
                return source[key]
        return default

    return {"questions": questions, "prep_seconds": int(pick("prep_seconds", PREP_SECONDS)),
            "answer_seconds": int(pick("answer_seconds", ANSWER_SECONDS)), "rerecord": bool(pick("rerecord", False))}


def record_answer(store: Store, session: dict[str, Any], question: int, *, text: str = "", spoken: bool = False,
                  audio_ms: int | None = None, lead_ms: int | None = None,
                  used_ms: int | None = None) -> list[dict[str, Any]]:
    """Store question number `question` (from 0) and its answer; returns the two turns. Questions are
    answered in order and each only once."""
    cfg = (session.get("setup") or {}).get(MODE)
    if session["mode"] != MODE or not cfg:
        raise OneWayError("This isn't a one-way practice session.")
    limit = cfg["answer_seconds"] * 1000
    if spoken:  # start of the recording to your last word
        used_ms = (lead_ms or 0) + audio_ms if audio_ms else 0
    used_ms = max(0, min(limit, used_ms or 0))
    sid = session["id"]
    with store.lock:  # two requests for the same question mustn't both get through
        done = sum(1 for t in store.turns(sid) if t["kind"] == "question")
        if question != done or question >= len(cfg["questions"]):
            raise OneWayError("That question has already been answered.")
        q = store.add_turn(sid, "claude", cfg["questions"][question], kind="question")
        a = store.add_turn(sid, "you", text.strip(), spoken=spoken, audio_ms=audio_ms, lead_ms=lead_ms,
                           used_ms=used_ms, limit_ms=limit)
    return [q, a]


def timing(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each question asked with the time used against the limit."""
    out: list[dict[str, Any]] = []
    question = ""
    for t in turns:
        if t["kind"] == "question":
            question = t["text"]
        elif t["speaker"] == "you" and t.get("limit_ms"):
            used, limit = t.get("used_ms") or 0, t["limit_ms"]
            out.append({"question": question, "turn": t["idx"], "used_seconds": round(used / 1000),
                        "limit_seconds": round(limit / 1000), "ran_out": used >= limit - RAN_OUT_MS,
                        "answered": bool((t.get("text") or "").strip())})
    return out

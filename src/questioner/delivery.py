"""Delivery measured from the transcript, not guessed by Claude: answer lengths, pace, filler words.

Pace and thinking time (the pause before you start speaking) need audio timings, so they only
appear for spoken answers. Filler words are counted from the
transcript; speech recognition drops some of them, so treat the count as a floor.
"""

from __future__ import annotations

import re
from typing import Any

FILLERS = re.compile(r"\b(?:u+m+|u+h+|e+r+m+|er|you know|i mean|sort of|kind of|basically)\b", re.I)
LONG_ANSWER_WORDS = 300  # about two and a half minutes spoken


def words(text: str) -> int:
    return len(re.findall(r"[\w'’-]+", text or ""))


def answers(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [t for t in turns if t["speaker"] == "you" and t.get("kind", "speech") == "speech" and (t.get("text") or "").strip()]


def delivery(turns: list[dict[str, Any]]) -> dict[str, Any]:
    ans = answers(turns)
    if not ans:
        return {"answers": 0}
    counts = [words(t["text"]) for t in ans]
    total = sum(counts)
    fillers = sum(len(FILLERS.findall(t["text"])) for t in ans)
    spoken = [(words(t["text"]), t["audio_ms"]) for t in ans if t.get("spoken") and (t.get("audio_ms") or 0) > 3000]
    spoken_words = sum(w for w, _ in spoken)
    spoken_min = sum(ms for _, ms in spoken) / 60000
    leads = [t["lead_ms"] for t in ans if t.get("spoken") and t.get("lead_ms") is not None]
    out: dict[str, Any] = {
        "answers": len(ans),
        "total_words": total,
        "avg_words": round(total / len(ans)),
        "max_words": max(counts),
        "long_answers": sum(1 for c in counts if c > LONG_ANSWER_WORDS),
        "fillers": fillers,
        "fillers_per_100": round(100 * fillers / total, 1) if total else 0,
        "spoken_answers": len(spoken),
        "wpm": round(spoken_words / spoken_min) if spoken_min > 0.2 else None,
        "avg_lead_seconds": round(sum(leads) / len(leads) / 1000, 1) if leads else None,
        "per_answer": [{"turn": t["idx"], "words": c, "seconds": round((t.get("audio_ms") or 0) / 1000) or None,
                        "lead_seconds": round(t["lead_ms"] / 1000, 1) if t.get("lead_ms") is not None else None}
                       for t, c in zip(ans, counts, strict=True)],
    }
    for row, t in zip(out["per_answer"], ans, strict=True):
        if t.get("limit_ms"):  # one-way mode: time used against the limit
            row |= {"used_seconds": round((t.get("used_ms") or 0) / 1000), "limit_seconds": round(t["limit_ms"] / 1000)}
    return out

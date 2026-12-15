"""Claude fixes words the speech model clearly mis-heard ("pick H1" -> "pick each one"), conservatively.

The transcript is evidence of how the user speaks (delivery stats, the report), so a fix may only swap a
short mis-heard span for what they said. Every fix is checked here before it's applied:
- the turn is one of the user's spoken answers that they haven't corrected themselves;
- `heard` is short (<= 6 words) and occurs in the turn as whole words; `meant` is <= 8 words;
- filler words and negations are unchanged (a fix can't tidy "um"s or flip a "not");
- Claude marked it certain; at most MAX_PER_TURN fixes per turn.
The speech model's own text is kept (`heard` column) and each fix is listed on the turn, so any fix can be
undone. A re-check from the recording replaces the text and clears the fixes.
"""

from __future__ import annotations

import re
from typing import Any

from . import claude, prompts, voice
from .delivery import FILLERS
from .jobs import Job, JobError
from .store import Store

MAX_PER_TURN = 12
NEGATIONS = re.compile(r"\b(?:not|no|never|none|nothing|nobody|cannot)\b|n't\b", re.I)


def _span(text: str, words: str) -> re.Match[str] | None:
    """`words` in `text` as whole words (case-sensitive first, then not)."""
    pat = (r"(?<![\w.])" if words[:1].isalnum() else "") + re.escape(words) + (r"(?![\w])" if words[-1:].isalnum() else "")
    return re.search(pat, text) or re.search(pat, text, re.I)


def check(turn: dict[str, Any], fix: dict[str, Any], text: str) -> str:
    """'' if the fix may be applied to `text`, else why not."""
    heard, meant = " ".join(fix.get("heard", "").split()), " ".join(fix.get("meant", "").split())
    if turn["speaker"] != "you" or turn.get("kind") != "speech" or turn.get("edited"):
        return "not an uncorrected answer"
    if not heard or not meant or heard == meant:
        return "nothing to change"
    if len(heard.split()) > 6 or len(meant.split()) > 8:
        return "too long to be a mis-hearing"
    if len(FILLERS.findall(heard)) != len(FILLERS.findall(meant)):
        return "changes filler words"
    if len(NEGATIONS.findall(heard)) != len(NEGATIONS.findall(meant)):
        return "changes the meaning"
    if not _span(text, heard):
        return "not in the transcript"
    return ""


def apply(text: str, heard: str, meant: str) -> str:
    m = _span(text, heard)
    return text[:m.start()] + meant + text[m.end():] if m else text


def run(store: Store, complete, session_id: int, *, force: bool = False, job: Job | None = None,
        model: str | None = None) -> dict[str, Any]:
    """Ask Claude for fixes and apply the ones that pass. Without `force`, only answers not checked since
    their last re-check (empty `heard`) are looked at. Returns {checked, fixed, rejected}."""
    session = store.session(session_id)
    if not session:
        raise JobError("That session no longer exists.")
    turns = store.turns(session_id)
    todo = [t for t in turns if t["speaker"] == "you" and t["kind"] == "speech" and t["text"].strip()
            and not t["edited"] and (force or not t["heard"])]
    if not todo:
        return {"checked": 0, "fixed": 0, "rejected": 0}
    settings = store.settings()
    setup = session.get("setup") or {}
    own = voice.own_words(settings.get("my_words", ""))
    from .report import session_resources  # report imports a lot; only needed here

    vocab = voice.vocabulary(" ".join([setup.get("context", ""), *(setup.get("focus") or [])]),
                             *(r["text"][:20_000] for r in session_resources(store, session)))
    model = model or claude.choose_turn_model(settings.get("turn_model"))
    if job:
        job.note(f"Checking {len(todo)} answers for mis-heard words…")
    r = complete(prompts.fix_system(settings.get("spelling", "british")),
                 prompts.fix_user(session, turns, vocab, own), prompts.TranscriptFixes, model=model,
                 feature="transcript-fix")
    if r.value is None:
        raise JobError(r.error or "Checking the transcript failed.")
    by_idx = {t["idx"]: t for t in todo}
    texts = {t["idx"]: t["text"] for t in todo}
    added: dict[int, list[dict[str, str]]] = {i: [] for i in by_idx}
    rejected = 0
    for f in r.value.fixes:  # type: ignore[attr-defined]
        t = by_idx.get(f.turn)
        fix = {"heard": " ".join(f.heard.split()), "meant": " ".join(f.meant.split()), "why": f.why.strip()[:200]}
        if (t is None or not f.certain or len(added[f.turn]) + len(t["fixes"]) >= MAX_PER_TURN
                or check(t, fix, texts[f.turn])):
            rejected += 1
            continue
        m = _span(texts[f.turn], fix["heard"])
        fix["heard"] = m.group(0) if m else fix["heard"]  # as it's written in the transcript
        texts[f.turn] = apply(texts[f.turn], fix["heard"], fix["meant"])
        added[f.turn].append(fix)
    fixed = 0
    for idx, t in by_idx.items():
        cur = store.turn(t["id"])
        if not cur or cur["edited"] or cur["text"] != t["text"]:
            continue  # changed meanwhile (you edited it, or a re-check landed): leave it
        values: dict[str, Any] = {"heard": cur["heard"] or cur["text"]}
        if added[idx]:
            values.update(text=texts[idx], fixes=[*cur["fixes"], *added[idx]])
            fixed += len(added[idx])
        store.update_turn(t["id"], values)
    return {"checked": len(todo), "fixed": fixed, "rejected": rejected}


def undo(store: Store, turn_id: int, n: int) -> dict[str, Any]:
    """Put back what the speech model heard for fix n. Raises ValueError if the words aren't there any more."""
    t = store.turn(turn_id)
    if not t or not 0 <= n < len(t["fixes"]):
        raise ValueError("No such fix.")
    fix = t["fixes"][n]
    if not _span(t["text"], fix["meant"]):
        raise ValueError("Those words have changed since; edit the answer instead.")
    rest = [f for i, f in enumerate(t["fixes"]) if i != n]
    return store.update_turn(turn_id, {"text": apply(t["text"], fix["meant"], fix["heard"]), "fixes": rest})  # type: ignore[return-value]



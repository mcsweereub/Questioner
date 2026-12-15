"""Interview prep, organised by company and role.

A role (Backend Engineer at Monzo) is a saved instance you come back to: its details (stage, format), its
own resources (the advert, research, a CV copy), its likely questions with your bullet-point answers, and
every practice interview you've done for it. Roles are grouped by company, so a second role at the same
company sits beside the first.

- Resources belong to one role. The library (every resource in Interview prep, generally useful ones first)
  lets you copy one from another interview; copies are independent.
- Likely questions: Claude (the report model: quality matters, it runs once) lists the questions this
  interview is most likely to ask, from the role, its material and what earlier practice runs said to work
  on. You write bullet points under each; they're snapshotted into each practice session (`setup.prep`), so
  the interviewer asks some of them and the report says whether you used your points.
- Notes: answers go to Orpheus Notes through the inbox (append-only), one note per role in the Interviews
  folder, one entry per question. Only answers that changed since they were last sent go; a changed answer
  is added again marked "(updated)".
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from . import claude, notes, prompts
from .jobs import Job, JobError
from .store import Store, now

NOTES_FOLDER = "Interviews"
FIRST_COUNT = 15  # likely questions the first time
MORE_COUNT = 8    # "Suggest more"
MAX_QUESTIONS = 60


class InterviewError(Exception):
    pass


def interview_space(store: Store) -> dict[str, Any] | None:
    return next((s for s in store.spaces() if s.get("key") == "interview"), None)


def label(role: dict[str, Any]) -> str:
    return f"{role['title']} at {role['company']}"


def practice_context(role: dict[str, Any]) -> str:
    """The practice session's context: the role and company, then your details."""
    details = " ".join((role.get("details") or "").split())
    return (label(role) + (f". {details}" if details else ""))[:2000]


def create_role(store: Store, company: str, title: str, details: str = "", *, company_number: str = "",
                covr_application_id: int | None = None, covr_label: str = "",
                copy_ids: list[int] | None = None) -> dict[str, Any]:
    """A role at a company (the company is created if it's new; names match ignoring case). The same role
    at the same company again is the existing role (another interview for it is logged there): its empty
    details and Covr link are filled in. `copy_ids`: library resources (e.g. your generally useful CV)
    copied into the role."""
    company, title = " ".join(company.split()), " ".join(title.split())
    if not company or not title:
        raise InterviewError("Give the company and the role.")
    space = interview_space(store)
    if not space:
        raise InterviewError("The Interview prep space is missing.")
    c = store.add_company(company, company_number)
    role = store.role_named(c["id"], title)
    if role:
        fill = {k: v for k, v in (("details", details.strip()[:4000]), ("covr_application_id", covr_application_id),
                                  ("covr_label", covr_label)) if v and not role[k]}
        role = store.update_role(role["id"], {**fill, "archived": False}) if fill or role["archived"] else role
    else:
        role = store.add_role(c["id"], title, details.strip()[:4000], covr_application_id=covr_application_id,
                              covr_label=covr_label)
    assert role is not None
    for r in store.resources_by_ids(copy_ids or []):
        if r["space_id"] == space["id"]:
            copy_resource(store, r, role["id"])
    return role


def copy_resource(store: Store, res: dict[str, Any], role_id: int) -> dict[str, Any]:
    """An independent copy of a resource for another role (same title, so it's easy to recognise)."""
    existing = next((r for r in store.role_resources(role_id) if r["title"] == res["title"] and r["text"] == res["text"]), None)
    if existing:
        return existing
    return store.add_resource(res["space_id"], res["title"], res["text"], filename=res.get("filename") or "",
                              use_by_default=True, role_id=role_id)


def weak_spots(store: Store, role_id: int) -> list[str]:
    """What this role's practice reports said to work on, newest first."""
    out: list[str] = []
    for row in store.role_sessions(role_id):
        s = store.session(row["id"])
        for w in ((s or {}).get("report") or {}).get("improvements") or []:
            if w not in out:
                out.append(w)
    return out[:12]


def generate(store: Store, complete, role_id: int, *, job: Job | None = None) -> dict[str, Any]:
    """Claude lists likely questions this role doesn't have yet (15 the first time, then 8 more)."""
    role = store.role(role_id)
    space = interview_space(store)
    if not role or not space:
        raise JobError("That interview no longer exists.")
    have = store.prep_questions(role_id)
    if len(have) >= MAX_QUESTIONS:
        raise JobError(f"This interview already has {MAX_QUESTIONS} questions.")
    count = MORE_COUNT if have else FIRST_COUNT
    settings = store.settings()
    model = claude.choose_model(space.get("report_model") or settings.get("report_model"))
    if job:
        job.note(f"Working out the likely questions with {model.replace('claude-', '')}…")
    resources = [r for r in store.role_resources(role_id) if r["use_by_default"]]
    r = complete(prompts.prep_system(space, settings.get("spelling", "british")),
                 prompts.prep_user(role, resources, [q["question"] for q in have], weak_spots(store, role_id), count),
                 prompts.PrepQuestions, model=model, feature="prep-questions")
    if r.value is None:
        raise JobError(r.error or "Couldn't list the likely questions.")
    seen = {_norm(q["question"]) for q in have}
    added = 0
    for q in r.value.questions:  # type: ignore[attr-defined]
        text = " ".join(q.question.split())[:400]
        if not text or _norm(text) in seen or len(have) + added >= MAX_QUESTIONS:
            continue
        seen.add(_norm(text))
        store.add_prep_question(role_id, text, category=q.category, why=" ".join(q.why.split())[:300])
        added += 1
    store.update_role(role_id, {})  # touch: it's the interview you're working on
    return {"added": added, "role_id": role_id}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def prep_snapshot(store: Store, role_id: int) -> list[dict[str, str]]:
    """The role's questions and your bullets, as carried into a practice session."""
    return [{"question": q["question"], "bullets": q["bullets"].strip()[:1500]}
            for q in store.prep_questions(role_id)][:prompts.MAX_PREP]


# -- Notes --------------------------------------------------------------------------------------------
def bullets_markdown(text: str) -> str:
    """Your answer as Markdown bullets: one point per line (any leading -, *, • or number is tidied)."""
    lines = []
    for line in (text or "").splitlines():
        indent = "  " if line[:1] in (" ", "\t") and lines else ""
        item = re.sub(r"^\s*(?:[-*•‣◦]|\d+[.)])\s*", "", line).strip()
        if item:
            lines.append(f"{indent}- {item}")
    return "\n".join(lines)


def answer_hash(text: str) -> str:
    return hashlib.sha1(bullets_markdown(text).encode("utf-8")).hexdigest()[:16]


def notes_topic(role: dict[str, Any]) -> str:
    return f"Interview prep: {label(role)}"


def pending_notes(store: Store, role_id: int) -> list[dict[str, Any]]:
    """Answered questions whose bullets changed since they were last sent (or were never sent)."""
    return [q for q in store.prep_questions(role_id)
            if bullets_markdown(q["bullets"]) and answer_hash(q["bullets"]) != q["notes_hash"]]


def send_notes(store: Store, role_id: int) -> dict[str, Any]:
    """Send new and changed answers to Orpheus Notes. Returns {available, sent, topic, reason}."""
    role = store.role(role_id)
    if not role:
        raise InterviewError("That interview no longer exists.")
    topic = notes_topic(role)
    if not notes.inbox():
        return {"available": False, "sent": 0, "topic": topic,
                "reason": "Saving to Notes works when Questioner runs inside Orpheus."}
    todo = pending_notes(store, role_id)
    reqs = []
    for q in todo:
        updated = bool(q["notes_hash"])
        reqs.append({"action": "append", "topic": topic, "folder": NOTES_FOLDER,
                     "title": q["question"] + (" (updated)" if updated else ""),
                     "markdown": bullets_markdown(q["bullets"])
                     + f"\n\n*{q['category'] or 'Question'} · prepared in Questioner for the {label(role)} interview.*",
                     "tags": ["interview-prep", notes.tag(role["company"])]})
    if reqs:
        notes.send(reqs)
        t = now()
        for q in todo:
            store.update_prep_question(q["id"], {"notes_hash": answer_hash(q["bullets"]), "notes_at": t})
    return {"available": True, "sent": len(reqs), "topic": topic, "reason": ""}


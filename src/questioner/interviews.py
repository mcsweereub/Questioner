"""Interview prep, organised by company and role.

A role (Backend Engineer at Monzo) is a saved instance you come back to: its details (stage, format), its
own resources (the advert, research, a CV copy), its likely questions with your bullet-point answers, and
every practice interview you've done for it. Roles are grouped by company, so a second role at the same
company sits beside the first.

- Resources belong to one role. The library (every resource in Interview prep, generally useful ones first)
  lets you copy one from another interview; copies are independent. One resource per role is your CV
  (kind 'cv'); a new interview starts with your latest CV.
- Likely questions: Claude (the report model: quality matters, it runs once) lists the questions this
  interview is most likely to ask, from the role, its material and your CV. Earlier practice runs (for any
  interview) only say which skills to test, never what to ask about. Regenerating replaces the questions
  you haven't answered; answered ones are kept, saved to Notes and removed, or removed. You write bullet
  points under each; they're snapshotted into each practice session (`setup.prep`), so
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
                copy_ids: list[int] | None = None, with_cv: bool = True) -> dict[str, Any]:
    """A role at a company (the company is created if it's new; names match ignoring case). The same role
    at the same company again is the existing role (another interview for it is logged there): its empty
    details and Covr link are filled in. `copy_ids`: library resources copied into the role. A new role
    starts with your latest CV (unless `with_cv` is off or one was copied in)."""
    company, title = " ".join(company.split()), " ".join(title.split())
    if not company or not title:
        raise InterviewError("Give the company and the role.")
    space = interview_space(store)
    if not space:
        raise InterviewError("The Interview prep space is missing.")
    c = store.add_company(company, company_number)
    role = store.role_named(c["id"], title)
    new = role is None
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
    if new and with_cv and not role_cv(store, role["id"]):
        latest = latest_cv(store, space["id"], not_role=role["id"])
        if latest:
            set_cv(store, role["id"], resource_id=latest["id"])
    return role


def copy_resource(store: Store, res: dict[str, Any], role_id: int, *, kind: str | None = None) -> dict[str, Any]:
    """An independent copy of a resource for another role (same title, so it's easy to recognise). A CV
    stays a CV (and replaces the role's CV) unless `kind` says otherwise."""
    kind = (res.get("kind") or "") if kind is None else kind
    if kind == "cv":
        return set_cv(store, role_id, resource_id=res["id"])
    existing = next((r for r in store.role_resources(role_id) if r["title"] == res["title"] and r["text"] == res["text"]), None)
    if existing:
        return existing
    return store.add_resource(res["space_id"], res["title"], res["text"], filename=res.get("filename") or "",
                              use_by_default=True, role_id=role_id, kind=kind)


# -- your CV -------------------------------------------------------------------------------------------
def role_cv(store: Store, role_id: int) -> dict[str, Any] | None:
    return next((r for r in reversed(store.role_resources(role_id)) if r.get("kind") == "cv"), None)


def latest_cv(store: Store, space_id: int, *, not_role: int | None = None) -> dict[str, Any] | None:
    """Your most recently added or changed CV in Interview prep (any interview's, or the space's own)."""
    r = store.one("SELECT id FROM resources WHERE space_id = ? AND kind = 'cv' AND (role_id IS NULL OR role_id <> ?)"
                  " ORDER BY updated_at DESC, id DESC LIMIT 1", (space_id, not_role if not_role is not None else -1))
    return store.resource(r["id"]) if r else None


def cv_summary(r: dict[str, Any] | None) -> dict[str, Any] | None:
    return {k: r[k] for k in ("id", "title", "filename", "chars", "updated_at", "role_id")} if r else None


def set_cv(store: Store, role_id: int, *, resource_id: int | None = None, title: str = "", text: str = "",
           filename: str = "") -> dict[str, Any]:
    """Make a resource (this role's, or a copy of another's) or new text this interview's CV. The role's
    previous CV is removed from this interview (other interviews keep their copies)."""
    role = store.role(role_id)
    space = interview_space(store)
    if not role or not space:
        raise InterviewError("That interview no longer exists.")
    old = [r for r in store.role_resources(role_id) if r.get("kind") == "cv"]
    if resource_id is not None:
        src = store.resource(resource_id)
        if not src or src["space_id"] != space["id"]:
            raise InterviewError("That resource isn't in Interview prep.")
        if src.get("role_id") == role_id:
            cv = store.update_resource(src["id"], {"kind": "cv", "use_by_default": True})
        else:
            same = next((r for r in old if r["text"] == src["text"]), None)
            cv = same or store.add_resource(space["id"], src["title"], src["text"], filename=src.get("filename") or "",
                                            role_id=role_id, kind="cv")
    else:
        if not text.strip():
            raise InterviewError("The CV is empty.")
        cv = store.add_resource(space["id"], title.strip() or filename or "CV", text.strip(), filename=filename,
                                role_id=role_id, kind="cv")
    assert cv is not None
    for r in old:
        if r["id"] != cv["id"]:
            store.delete_resource(r["id"])
    return cv


def weak_spots(store: Store, role_id: int, limit: int = 10) -> list[str]:
    """What practice reports said to work on: this role's first, then other interviews', newest first. They
    gauge how you answer; the prompt keeps their topics out of the questions."""
    space = interview_space(store)
    if not space:
        return []
    rows = store.all("SELECT id FROM sessions WHERE space_id = ? AND status = 'reported'"
                     " ORDER BY (role_id IS ?) DESC, started_at DESC LIMIT 8", (space["id"], role_id))
    out: list[str] = []
    for row in rows:
        s = store.session(row["id"])
        for w in ((s or {}).get("report") or {}).get("improvements") or []:
            if w not in out:
                out.append(w)
    return out[:limit]


def prep_inputs(store: Store, role_id: int) -> str:
    """A fingerprint of what the likely questions are made from: the details, the CV and the ticked
    resources. When it changes, the questions may be out of date."""
    role = store.role(role_id) or {}
    h = hashlib.sha1(" ".join((role.get("details") or "").split()).encode("utf-8"))
    for r in store.role_resources(role_id):
        if r["use_by_default"] or r.get("kind") == "cv":
            h.update(f"\0{r.get('kind')}\0{r['title']}\0{r['text']}".encode())
    return h.hexdigest()[:16]


def questions_stale(store: Store, role_id: int, questions: list[dict[str, Any]]) -> bool:
    if not any(not q["mine"] for q in questions):
        return False
    made_from = (store.role(role_id) or {}).get("prep_inputs") or ""
    return made_from != prep_inputs(store, role_id)


def replace_plan(store: Store, role_id: int, answered: str) -> dict[str, list[int]]:
    """What regenerating does to the current questions. Unanswered ones Claude suggested are replaced (if
    they're still unanswered when the new ones arrive); your own unanswered ones stay. Answered ones:
    answered = keep | save (sent to Notes first, by the caller) | remove."""
    qs = store.prep_questions(role_id)
    return {"blank": [q["id"] for q in qs if not q["mine"] and not q["bullets"].strip()],
            "remove": [q["id"] for q in qs if q["bullets"].strip()] if answered in ("save", "remove") else []}


def generate(store: Store, complete, role_id: int, *, job: Job | None = None,
             replace: dict[str, list[int]] | None = None) -> dict[str, Any]:
    """Claude lists likely questions this role doesn't have yet (15 the first time, then 8 more). With
    `replace` (from `replace_plan`), the new list replaces those questions, once it has arrived."""
    role = store.role(role_id)
    space = interview_space(store)
    if not role or not space:
        raise JobError("That interview no longer exists.")
    going = set((replace or {}).get("blank", [])) | set((replace or {}).get("remove", []))
    have = [q for q in store.prep_questions(role_id) if q["id"] not in going]
    if len(have) >= MAX_QUESTIONS:
        raise JobError(f"This interview already has {MAX_QUESTIONS} questions.")
    count = max(MORE_COUNT, FIRST_COUNT - len(have)) if replace else MORE_COUNT if have else FIRST_COUNT
    settings = store.settings()
    model = claude.choose_model(space.get("report_model") or settings.get("report_model"))
    if job:
        job.note(f"Working out the likely questions with {model.replace('claude-', '')}…")
    used = [r for r in store.role_resources(role_id) if r["use_by_default"] or r.get("kind") == "cv"]
    cv = next((r for r in reversed(used) if r.get("kind") == "cv"), None)
    resources = [r for r in used if r is not cv]
    fingerprint = prep_inputs(store, role_id)
    r = complete(prompts.prep_system(space, settings.get("spelling", "british")),
                 prompts.prep_user(role, resources, [q["question"] for q in have], weak_spots(store, role_id), count,
                                   cv=cv),
                 prompts.PrepQuestions, model=model, feature="prep-questions")
    if r.value is None:
        raise JobError(r.error or "Couldn't list the likely questions.")
    removed = 0
    if replace:
        for q in store.prep_questions(role_id):
            # A question answered while Claude was working is kept.
            if q["id"] in replace.get("remove", []) or (q["id"] in replace.get("blank", []) and not q["bullets"].strip()):
                store.delete_prep_question(q["id"])
                removed += 1
        have = store.prep_questions(role_id)
    seen = {_norm(q["question"]) for q in have}
    added = 0
    for q in r.value.questions:  # type: ignore[attr-defined]
        text = " ".join(q.question.split())[:400]
        if not text or _norm(text) in seen or len(have) + added >= MAX_QUESTIONS:
            continue
        seen.add(_norm(text))
        store.add_prep_question(role_id, text, category=q.category, why=" ".join(q.why.split())[:300])
        added += 1
    store.update_role(role_id, {"prep_inputs": fingerprint})  # also touches: it's the interview you're working on
    return {"added": added, "removed": removed, "role_id": role_id}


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


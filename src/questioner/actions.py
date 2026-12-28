"""What both the API and the `questioner` CLI do: start a session, bring in a Covr application or an
Informant company profile.

Starting a session stores it with its system prompt; the API also warms the call, the CLI doesn't
(the first turn starts Claude Code when the user opens the session).
"""

from __future__ import annotations

from typing import Any

from . import claude, covr, informant, interviews, one_way, prompts
from .spaces import MODES
from .store import Store


class ActionError(Exception):
    pass


def create_session(store: Store, space: dict[str, Any], mode: str, setup: dict[str, Any]) -> dict[str, Any]:
    """setup: focus, resource_ids, context, length, difficulty, feedback (+ covr_application_id, covr_label).
    With role_id (Interview prep): the role's resources, its details as the context unless given, and (with
    use_prep, the default) its prepared questions and your bullets.
    One-way mode needs a role with likely questions; it also takes prep_seconds, answer_seconds, rerecord."""
    if mode not in space["modes"]:
        raise ActionError(f"{space['name']} doesn't offer the {mode} mode (it has: {', '.join(space['modes'])}).")
    setup = dict(setup)
    role = store.role(int(setup["role_id"])) if setup.get("role_id") else None
    if setup.get("role_id") and not role:
        raise ActionError("That interview no longer exists.")
    use_prep = setup.pop("use_prep", True)
    timed = {k: setup.pop(k, None) for k in ("prep_seconds", "answer_seconds", "rerecord")}
    is_one_way = mode == one_way.MODE
    if is_one_way and not role:
        raise ActionError("One-way practice is for a saved interview: pick a company and role in Interview prep.")
    own = {r["id"]: r for r in store.resources(space["id"])}
    if role:
        own.update({r["id"]: r for r in store.role_resources(role["id"])})
        setup["role_id"] = role["id"]
        setup["context"] = (setup.get("context") or "").strip() or interviews.practice_context(role)
        if role.get("covr_application_id") and not setup.get("covr_application_id"):
            setup["covr_application_id"], setup["covr_label"] = role["covr_application_id"], role.get("covr_label") or ""
        # One-way questions always come from the prepared list, so your bullets always go with them.
        setup["prep"] = interviews.prep_snapshot(store, role["id"]) if use_prep or is_one_way else []
        # One-way has no difficulty or focus choice: leave what the other modes remembered.
        chosen_keys = ("length",) if is_one_way else ("length", "difficulty", "focus")
        remembered = {**role["setup"], **{k: setup.get(k) for k in chosen_keys}, "mode": mode}
        if is_one_way:
            questions = one_way.pick_questions(store, role["id"], int(setup.get("length") or one_way.QUESTIONS))
            if not questions:
                raise ActionError("This interview has no likely questions yet: work them out first (step 2).")
            cfg = one_way.config(timed, role["setup"], questions)
            setup[one_way.MODE] = cfg
            setup["focus"] = []
            remembered.update({k: v for k, v in cfg.items() if k != "questions"})
        else:
            remembered["use_prep"] = bool(use_prep)
        store.update_role(role["id"], {"setup": remembered})
    else:
        setup.pop("role_id", None)
    chosen = [own[i] for i in setup.get("resource_ids") or [] if i in own]
    setup["resource_ids"] = [r["id"] for r in chosen]
    setup["focus"] = [f.strip()[:80] for f in setup.get("focus") or [] if f.strip()]
    settings = store.settings()
    system = "" if is_one_way else prompts.conversation_system(
        space, mode, setup, chosen, spelling=settings.get("spelling", "british"), name=settings.get("name", ""))
    turn_model = claude.choose_turn_model(space.get("turn_model"), settings.get("turn_model"))
    title = f"{role['company']} · {role['title']}" if role else f"{space['name']} · {MODES[mode].name}"
    return store.add_session(space=space, mode=mode, setup=setup, system=system, turn_model=turn_model, title=title,
                             role_id=role["id"] if role else None)


def import_covr_application(store: Store, link: covr.Covr, space: dict[str, Any], app_id: int,
                            role_id: int | None = None) -> dict[str, Any]:
    """A Covr application's advert, company research and CV become resources of the space, or of the role
    (updated in place if imported before). Returns {resources, context, application: {id, label, company,
    role}}."""
    data = link.application(app_id)
    a, cv = data.get("application") or {}, data.get("cv") or {}
    role, company = (a.get("role") or "").strip(), (a.get("company") or "").strip()
    label = " at ".join(x for x in (role, company) if x) or f"Covr application {app_id}"
    wanted = [(f"Job advert: {label}", a.get("jd") or "", ""),
              (f"Company research: {company or label}", a.get("company_brief") or "", ""),
              (f"CV: {cv.get('title') or 'from Covr'}", cv.get("text") or "", "cv")]
    existing = {r["title"]: r for r in (store.role_resources(role_id) if role_id else store.resources(space["id"]))}
    out = []
    for title, text, kind in wanted:
        text = text.strip()[:200_000]
        if not text:
            continue
        title = title[:200]
        if kind == "cv" and role_id:  # the CV the application was sent with becomes the interview's CV
            cv_now = interviews.role_cv(store, role_id)
            out.append(cv_now if cv_now and cv_now["text"] == text
                       else interviews.set_cv(store, role_id, title=title, text=text, filename="Covr"))
        elif title in existing:
            out.append(store.update_resource(existing[title]["id"], {"text": text}))
        else:
            out.append(store.add_resource(space["id"], title, text, filename="Covr", role_id=role_id, kind=kind))
    context = label + (f", {a['location'].strip()}" if (a.get("location") or "").strip() else "")
    return {"resources": out, "context": context,
            "application": {"id": app_id, "label": label, "company": company, "role": role}}


def role_from_covr(store: Store, link: covr.Covr, app_id: int, details: str = "",
                   copy_ids: list[int] | None = None, *, with_cv: bool = True) -> dict[str, Any]:
    """A company and role made from a Covr application, with its advert, research and CV as resources."""
    space = interviews.interview_space(store)
    if not space:
        raise ActionError("The Interview prep space is missing.")
    a = link.application(app_id).get("application") or {}
    company, title = (a.get("company") or "").strip(), (a.get("role") or "").strip()
    known = store.one("SELECT id FROM roles WHERE covr_application_id = ? ORDER BY id DESC", (app_id,))
    if known:  # imported before: refresh its material, keep everything else
        import_covr_application(store, link, space, app_id, role_id=known["id"])
        return store.role(known["id"])  # type: ignore[return-value]
    if not company or not title:
        raise ActionError("That Covr application has no company or role yet: fill them in in Covr first.")
    where = (a.get("location") or "").strip()
    role = interviews.create_role(store, company, title, details or (f"Based in {where}." if where else ""),
                                  covr_application_id=app_id, covr_label=f"{title} at {company}", copy_ids=copy_ids,
                                  with_cv=with_cv)
    import_covr_application(store, link, space, app_id, role_id=role["id"])
    return store.role(role["id"])  # type: ignore[return-value]


def add_company_research(store: Store, space: dict[str, Any], profile: dict[str, Any],
                         role_id: int | None = None) -> dict[str, Any]:
    """An Informant profile becomes the space's "Company research (The Informant): <name>" resource,
    updated in place if it was added before. Returns {resource, company: {name, company_number}}."""
    name = informant.company_name(profile)[:150]
    number = str((profile.get("identity") or {}).get("company_number") or "") if isinstance(profile.get("identity"), dict) else ""
    title = f"Company research (The Informant): {name}"[:200]
    text = informant.brief(profile)[:200_000]
    pool = store.role_resources(role_id) if role_id else store.resources(space["id"])
    existing = next((r for r in pool if r["title"] == title), None)
    if existing:
        res = store.update_resource(existing["id"], {"text": text})
    else:
        res = store.add_resource(space["id"], title, text, filename="The Informant", role_id=role_id)
    if role_id and number:
        role = store.role(role_id)
        if role and not role.get("company_number"):
            store.update_company(role["company_id"], {"company_number": number})
    return {"resource": res, "company": {"name": name, "company_number": number}}

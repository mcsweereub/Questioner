"""What both the API and the `questioner` CLI do: start a session, bring in a Covr application.

Starting a session stores it with its system prompt; the API also warms the call, the CLI doesn't
(the first turn starts Claude Code when the user opens the session).
"""

from __future__ import annotations

from typing import Any

from . import claude, covr, prompts
from .spaces import MODES
from .store import Store


class ActionError(Exception):
    pass


def create_session(store: Store, space: dict[str, Any], mode: str, setup: dict[str, Any]) -> dict[str, Any]:
    """setup: focus, resource_ids, context, length, difficulty, feedback (+ covr_application_id, covr_label)."""
    if mode not in space["modes"]:
        raise ActionError(f"{space['name']} doesn't offer the {mode} mode (it has: {', '.join(space['modes'])}).")
    own = {r["id"]: r for r in store.resources(space["id"])}
    setup = dict(setup)
    chosen = [own[i] for i in setup.get("resource_ids") or [] if i in own]
    setup["resource_ids"] = [r["id"] for r in chosen]
    setup["focus"] = [f.strip()[:80] for f in setup.get("focus") or [] if f.strip()]
    settings = store.settings()
    system = prompts.conversation_system(space, mode, setup, chosen, spelling=settings.get("spelling", "british"),
                                         name=settings.get("name", ""))
    turn_model = claude.choose_turn_model(space.get("turn_model"), settings.get("turn_model"))
    title = f"{space['name']} · {MODES[mode].name}"
    return store.add_session(space=space, mode=mode, setup=setup, system=system, turn_model=turn_model, title=title)


def import_covr_application(store: Store, link: covr.Covr, space: dict[str, Any], app_id: int) -> dict[str, Any]:
    """A Covr application's advert, company research and CV become resources of the space (updated in
    place if imported before). Returns {resources, context, application: {id, label}}."""
    data = link.application(app_id)
    a, cv = data.get("application") or {}, data.get("cv") or {}
    role, company = (a.get("role") or "").strip(), (a.get("company") or "").strip()
    label = " at ".join(x for x in (role, company) if x) or f"Covr application {app_id}"
    wanted = [(f"Job advert: {label}", a.get("jd") or ""),
              (f"Company research: {company or label}", a.get("company_brief") or ""),
              (f"CV: {cv.get('title') or 'from Covr'}", cv.get("text") or "")]
    existing = {r["title"]: r for r in store.resources(space["id"])}
    out = []
    for title, text in wanted:
        text = text.strip()[:200_000]
        if not text:
            continue
        title = title[:200]
        if title in existing:
            out.append(store.update_resource(existing[title]["id"], {"text": text}))
        else:
            out.append(store.add_resource(space["id"], title, text, filename="Covr"))
    context = label + (f", {a['location'].strip()}" if (a.get("location") or "").strip() else "")
    return {"resources": out, "context": context, "application": {"id": app_id, "label": label}}

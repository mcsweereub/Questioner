"""`questioner`: the command line Claude Code uses (through the skill `questioner install-skill` writes).

It reads and writes the same database as the app, which notices changes by itself. Output is always
one JSON object: `{"ok": true, ...}`, or `{"ok": false, "error": {"message": ...}}` with exit code 1.

  questioner spaces                       spaces (id, key, name, modes, focus areas, session count)
  questioner sessions [--space S] [--limit N]
  questioner report ID                    a session's report: summary, scores, improvements, answers
  questioner progress [--space S]         scores and delivery over time
  questioner transcript ID                a session's full transcript (turn numbers, timings)
  questioner search WORDS [--space S]     sessions whose transcript contains the words, with snippets
  questioner covr-applications            Covr's applications (to practise for one)
  questioner companies                    companies The Informant has researched (company research)
  questioner interviews                   Interview prep: each company and role, prep progress, sessions
  questioner prep ROLE_ID                 a role's likely questions and the user's bullet-point answers
  questioner prepare --space S [--mode M] [--context TEXT] [--focus F]... [--covr-application ID]
                     [--company NUMBER|NAME] [--role-id ID | --employer NAME --role TITLE] [--no-prep]
                     [--length N] [--difficulty gentle|realistic|tough] [--no-open]
                                          set up a session; the app opens it (the call starts there)
  questioner install-skill [--print] [--dest DIR]

S is a space's id, key (interview, development...) or name. The call itself (voice) happens in the app:
`prepare` asks the open Questioner window to show the session, and Claude can bring Orpheus forward with
the orpheus MCP server's open_in_hub("module:questioner").
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import actions, covr, informant, interviews, progress, settings, transcripts
from .spaces import MODES
from .store import Store


class CliError(Exception):
    pass


def find_space(store: Store, ref: str) -> dict[str, Any]:
    ref = ref.strip()
    spaces = store.spaces()
    if ref.isdigit():
        hit = [s for s in spaces if s["id"] == int(ref)]
    else:
        low = ref.lower()
        hit = ([s for s in spaces if (s["key"] or "") == low or s["name"].lower() == low]
               or [s for s in spaces if s["name"].lower().startswith(low)]
               or [s for s in spaces if low in s["name"].lower()])
    if len(hit) != 1:
        names = ", ".join(f"{s['name']} ({s['key'] or s['id']})" for s in (hit or spaces))
        raise CliError(f"{'Several' if hit else 'No'} spaces match '{ref}'. Spaces: {names}.")
    return hit[0]


def cmd_spaces(store: Store, _a) -> dict[str, Any]:
    return {"spaces": [{"id": s["id"], "key": s["key"], "name": s["name"], "description": s["description"],
                        "modes": s["modes"], "default_mode": s["default_mode"], "focus_areas": s["focus_areas"],
                        "context_label": s["context_label"], "sessions": s["session_count"], "hidden": s["archived"]}
                       for s in store.spaces()]}


def cmd_sessions(store: Store, a) -> dict[str, Any]:
    sid = find_space(store, a.space)["id"] if a.space else None
    keep = ("id", "space_name", "title", "mode", "status", "started_at", "score", "answers")
    return {"sessions": [{k: s.get(k) for k in keep} | {"context": (s.get("setup") or {}).get("context", "")}
                         for s in store.sessions(sid, limit=a.limit)]}


def cmd_report(store: Store, a) -> dict[str, Any]:
    s = store.session(a.id)
    if not s:
        raise CliError(f"No session {a.id}.")
    rep = s.get("report")
    out: dict[str, Any] = {"id": s["id"], "title": s["title"], "space": s["space_name"], "mode": s["mode"],
                           "status": s["status"], "started_at": s["started_at"], "context": s["setup"].get("context", "")}
    if not rep:
        return out | {"report": None, "report_error": s.get("report_error") or ""}
    items = [{k: it.get(k) for k in ("prompt", "you_said", "worked", "improve", "stronger_answer")} for it in rep.get("items") or []]
    return out | {"report": {k: rep.get(k) for k in ("summary", "overall_score", "rubric", "strengths", "improvements",
                                                     "next_steps", "delivery")} | {"items": items}}


def cmd_transcript(store: Store, a) -> dict[str, Any]:
    s = store.session(a.id)
    if not s:
        raise CliError(f"No session {a.id}.")
    turns = []
    for t in store.turns(a.id):
        if not (t.get("text") or "").strip() and t["kind"] not in ("hint", "skip"):
            continue
        row = {"turn": t["idx"], "speaker": t["speaker"], "text": t["text"],
               "at": transcripts.offset(s["started_at"], t["created_at"])}
        if t["speaker"] == "you":
            row |= {"kind": t["kind"], "spoken": bool(t["spoken"]), "words": transcripts.words(t["text"]),
                    "seconds_to_start": round(t["lead_ms"] / 1000, 1) if t.get("lead_ms") is not None else None}
        turns.append(row)
    return {"id": s["id"], "title": s["title"], "space": s["space_name"], "mode": s["mode"], "status": s["status"],
            "started_at": s["started_at"], "context": s["setup"].get("context", ""), "turns": turns}


def cmd_search(store: Store, a) -> dict[str, Any]:
    sid = find_space(store, a.space)["id"] if a.space else None
    keep = ("id", "space_name", "title", "mode", "started_at", "score", "matches", "match_count")
    return {"results": [{k: r.get(k) for k in keep} for r in transcripts.search(store, " ".join(a.words), sid)]}


def cmd_progress(store: Store, a) -> dict[str, Any]:
    space = find_space(store, a.space) if a.space else None
    return {"space": space["name"] if space else None, **progress.progress(store, space["id"] if space else None)}


def covr_link(store: Store) -> covr.Covr:
    return covr.Covr(lambda: covr.folder(store.settings().get("covr_dir") or ""))


def cmd_covr_applications(store: Store, _a) -> dict[str, Any]:
    try:
        return {"applications": covr_link(store).applications()}
    except covr.CovrError as e:
        raise CliError(str(e)) from e


def informant_link(store: Store) -> informant.Informant:
    return informant.Informant(lambda: informant.folder(store.settings().get("informant_dir") or ""))


def _company_row(c: dict[str, Any]) -> dict[str, Any]:
    wiki = c.get("wikipedia") if isinstance(c.get("wikipedia"), dict) else {}
    return {"company_number": c.get("company_number"), "name": c.get("name"), "known_as": wiki.get("title"),
            "status": c.get("status"), "website": c.get("website"), "researched": str(c.get("generated_at") or "")[:10]}


def cmd_companies(store: Store, _a) -> dict[str, Any]:
    try:
        rows = informant_link(store).saved()["companies"]
    except informant.InformantError as e:
        raise CliError(str(e)) from e
    return {"companies": [_company_row(c) for c in rows if isinstance(c, dict) and c.get("company_number")]}


def find_company(link: informant.Informant, wanted: str) -> str:
    """A saved company's number from its number or (part of) its name."""
    rows = [c for c in link.saved()["companies"] if isinstance(c, dict) and c.get("company_number")]
    w = wanted.strip().lower()
    for c in rows:
        if str(c["company_number"]).lower() == w:
            return str(c["company_number"])
    hits = [c for c in rows if w and any(w in str(x or "").lower() for x in (c.get("name"), _company_row(c)["known_as"]))]
    if len(hits) == 1:
        return str(hits[0]["company_number"])
    if not hits:
        raise CliError(f"The Informant has no saved profile matching {wanted!r}. See `questioner companies`; "
                       "new research is started from the app's setup screen (it takes a few minutes).")
    raise CliError(f"{wanted!r} matches several companies: " + ", ".join(f"{c['name']} ({c['company_number']})" for c in hits))


def cmd_interviews(store: Store, _a) -> dict[str, Any]:
    """Interview prep: every company and role, with how far the prep has got."""
    out = []
    for c in store.companies():
        for r in c["roles"]:
            out.append({"role_id": r["id"], "company": c["name"], "role": r["title"], "details": r["details"],
                        "questions": r["questions"], "answered": r["answered"], "practice_sessions": r["sessions"],
                        "last_practised": (r["last_session"] or "")[:10] or None})
    return {"interviews": out}


def cmd_prep(store: Store, a) -> dict[str, Any]:
    """One role's likely questions and the user's bullet-point answers."""
    role = store.role(a.id)
    if not role:
        raise CliError(f"No interview {a.id}. See `questioner interviews`.")
    return {"interview": {"role_id": role["id"], "company": role["company"], "role": role["title"],
                          "details": role["details"],
                          "cv": (interviews.role_cv(store, role["id"]) or {}).get("title"),
                          "resources": [r["title"] for r in store.role_resources(role["id"]) if r.get("kind") != "cv"]},
            "questions": [{"category": q["category"], "question": q["question"], "why": q["why"],
                           "answer_bullets": q["bullets"]} for q in store.prep_questions(role["id"])],
            "practice_sessions": [{"id": s["id"], "title": s["title"], "started_at": s["started_at"], "score": s["score"]}
                                  for s in store.role_sessions(role["id"])]}


def find_role(store: Store, employer: str, title: str) -> dict[str, Any] | None:
    c = store.company_named(employer)
    if not c:
        return None
    roles = next((x["roles"] for x in store.companies() if x["id"] == c["id"]), [])
    t = " ".join(title.split()).lower()
    hit = next((r for r in roles if r["title"].lower() == t), None) or \
        (lambda m: m[0] if len(m) == 1 else None)([r for r in roles if t and t in r["title"].lower()])
    return store.role(hit["id"]) if hit else None


def cmd_prepare(store: Store, a) -> dict[str, Any]:
    space = find_space(store, a.space)
    mode = a.mode or space["default_mode"]
    if mode not in MODES:
        raise CliError(f"Unknown mode {mode}. Modes: {', '.join(MODES)}.")
    role = None
    if a.role_id:
        role = store.role(a.role_id)
        if not role:
            raise CliError(f"No interview {a.role_id}. See `questioner interviews`.")
    elif a.employer or a.role:
        if not (a.employer and a.role):
            raise CliError("Give both --employer and --role (or --role-id).")
        role = find_role(store, a.employer, a.role)
        if role is None:
            try:
                role = interviews.create_role(store, a.employer, a.role, (a.context or "").strip())
            except interviews.InterviewError as e:
                raise CliError(str(e)) from e
    elif a.covr_application and space.get("key") == "interview":
        try:
            role = actions.role_from_covr(store, covr_link(store), a.covr_application)
        except (covr.CovrError, actions.ActionError) as e:
            raise CliError(str(e)) from e
    if role and space.get("key") != "interview":
        raise CliError("Companies and roles belong to Interview prep: use --space interview.")
    role_id = role["id"] if role else None
    pool = (lambda: store.role_resources(role_id)) if role_id else (lambda: store.resources(space["id"]))
    resource_ids = [r["id"] for r in pool() if r["use_by_default"]]
    context, covr_app = (a.context or "").strip(), None
    if a.covr_application and not (role and role.get("covr_application_id") == a.covr_application):
        try:
            imp = actions.import_covr_application(store, covr_link(store), space, a.covr_application, role_id)
        except covr.CovrError as e:
            raise CliError(str(e)) from e
        resource_ids += [r["id"] for r in imp["resources"] if r["id"] not in resource_ids]
        context = context or ("" if role else imp["context"])
        covr_app = {"id": imp["application"]["id"], "label": imp["application"]["label"]}
    elif role and role.get("covr_application_id"):
        covr_app = {"id": role["covr_application_id"], "label": role.get("covr_label") or ""}
    company = None
    if a.company:
        link = informant_link(store)
        try:
            profile = link.profile(find_company(link, a.company))
        except informant.InformantError as e:
            raise CliError(str(e)) from e
        if not profile:
            raise CliError("The Informant's saved profile for that company couldn't be read.")
        added = actions.add_company_research(store, space, profile, role_id)
        if added["resource"]["id"] not in resource_ids:
            resource_ids.append(added["resource"]["id"])
        company = added["company"]
    counts = MODES[mode].counts
    length = a.length or (15 if counts == "minutes" else 6)
    setup = {"focus": a.focus or [], "resource_ids": resource_ids, "context": context[:2000], "length": length,
             "difficulty": a.difficulty, "feedback": "as_you_go",
             "covr_application_id": covr_app["id"] if covr_app else None, "covr_label": covr_app["label"] if covr_app else "",
             "role_id": role_id, "use_prep": not a.no_prep}
    try:
        s = actions.create_session(store, space, mode, setup)
    except actions.ActionError as e:
        raise CliError(str(e)) from e
    if not a.no_open:
        store.set_meta("open_session", s["id"])
    used = [r["title"] for r in store.resources_by_ids(s["setup"]["resource_ids"])]
    return {"session": {"id": s["id"], "title": s["title"], "space": space["name"], "mode": mode,
                        "context": s["setup"].get("context", ""), "focus": s["setup"]["focus"], "length": length,
                        "counts": counts, "difficulty": a.difficulty, "resources": used, "covr_application": covr_app,
                        "company": company,
                        "interview": {"role_id": role["id"], "company": role["company"], "role": role["title"],
                                      "prepared_questions": len(s["setup"].get("prep") or [])} if role else None},
            "opens_in_app": not a.no_open,
            "view": f"session:{s['id']}"}


def skill_text() -> str:
    root = settings.REPO_ROOT.as_posix()
    cmd = f"uv run -q --project {root} questioner"
    tpl = (Path(__file__).parent / "skill.md").read_text(encoding="utf-8")
    return tpl.replace("{{CMD}}", cmd).replace("{{ROOT}}", root)


def install_skill(a) -> dict[str, Any]:
    text = skill_text()
    if a.print:
        return {"skill": text}
    dest = Path(a.dest) if a.dest else Path.home() / ".claude" / "skills" / "questioner"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "SKILL.md").write_text(text, encoding="utf-8")
    return {"installed": str(dest / "SKILL.md"),
            "message": "Claude Code can now set up practice sessions: try \"practise an interview for the Monzo job\"."}


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    ap = argparse.ArgumentParser(prog="questioner", description="Questioner's command line (JSON output).")
    ap.add_argument("--json", action="store_true", help="JSON output (always on; accepted for consistency)")
    ap.add_argument("--db", type=Path, help="SQLite file (default: QUESTIONER_DATA_DIR/questioner.sqlite3)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("spaces", parents=[common])
    p = sub.add_parser("sessions", parents=[common])
    p.add_argument("--space")
    p.add_argument("--limit", type=int, default=10)
    p = sub.add_parser("report", parents=[common])
    p.add_argument("id", type=int)
    p = sub.add_parser("transcript", parents=[common])
    p.add_argument("id", type=int)
    p = sub.add_parser("search", parents=[common])
    p.add_argument("words", nargs="+")
    p.add_argument("--space")
    p = sub.add_parser("progress", parents=[common])
    p.add_argument("--space")
    sub.add_parser("covr-applications", parents=[common])
    sub.add_parser("companies", parents=[common])
    sub.add_parser("interviews", parents=[common])
    p = sub.add_parser("prep", parents=[common])
    p.add_argument("id", type=int)
    p = sub.add_parser("prepare", parents=[common])
    p.add_argument("--space", required=True)
    p.add_argument("--mode", choices=list(MODES))
    p.add_argument("--context", default="")
    p.add_argument("--focus", action="append")
    p.add_argument("--covr-application", type=int)
    p.add_argument("--company", help="a company The Informant has researched: number or name")
    p.add_argument("--role-id", type=int, help="a saved interview (questioner interviews)")
    p.add_argument("--employer", help="the company the interview is with (found or created)")
    p.add_argument("--role", help="the job title (found or created at --employer)")
    p.add_argument("--no-prep", action="store_true", help="don't bring the role's prepared questions")
    p.add_argument("--length", type=int, choices=range(1, 61), metavar="N")
    p.add_argument("--difficulty", choices=["gentle", "realistic", "tough"], default="realistic")
    p.add_argument("--no-open", action="store_true", help="don't ask the app to open it")
    p = sub.add_parser("install-skill", parents=[common])
    p.add_argument("--print", action="store_true")
    p.add_argument("--dest")
    return ap


COMMANDS = {"spaces": cmd_spaces, "sessions": cmd_sessions, "report": cmd_report, "progress": cmd_progress,
            "transcript": cmd_transcript, "search": cmd_search,
            "covr-applications": cmd_covr_applications, "companies": cmd_companies, "interviews": cmd_interviews, "prep": cmd_prep, "prepare": cmd_prepare}


def run(argv: list[str], db: Path | None = None) -> dict[str, Any]:
    a = build_parser().parse_args(argv)
    if a.cmd == "install-skill":
        return install_skill(a)
    store = Store(a.db or db or settings.default_db_path())
    try:
        return COMMANDS[a.cmd](store, a)
    finally:
        store.close()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    try:
        out, code = {"ok": True, **run(sys.argv[1:])}, 0
    except CliError as e:
        out, code = {"ok": False, "error": {"message": str(e)}}, 1
    except SystemExit as e:  # argparse usage errors (its message went to stderr)
        if e.code in (0, None):
            raise
        out, code = {"ok": False, "error": {"message": "Usage error: see `questioner --help`."}}, 2
    print(json.dumps(out, ensure_ascii=False, indent=None))
    sys.exit(code)


if __name__ == "__main__":
    main()

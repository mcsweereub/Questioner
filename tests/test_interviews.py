"""Interview prep by company and role: resources per role, the library, likely questions, Notes, practice."""

from __future__ import annotations

import json

import pytest

from questioner import interviews

from .conftest import space_id


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    box = tmp_path / "inbox"
    monkeypatch.setenv("HUB_NOTES_INBOX", str(box))
    return box


def sent(box) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(box.glob("*.json"), key=lambda p: p.stat().st_mtime_ns)]


def new_role(client, company="Monzo", title="Backend Engineer", **kw) -> dict:
    r = client.post("/api/roles", json={"company": company, "title": title, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_roles_group_under_one_company(client, store):
    a = new_role(client, details="First round with the hiring manager.")
    b = new_role(client, company="  monzo ", title="Data Engineer")
    new_role(client, company="InfoTrack", title=".NET Developer")
    assert a["role"]["company_id"] == b["role"]["company_id"]  # names match ignoring case and spaces
    comps = client.get("/api/interviews").json()["companies"]
    monzo = next(c for c in comps if c["name"] == "Monzo")
    assert [r["title"] for r in monzo["roles"]] == ["Backend Engineer", "Data Engineer"]
    assert client.post("/api/roles", json={"company": "Monzo", "title": " "}).status_code == 422
    # The same role again is the same interview (filling in what was missing), not a duplicate tab.
    again = new_role(client, company="MONZO", title="data  engineer", details="Second round.")["role"]
    assert again["id"] == b["role"]["id"] and again["details"] == "Second round."
    assert new_role(client, company="Monzo", title="Backend Engineer", details="Other.")["role"]["details"] == "First round with the hiring manager."
    # Renaming can't merge two companies by accident.
    info = next(c for c in comps if c["name"] == "InfoTrack")
    assert client.put(f"/api/companies/{info['id']}", json={"name": "MONZO"}).status_code == 409
    assert client.put(f"/api/companies/{info['id']}", json={"name": "InfoTrack UK"}).json()["company"]["name"] == "InfoTrack UK"


def test_resources_belong_to_a_role_and_the_library_finds_them(client, store):
    iv = space_id(client)
    cv = store.add_resource(iv, "CV 2026", "Alex. C# developer.", general=True)
    a = new_role(client, copy_ids=[cv["id"]])["role"]
    assert [r["title"] for r in client.get(f"/api/roles/{a['id']}").json()["resources"]] == ["CV 2026"]
    advert = client.post(f"/api/roles/{a['id']}/resources", json={"title": "Monzo advert", "text": "Go and Python."}).json()["resource"]
    assert advert["role_id"] == a["id"]
    # Role resources aren't the space's own.
    assert all(r["role_id"] is None for r in client.get(f"/api/spaces/{iv}").json()["resources"])
    b = new_role(client, company="InfoTrack", title=".NET Developer")["role"]
    lib = client.get(f"/api/library?role_id={b['id']}").json()["resources"]
    assert lib[0]["title"] == "CV 2026" and lib[0]["general"]  # generally useful first
    found = client.get(f"/api/library?q=monzo&role_id={b['id']}").json()["resources"]
    assert {r["title"] for r in found} == {"CV 2026", "Monzo advert"}  # by company, role or text
    assert found[0]["company"] in (None, "Monzo")
    copy = client.post(f"/api/roles/{b['id']}/resources/copy", json={"resource_id": advert["id"]}).json()["resource"]
    assert copy["id"] != advert["id"] and copy["role_id"] == b["id"]
    # Copies are listed once (the CV is in role a and the library), and not at all for a role that has them.
    titles = [r["title"] for r in client.get(f"/api/library?role_id={b['id']}").json()["resources"]]
    assert titles == ["CV 2026"]
    assert [r["title"] for r in client.get("/api/library").json()["resources"]].count("CV 2026") == 1
    # Marking one generally useful, renaming it.
    r = client.put(f"/api/resources/{copy['id']}", json={"general": True, "title": "Fintech advert"}).json()["resource"]
    assert r["general"] and r["title"] == "Fintech advert"


def test_likely_questions_then_your_bullets(client, fake_claude):
    role = new_role(client, details="First round.")["role"]
    client.post(f"/api/roles/{role['id']}/resources", json={"title": "Advert", "text": "Monzo wants Go."})
    job = client.post(f"/api/roles/{role['id']}/questions/generate").json()["job"]
    assert job["state"] == "done" and job["result"]["added"] == 2  # the repeat is dropped
    call = fake_claude.calls[-1]
    assert call["feature"] == "prep-questions" and "Backend Engineer at Monzo" in call["user"]
    assert "Monzo wants Go." in call["user"] and "List the 15 most likely" in call["user"]
    mine = client.post(f"/api/roles/{role['id']}/questions", json={"question": "What's your notice period?"}).json()["question"]
    assert mine["mine"]
    client.post(f"/api/roles/{role['id']}/questions/generate")
    assert "List the 8 most likely" in fake_claude.calls[-1]["user"]
    assert "What's your notice period?" in fake_claude.calls[-1]["user"]  # not asked again
    qs = client.get(f"/api/roles/{role['id']}").json()["questions"]
    assert len(qs) == 3 and qs[0]["category"] == "Motivation"
    q = client.put(f"/api/prep/{qs[0]['id']}", json={"bullets": "* use it daily\n2) mission"}).json()["question"]
    assert q["bullets"].startswith("* use it daily")
    assert client.delete(f"/api/prep/{mine['id']}").json() == {"ok": True}


def test_answers_go_to_notes_once_and_again_when_changed(client, inbox):
    role = new_role(client)["role"]
    client.post(f"/api/roles/{role['id']}/questions/generate")
    q = client.get(f"/api/roles/{role['id']}").json()["questions"][0]
    client.put(f"/api/prep/{q['id']}", json={"bullets": "• I use Monzo every day\n• mission: money that works"})
    assert client.get(f"/api/roles/{role['id']}").json()["notes"]["pending"] == 1
    r = client.post(f"/api/roles/{role['id']}/notes").json()
    assert r == {"available": True, "sent": 1, "topic": "Interview prep: Backend Engineer at Monzo", "reason": ""}
    req = sent(inbox)[0]
    assert req["action"] == "append" and req["folder"] == "Interviews" and req["title"] == q["question"]
    assert req["markdown"].startswith("- I use Monzo every day\n- mission: money that works")
    assert client.post(f"/api/roles/{role['id']}/notes").json()["sent"] == 0  # nothing new
    client.put(f"/api/prep/{q['id']}", json={"bullets": "- I use Monzo every day\n- mission: money that works"})
    assert client.post(f"/api/roles/{role['id']}/notes").json()["sent"] == 0  # same bullets, tidied
    client.put(f"/api/prep/{q['id']}", json={"bullets": "- I use Monzo every day\n- I like the engineering blog"})
    assert client.post(f"/api/roles/{role['id']}/notes").json()["sent"] == 1
    assert sent(inbox)[-1]["title"] == q["question"] + " (updated)"


def test_notes_unavailable_standalone(client, monkeypatch):
    monkeypatch.delenv("HUB_NOTES_INBOX", raising=False)
    role = new_role(client)["role"]
    r = client.post(f"/api/roles/{role['id']}/notes").json()
    assert r["available"] is False and "inside Orpheus" in r["reason"]


def test_practising_a_role_brings_its_material_and_prep(client, store, fake_claude, inbox):
    iv = space_id(client)
    role = new_role(client, details="First round, 45 minutes.")["role"]
    res = client.post(f"/api/roles/{role['id']}/resources", json={"title": "Advert", "text": "Monzo wants Go."}).json()["resource"]
    client.post(f"/api/roles/{role['id']}/questions/generate")
    q = client.get(f"/api/roles/{role['id']}").json()["questions"][0]
    client.put(f"/api/prep/{q['id']}", json={"bullets": "- I use it daily"})
    out = client.post("/api/sessions", json={"space_id": iv, "mode": "interview", "role_id": role["id"],
                                             "resource_ids": [res["id"]]}).json()
    s = out["session"]
    assert out["notes"]["sent"] == 1  # prepared answers saved to Notes as you start
    assert s["role_id"] == role["id"] and s["title"] == "Monzo · Backend Engineer"
    assert s["setup"]["context"] == "Backend Engineer at Monzo. First round, 45 minutes."
    assert "Why do you want to work at Monzo?" in s["system"] and "<prepared_questions>" in s["system"]
    assert "I use it daily" not in s["system"]  # the interviewer doesn't see your bullets
    assert "Monzo wants Go." in s["system"]
    assert store.role(role["id"])["setup"]["mode"] == "interview"  # remembered for next time
    client.post(f"/api/sessions/{s['id']}/turn", json={"kind": "start"})
    client.post(f"/api/sessions/{s['id']}/turn", json={"text": "I use Monzo every day."})
    client.post(f"/api/sessions/{s['id']}/end", json={"report": True})
    report_call = next(c for c in reversed(fake_claude.calls) if c["feature"] == "report")
    assert "<prepared_answers>" in report_call["user"] and "I use it daily" in report_call["user"]
    detail = client.get(f"/api/roles/{role['id']}").json()
    assert [x["id"] for x in detail["sessions"]] == [s["id"]]
    # Without prep: no prepared questions.
    s2 = client.post("/api/sessions", json={"space_id": iv, "mode": "interview", "role_id": role["id"],
                                            "use_prep": False}).json()["session"]
    assert "<prepared_questions>" not in s2["system"]
    assert client.post("/api/sessions", json={"space_id": iv, "mode": "interview", "role_id": 999}).status_code == 404


def test_deleting_a_role_keeps_its_sessions_and_filing_them(client, store):
    iv = space_id(client)
    role = new_role(client)["role"]
    s = client.post("/api/sessions", json={"space_id": iv, "mode": "interview", "role_id": role["id"]}).json()["session"]
    old = client.post("/api/sessions", json={"space_id": iv, "mode": "interview"}).json()["session"]
    assert [x["id"] for x in client.get("/api/interviews").json()["unfiled"]] == [old["id"]]
    client.post(f"/api/sessions/{old['id']}/file", json={"role_id": role["id"]})
    assert client.get("/api/interviews").json()["unfiled"] == []
    client.delete(f"/api/roles/{role['id']}")
    assert store.session(s["id"]) is not None and store.session(s["id"])["role_id"] is None
    assert client.get("/api/interviews").json()["companies"] == []  # its company had no other roles


def test_bullets_markdown():
    assert interviews.bullets_markdown("* one\n\n  - sub\n2) two\n•three") == "- one\n  - sub\n- two\n- three"


def test_note_tags_fold_accents():
    from questioner import notes
    assert notes.tag("Kōwhai Labs") == "kowhai-labs"
    assert notes.tag("Café & Co.") == "cafe-co"


def test_each_interview_has_a_cv_and_new_ones_start_with_the_latest(client, store, fake_claude):
    a = new_role(client)["role"]
    d = client.get(f"/api/roles/{a['id']}").json()
    assert d["cv"] is None and d["latest_cv"] is None
    client.post(f"/api/roles/{a['id']}/resources", json={"title": "CV 2025", "text": "Alex. Fintech since 2019.", "kind": "cv"})
    cv = client.post(f"/api/roles/{a['id']}/resources", json={"title": "CV 2026", "text": "Alex. Fintech since 2019. Go.", "kind": "cv"}).json()["resource"]
    d = client.get(f"/api/roles/{a['id']}").json()
    assert d["cv"]["id"] == cv["id"] and [r["title"] for r in d["resources"]] == ["CV 2026"]  # replaced, not added
    # A new interview starts with your latest CV; one created without it is offered it.
    b = new_role(client, company="InfoTrack", title=".NET Developer")["role"]
    b_cv = client.get(f"/api/roles/{b['id']}").json()["cv"]
    assert b_cv["title"] == "CV 2026" and b_cv["id"] != cv["id"]
    c = new_role(client, company="Sinara", title="Engineer", with_cv=False)["role"]
    d = client.get(f"/api/roles/{c['id']}").json()
    assert d["cv"] is None and d["latest_cv"]["title"] == "CV 2026"
    client.post(f"/api/roles/{c['id']}/resources/copy", json={"resource_id": d["latest_cv"]["id"]})
    assert client.get(f"/api/roles/{c['id']}").json()["cv"]["title"] == "CV 2026"
    # Marking a resource you already added as the CV.
    note = client.post(f"/api/roles/{c['id']}/resources", json={"title": "My resume", "text": "Alex, newer."}).json()["resource"]
    client.put(f"/api/resources/{note['id']}", json={"kind": "cv"})
    d = client.get(f"/api/roles/{c['id']}").json()
    assert d["cv"]["id"] == note["id"] and len(d["resources"]) == 1
    # The questions are made knowing the CV.
    client.post(f"/api/roles/{c['id']}/questions/generate")
    assert "<cv>\nAlex, newer.\n</cv>" in fake_claude.calls[-1]["user"]


def test_questions_without_a_cv_dont_assume_a_background(client, fake_claude):
    role = new_role(client, with_cv=False)["role"]
    client.post(f"/api/roles/{role['id']}/questions/generate")
    assert "You don't have their CV" in fake_claude.calls[-1]["user"]


def test_cv_titles_are_recognised():
    from questioner.store import looks_like_cv
    assert looks_like_cv("Reuben_McSweeney_CV_v2") and looks_like_cv("Résumé 2026") and looks_like_cv("x", "my-cv.pdf")
    assert not looks_like_cv("CVS pharmacy advert") and not looks_like_cv("Job advert")


def test_other_interviews_only_gauge_how_you_answer(client, store, fake_claude):
    iv = space_id(client)
    old = new_role(client, company="InfoTrack", title=".NET Developer")["role"]
    s = client.post("/api/sessions", json={"space_id": iv, "mode": "interview", "role_id": old["id"]}).json()["session"]
    store.update_session(s["id"], {"status": "reported", "report": {
        "improvements": ["Lead with the headline: the recruiter warned microservices would come up."]}})
    new = new_role(client, company="Sinara", title="Engineer")["role"]
    client.post(f"/api/roles/{new['id']}/questions/generate")
    user = fake_claude.calls[-1]["user"]
    assert "<earlier_practice>" in user and "the recruiter warned microservices" in user
    assert "Never take a topic" in user and "gauge of how they answer" in user


def test_regenerating_replaces_unanswered_questions(client, store, fake_claude, inbox):
    role = new_role(client)["role"]
    rid = role["id"]
    client.post(f"/api/roles/{rid}/questions/generate")
    qs = client.get(f"/api/roles/{rid}").json()["questions"]
    why, disagree = qs
    client.put(f"/api/prep/{why['id']}", json={"bullets": "- I use it daily"})
    mine = client.post(f"/api/roles/{rid}/questions", json={"question": "What's your notice period?"}).json()["question"]
    # Changing the details or resources makes the questions out of date.
    assert client.get(f"/api/roles/{rid}").json()["stale"] is False
    client.put(f"/api/roles/{rid}", json={"details": "Second round, system design."})
    assert client.get(f"/api/roles/{rid}").json()["stale"] is True
    # Keep: the answered one and your own stay, the unanswered suggestion is replaced.
    job = client.post(f"/api/roles/{rid}/questions/generate", json={"replace": True, "answered": "keep"}).json()["job"]
    assert job["result"]["removed"] == 1 and "List the 13 most likely" in fake_claude.calls[-1]["user"]
    d = client.get(f"/api/roles/{rid}").json()
    ids = {q["id"] for q in d["questions"]}
    assert why["id"] in ids and mine["id"] in ids and disagree["id"] not in ids and len(ids) == 3
    assert d["stale"] is False
    # Save and remove: the answer goes to Notes first, then the question goes.
    client.post(f"/api/roles/{rid}/questions/generate", json={"replace": True, "answered": "save"})
    assert sent(inbox)[-1]["title"] == why["question"]
    left = [q["question"] for q in client.get(f"/api/roles/{rid}").json()["questions"]]
    assert "What's your notice period?" in left and left.count("Why do you want to work at Monzo?") == 1
    assert why["id"] not in {q["id"] for q in client.get(f"/api/roles/{rid}").json()["questions"]}


def test_save_and_remove_needs_notes(client, monkeypatch):
    monkeypatch.delenv("HUB_NOTES_INBOX", raising=False)
    role = new_role(client)["role"]
    client.post(f"/api/roles/{role['id']}/questions/generate")
    q = client.get(f"/api/roles/{role['id']}").json()["questions"][0]
    client.put(f"/api/prep/{q['id']}", json={"bullets": "- an answer"})
    r = client.post(f"/api/roles/{role['id']}/questions/generate", json={"replace": True, "answered": "save"})
    assert r.status_code == 409
    assert q["id"] in {x["id"] for x in client.get(f"/api/roles/{role['id']}").json()["questions"]}


def test_a_new_interview_can_take_an_unfiled_session(client):
    iv = space_id(client)
    s = client.post("/api/sessions", json={"space_id": iv, "mode": "interview"}).json()["session"]
    assert [x["id"] for x in client.get("/api/interviews").json()["unfiled"]] == [s["id"]]
    role = new_role(client, company="InfoTrack", title=".NET Developer", file_session_id=s["id"])["role"]
    d = client.get(f"/api/roles/{role['id']}").json()
    assert [x["id"] for x in d["sessions"]] == [s["id"]] and client.get("/api/interviews").json()["unfiled"] == []


def test_practice_for_a_role_keeps_other_companies_out(client, store):
    iv = space_id(client)
    store.update_space(iv, {"memory": "InfoTrack's recruiter said microservices would come up."})
    role = new_role(client, company="Sinara", title="Engineer")["role"]
    s = client.post("/api/sessions", json={"space_id": iv, "mode": "interview", "role_id": role["id"]}).json()["session"]
    assert "practice for other companies and roles" in s["system"]
    plain = client.post("/api/sessions", json={"space_id": iv, "mode": "interview"}).json()["session"]
    assert "practice for other companies and roles" not in plain["system"]

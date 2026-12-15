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

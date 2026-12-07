"""The Covr link: start from a Covr application, review answers, send them to Covr's memory (via its CLI)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from questioner import covr
from questioner.api.app import create_app
from questioner.jobs import Jobs

from .conftest import AUTH, TOKEN, FakeConversation, space_id

APP = {"id": 3, "company": "Monzo", "role": "Backend Engineer", "location": "London", "jd": "Monzo wants Go and Python.",
       "company_brief": "Monzo is a UK digital bank.", "recipient": "", "notes": "", "company_website": "",
       "status": "analysed", "updated_at": "2026-12-07T10:00:00+00:00"}


class FakeCovrCli:
    """Plays Covr's CLI: records each command (and stdin), answers like the real one."""

    def __init__(self):
        self.calls: list[tuple[list[str], dict]] = []
        self.facts: list[dict] = []
        self.fail: str | None = None

    def __call__(self, cmd, *, input, capture_output, timeout, cwd, env, creationflags):
        args = cmd[cmd.index("covr") + 1:]
        assert args[-1] == "--json" and "HUB_TOKEN" not in env
        payload = json.loads(input.decode("utf-8")) if input else None
        self.calls.append((args[:-1], payload))
        if self.fail:
            out = {"ok": False, "error": {"message": self.fail}}
        elif args[0] == "applications":
            out = {"ok": True, "applications": [{k: APP[k] for k in ("id", "company", "role", "location", "status", "updated_at")}]}
        elif args[0] == "application":
            out = ({"ok": True, "application": APP, "cv": {"title": "My CV", "text": "Alex. Python developer."}}
                   if args[1] == "3" else {"ok": False, "error": {"message": f"No application {args[1]} in Covr."}})
        elif args[:2] == ["facts", "add"]:
            assert payload["source"] == "practice"
            added = []
            for f in payload["facts"]:
                self.facts.append(f)
                added.append({"id": len(self.facts), "question": f["question"], "scope": f["scope"],
                              "application_id": f.get("application_id")})
            out = {"ok": True, "facts": added}
        else:
            raise AssertionError(args)
        return SimpleNamespace(stdout=("some uv noise\n" + json.dumps(out)).encode(), stderr=b"", returncode=0 if out["ok"] else 1)


@pytest.fixture
def cli():
    return FakeCovrCli()


@pytest.fixture
def covr_dir(tmp_path):
    d = tmp_path / "Covr"
    (d / "src" / "covr").mkdir(parents=True)
    (d / "pyproject.toml").write_text("[project]\nname='covr'\n")
    (d / "src" / "covr" / "cli.py").write_text("")
    return d


@pytest.fixture
def client(store, fake_claude, live, cli, covr_dir):
    link = covr.Covr(lambda: covr.folder(store.settings().get("covr_dir") or str(covr_dir)), run=cli)
    app = create_app(store, token=TOKEN, complete=fake_claude, jobs=Jobs(synchronous=True), live=live, covr_app=link)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        yield c


def test_status_and_missing_folder(client, covr_dir, tmp_path):
    assert client.get("/api/covr").json() == {"available": True, "reason": "", "dir": str(covr_dir)}
    client.put("/api/settings", json={"covr_dir": str(tmp_path / "nowhere")})
    st = client.get("/api/covr").json()
    assert not st["available"] and "wasn't found" in st["reason"]
    r = client.get("/api/covr/applications")
    assert r.status_code == 502 and "wasn't found" in r.json()["detail"]


def test_start_from_a_covr_application(client, cli, store):
    assert client.get("/api/covr/applications").json()["applications"][0]["company"] == "Monzo"
    sp = space_id(client)
    r = client.post("/api/covr/import", json={"space_id": sp, "application_id": 3}).json()
    assert r["context"] == "Backend Engineer at Monzo, London"
    assert [x["title"] for x in r["resources"]] == ["Job advert: Backend Engineer at Monzo", "Company research: Monzo",
                                                    "CV: My CV"]
    # Importing again updates in place instead of duplicating.
    APP["jd"] = "Monzo wants Go."
    try:
        again = client.post("/api/covr/import", json={"space_id": sp, "application_id": 3}).json()
    finally:
        APP["jd"] = "Monzo wants Go and Python."
    assert [x["id"] for x in again["resources"]] == [x["id"] for x in r["resources"]]
    assert store.resource(r["resources"][0]["id"])["text"] == "Monzo wants Go."
    assert len(store.resources(sp)) == 3

    ids = [x["id"] for x in r["resources"]]
    s = client.post("/api/sessions", json={"space_id": sp, "mode": "interview", "context": r["context"], "resource_ids": ids,
                                           "covr_application_id": 3, "covr_label": "Backend Engineer at Monzo"}).json()
    assert s["session"]["setup"]["covr_application_id"] == 3
    conv = FakeConversation.instances[-1]
    assert "Monzo wants Go." in conv.system and "Python developer." in conv.system

    bad = client.post("/api/covr/import", json={"space_id": sp, "application_id": 99})
    assert bad.status_code == 502 and bad.json()["detail"] == "No application 99 in Covr."


def reported_session(client) -> int:
    sid = client.post("/api/sessions", json={"space_id": space_id(client), "mode": "interview"}).json()["session"]["id"]
    FakeConversation.script = ["Tell me about a project."]
    client.post(f"/api/sessions/{sid}/turn", json={"kind": "start"})
    FakeConversation.script = ["Thanks."]
    client.post(f"/api/sessions/{sid}/turn", json={"text": "I built a habit tracker, um, with FastAPI and React."})
    assert client.post(f"/api/sessions/{sid}/end", json={"report": True}).json()["job"]["state"] == "done"
    return sid


def test_draft_review_and_send(client, cli, fake_claude):
    sid = reported_session(client)
    job = client.post(f"/api/sessions/{sid}/covr/draft").json()["job"]
    assert job["state"] == "done", job
    call = fake_claude.calls[-1]
    assert call["feature"] == "covr-draft" and call["model"] == "claude-opus-5-5"
    assert '<answer item="1">' in call["user"] and "I built a habit tracker, um, with FastAPI" in call["user"]
    assert "placeholders" in call["system"]
    draft = client.get(f"/api/sessions/{sid}").json()["session"]["covr_draft"]
    assert [a["item"] for a in draft["answers"]] == [1]  # the made-up item 9 is dropped

    r = client.post(f"/api/sessions/{sid}/covr/send", json={"scope": "application", "items": [
        {"item": 1, "question": "Tell me about a project", "answer": "I built a habit tracker with FastAPI and React."}]})
    assert r.status_code == 422  # application scope needs the application
    r = client.post(f"/api/sessions/{sid}/covr/send", json={"scope": "application", "application_id": 3, "items": [
        {"item": 1, "question": "Tell me about a project", "answer": "My edited answer."}]})
    assert r.status_code == 200, r.text
    assert cli.facts == [{"question": "Tell me about a project", "answer": "My edited answer.", "scope": "application",
                          "application_id": 3}]
    exp = client.get(f"/api/sessions/{sid}").json()["covr_exports"]
    assert [(e["item"], e["fact_id"], e["application_id"]) for e in exp] == [(1, 1, 3)]

    again = client.post(f"/api/sessions/{sid}/covr/send", json={"items": [{"item": 1, "question": "Q", "answer": "A"}]})
    assert again.status_code == 409 and len(cli.facts) == 1  # nothing is sent twice


def test_draft_needs_a_report_and_send_reports_covr_errors(client, cli):
    sid = client.post("/api/sessions", json={"space_id": space_id(client), "mode": "interview"}).json()["session"]["id"]
    assert client.post(f"/api/sessions/{sid}/covr/draft").status_code == 409
    sid = reported_session(client)
    cli.fail = "database is locked"
    r = client.post(f"/api/sessions/{sid}/covr/send", json={"items": [{"item": 1, "question": "Q", "answer": "A"}]})
    assert r.status_code == 502 and r.json()["detail"] == "database is locked"
    assert client.get(f"/api/sessions/{sid}").json()["covr_exports"] == []  # failed: can be sent again


def test_discussion_sessions_dont_go_to_covr(client):
    sp = space_id(client, "hydroponics")
    sid = client.post("/api/sessions", json={"space_id": sp, "mode": "teach"}).json()["session"]["id"]
    FakeConversation.script = ["Hello."]
    client.post(f"/api/sessions/{sid}/turn", json={"kind": "start"})
    client.post(f"/api/sessions/{sid}/turn", json={"text": "What pH for lettuce?"})
    client.post(f"/api/sessions/{sid}/end", json={"report": True})
    assert client.post(f"/api/sessions/{sid}/covr/draft").status_code == 422


def test_copy_a_space(client, store):
    sp = space_id(client)
    client.post(f"/api/spaces/{sp}/resources", json={"title": "Advert", "text": "Monzo wants Go."})
    store.update_space(sp, {"memory": "Practised twice."})
    c = client.post(f"/api/spaces/{sp}/copy").json()["space"]
    assert c["name"] == "Interview prep (copy)" and not c["builtin"] and c["memory"] == ""
    assert c["persona"] == store.space(sp)["persona"]
    assert [r["title"] for r in store.resources(c["id"])] == ["Advert"]
    assert client.delete(f"/api/spaces/{c['id']}").status_code == 200  # your own copy can be deleted

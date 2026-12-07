from __future__ import annotations

from fastapi.testclient import TestClient

from questioner.api.app import create_app
from questioner.jobs import Jobs
from questioner.spaces import BUILTIN

from .conftest import TOKEN, FakeConversation, events, space_id


def start(client, **extra) -> int:
    body = {"space_id": space_id(client), "mode": "interview", "context": "Junior Python developer at Monzo", **extra}
    r = client.post("/api/sessions", json=body)
    assert r.status_code == 200, r.text
    return r.json()["session"]["id"]


def say(client, sid: int, text: str, **extra) -> list[dict]:
    return events(client.post(f"/api/sessions/{sid}/turn", json={"text": text, **extra}))


# -- contract & security -----------------------------------------------------------------------
def test_health_is_open_and_api_needs_the_token(store):
    app = create_app(store, token=TOKEN, jobs=Jobs(synchronous=True))
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get("/health").json()["app"] == "questioner"
        assert c.get("/api/status").status_code == 401
        assert c.get("/api/status", headers={"X-Hub-Token": "wrong-token-0123456789"}).status_code == 401
        assert c.get("/api/status", headers={"X-Hub-Token": TOKEN}).status_code == 200


def test_non_loopback_host_is_refused(store):
    app = create_app(store, token=TOKEN, jobs=Jobs(synchronous=True))
    with TestClient(app, base_url="http://evil.example") as c:
        assert c.get("/health").status_code == 421


def test_request_bodies_are_strict(client):
    assert client.put("/api/settings", json={"surprise": 1}).status_code == 422
    assert client.put("/api/settings", json={"turn_model": "bad model; rm"}).status_code == 422


# -- spaces & resources ------------------------------------------------------------------------
def test_builtin_spaces_are_seeded_once(client, store):
    keys = [s["key"] for s in client.get("/api/spaces").json()["spaces"]]
    assert keys == [b.key for b in BUILTIN]
    store.seed_builtins()
    assert len(client.get("/api/spaces").json()["spaces"]) == len(BUILTIN)


def test_builtin_space_edit_reset_hide_but_not_delete(client):
    sid = space_id(client, "hydroponics")
    r = client.put(f"/api/spaces/{sid}", json={"name": "Growing", "modes": ["teach"], "memory": "Knows NFT."})
    assert r.json()["space"]["name"] == "Growing"
    assert r.json()["space"]["default_mode"] == "teach"  # follows the modes offered
    r = client.post(f"/api/spaces/{sid}/reset").json()["space"]
    assert r["name"] == "Hydroponics" and r["memory"] == "Knows NFT."  # memory kept
    assert client.delete(f"/api/spaces/{sid}").status_code == 422
    assert client.put(f"/api/spaces/{sid}", json={"archived": True}).json()["space"]["archived"] is True


def test_own_space_and_draft(client):
    job = client.post("/api/spaces/draft", json={"description": "woodworking and joinery"}).json()["job"]
    draft = job["result"]["draft"]
    assert draft["name"] == "Woodworking"
    r = client.post("/api/spaces", json={**draft, "rubric": draft["rubric"]})
    assert r.status_code == 200, r.text
    sp = r.json()["space"]
    assert sp["builtin"] is False and sp["default_mode"] == "discussion"
    assert client.delete(f"/api/spaces/{sp['id']}").json()["ok"]


def test_resources_paste_and_upload(client):
    sid = space_id(client)
    r = client.post(f"/api/spaces/{sid}/resources", json={"text": "Job advert\nWe want Python."}).json()["resource"]
    assert r["title"] == "Job advert"
    import base64

    up = client.post(f"/api/spaces/{sid}/resources/upload",
                     json={"filename": "cv.txt", "data_base64": base64.b64encode(b"My CV text").decode()})
    assert up.json()["resource"]["title"] == "cv"
    bad = client.post(f"/api/spaces/{sid}/resources/upload", json={"filename": "x.exe", "data_base64": "AAAA"})
    assert bad.status_code == 422
    detail = client.get(f"/api/spaces/{sid}").json()
    assert len(detail["resources"]) == 2


# -- a session from start to report ------------------------------------------------------------
def test_full_session(client, fake_claude, store):
    sid_space = space_id(client)
    res = client.post(f"/api/spaces/{sid_space}/resources", json={"title": "Advert", "text": "Monzo wants Go."}).json()["resource"]
    sid = start(client, resource_ids=[res["id"]], focus=["Technical"])
    conv = FakeConversation.instances[-1]
    assert conv.started  # warmed at setup
    assert '<resource title="Advert">' in conv.system and "Monzo wants Go." in conv.system
    assert "Junior Python developer at Monzo" in conv.system and "Focus areas: Technical." in conv.system
    assert conv.model == "claude-sonnet-5-5"

    FakeConversation.script = ["Hi, thanks for coming in. Tell me about yourself."]
    ev = events(client.post(f"/api/sessions/{sid}/turn", json={"kind": "start"}))
    assert [e["type"] for e in ev if e["type"] != "delta"] == ["done"]
    assert "".join(e["text"] for e in ev if e["type"] == "delta") == "Hi, thanks for coming in. Tell me about yourself."

    ev = say(client, sid, "I built a habit tracker with FastAPI, um, and React.", spoken=True, audio_ms=9000)
    assert ev[0]["type"] == "user" and ev[0]["turn"]["spoken"] == 1
    assert ev[-1]["type"] == "done"
    assert conv.sent[-1] == "I built a habit tracker with FastAPI, um, and React."

    ev = events(client.post(f"/api/sessions/{sid}/turn", json={"kind": "hint"}))
    assert "hint" in conv.sent[-1]

    FakeConversation.script = ["Thanks, that's all from me. [[END]]"]
    ev = say(client, sid, "No questions, thanks.")
    done = ev[-1]
    assert done["ended"] is True and "[[" not in done["turn"]["text"]
    assert "[" not in "".join(e["text"] for e in ev if e["type"] == "delta")

    r = client.post(f"/api/sessions/{sid}/end", json={"report": True}).json()
    assert r["job"]["state"] == "done", r["job"]
    assert conv.closed
    detail = client.get(f"/api/sessions/{sid}").json()
    s = detail["session"]
    assert s["status"] == "reported" and s["title"] == "Monzo backend interview"
    assert s["report"]["delivery"]["answers"] == 2 and s["report"]["delivery"]["fillers"] == 1
    assert detail["segments"][0]["title"] == "Projects"
    assert store.space(sid_space)["memory"].startswith("Practised one interview")
    call = fake_claude.calls[-1]
    assert call["model"] == "claude-opus-5-5"
    assert "[T2] User: I built a habit tracker" in call["user"] and "(asked for a hint)" in call["user"]
    assert "Monzo wants Go." in call["user"]
    # ended sessions take no more turns
    assert client.post(f"/api/sessions/{sid}/turn", json={"text": "hello"}).status_code == 409


def test_report_failure_is_kept_and_retryable(client, fake_claude):
    sid = start(client)
    events(client.post(f"/api/sessions/{sid}/turn", json={"kind": "start"}))
    say(client, sid, "An answer.")
    fake_claude.fail = "Claude Code failed: rate limited"
    r = client.post(f"/api/sessions/{sid}/end", json={}).json()
    assert r["job"]["state"] == "failed"
    s = client.get(f"/api/sessions/{sid}").json()["session"]
    assert s["status"] == "ended" and "rate limited" in s["report_error"]
    fake_claude.fail = None
    assert client.post(f"/api/sessions/{sid}/report").json()["job"]["state"] == "done"


def test_no_report_without_answers(client):
    sid = start(client)
    events(client.post(f"/api/sessions/{sid}/turn", json={"kind": "start"}))
    r = client.post(f"/api/sessions/{sid}/end", json={}).json()
    assert r["job"]["state"] == "failed" and "didn't answer" in r["job"]["error"]


def test_failed_turn_then_resume_with_transcript(client):
    sid = start(client)
    FakeConversation.script = ["First question?"]
    events(client.post(f"/api/sessions/{sid}/turn", json={"kind": "start"}))
    FakeConversation.fail_next = "Claude Code stopped."
    ev = say(client, sid, "My answer.")
    assert ev[-1]["type"] == "error" and "stopped" in ev[-1]["message"]
    assert FakeConversation.instances[-1].closed
    # a retry starts a new conversation that gets the transcript so far, without a new user turn
    events(client.post(f"/api/sessions/{sid}/turn", json={"kind": "retry"}))
    new = FakeConversation.instances[-1]
    assert len(FakeConversation.instances) == 2
    assert "reconnected" in new.sent[0] and "[T1] Claude: First question?" in new.sent[0]
    assert "[T2] User: My answer." in new.sent[0]
    turns = client.get(f"/api/sessions/{sid}").json()["turns"]
    assert [t["speaker"] for t in turns] == ["claude", "you", "claude", "claude"]
    assert turns[2]["error"] and not turns[3]["error"]


def test_reopen_and_correct_transcript(client):
    sid = start(client)
    events(client.post(f"/api/sessions/{sid}/turn", json={"kind": "start"}))
    you = say(client, sid, "I wrote pie thon.")[0]["turn"]
    r = client.put(f"/api/turns/{you['id']}", json={"text": "I wrote Python."}).json()["turn"]
    assert r["edited"] == 1 and r["text"] == "I wrote Python."
    claude_turn = client.get(f"/api/sessions/{sid}").json()["turns"][0]
    assert client.put(f"/api/turns/{claude_turn['id']}", json={"text": "x"}).status_code == 422
    client.post(f"/api/sessions/{sid}/end", json={"report": False})
    assert client.post(f"/api/sessions/{sid}/reopen").json()["session"]["status"] == "live"
    say(client, sid, "Back again.")
    assert "reconnected" in FakeConversation.instances[-1].sent[0]


def test_mode_must_belong_to_space(client):
    r = client.post("/api/sessions", json={"space_id": space_id(client, "hydroponics"), "mode": "interview"})
    assert r.status_code == 422


def test_empty_speech_rejected(client):
    sid = start(client)
    assert client.post(f"/api/sessions/{sid}/turn", json={"text": "  "}).status_code == 422

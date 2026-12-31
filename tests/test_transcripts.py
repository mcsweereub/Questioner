"""Transcripts: search, save as a file (never overwriting), open only saved files, ask about a session."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from questioner import cli, transcripts
from questioner.api.app import create_app
from questioner.api.routes.transcripts import checked_quotes
from questioner.jobs import Jobs

from .conftest import AUTH, TOKEN, FakeConversation, space_id


@pytest.fixture
def opened():
    return []


@pytest.fixture
def client(store, fake_claude, live, opened, tmp_path, monkeypatch):
    monkeypatch.setenv("QUESTIONER_TRANSCRIPT_DIR", str(tmp_path / "Transcripts"))
    app = create_app(store, token=TOKEN, complete=fake_claude, jobs=Jobs(synchronous=True), live=live,
                     opener=lambda path, reveal: opened.append((path, reveal)))
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        yield c


def session(client, answer="I built a habit tracker with FastAPI and pytest.", space="interview") -> int:
    mode = "interview" if space == "interview" else "teach"
    sid = client.post("/api/sessions", json={"space_id": space_id(client, space), "mode": mode,
                                             "context": "Monzo backend"}).json()["session"]["id"]
    FakeConversation.script = ["Tell me about a project you're proud of."]
    client.post(f"/api/sessions/{sid}/turn", json={"kind": "start"})
    FakeConversation.script = ["Thanks. What was hard?"]
    client.post(f"/api/sessions/{sid}/turn", json={"text": answer, "spoken": True, "audio_ms": 6000, "lead_ms": 1500})
    client.post(f"/api/sessions/{sid}/turn", json={"kind": "hint"})
    return sid


def test_search_finds_words_in_transcripts(client):
    a = session(client)
    b = session(client, "I designed a nutrient schedule for lettuce.", space="hydroponics")
    hits = client.get("/api/transcripts", params={"q": "habit FASTAPI"}).json()["results"]
    assert [h["id"] for h in hits] == [a]
    assert hits[0]["matches"][0] == {"idx": 2, "speaker": "you", "snippet": "I built a habit tracker with FastAPI and pytest."}
    assert [h["id"] for h in client.get("/api/transcripts", params={"q": "lettuce"}).json()["results"]] == [b]
    assert client.get("/api/transcripts", params={"q": "monzo"}).json()["results"][0]["id"] == b  # setup counts too
    assert client.get("/api/transcripts", params={"q": "habit", "space_id": space_id(client, "hydroponics")}).json()["results"] == []
    assert client.get("/api/transcripts", params={"q": " "}).json()["results"] == []


def test_save_never_overwrites_and_open_only_saved_files(client, opened, tmp_path):
    sid = session(client)
    client.put("/api/settings", json={"name": "Alex"})
    p1 = client.post(f"/api/sessions/{sid}/transcript/save").json()["path"]
    p2 = client.post(f"/api/sessions/{sid}/transcript/save").json()["path"]
    assert p1 != p2 and p2.endswith("Interview prep · Interview (2).md")
    text = open(p1, encoding="utf-8").read()
    assert text.startswith("# Interview prep · Interview\n") and "Monzo backend" in text
    assert "spoken, 1.5 s to start" in text and "**Claude** (0:00)" in text
    assert "I built a habit tracker with FastAPI and pytest." in text and "*Alex asked for a hint." in text
    assert client.post("/api/open", json={"path": p1, "reveal": True}).json()["ok"]
    assert opened == [(transcripts.Path(p1).resolve(), True)]
    outside = tmp_path / "secret.txt"
    outside.write_text("x")
    assert client.post("/api/open", json={"path": str(outside)}).status_code == 403
    assert client.post("/api/open", json={"path": p1 + "\\..\\..\\secret.txt"}).status_code == 403


def test_filename_is_safe():
    assert transcripts.filename({"title": 'Why: "Monzo"? <round 1>/2', "started_at": "2026-12-09T10:00:00"}) == \
        "2026-12-09 Why Monzo round 1 2.md"


def test_ask_about_a_session(client, fake_claude, store):
    sid = session(client)
    r = client.post(f"/api/sessions/{sid}/ask", json={"question": "Was my project answer specific enough?"})
    assert r.json()["job"]["state"] == "done", r.json()
    call = fake_claude.calls[-1]
    assert call["feature"] == "ask" and call["model"] == "claude-sonnet-5-5"
    assert "[T2] User: I built a habit tracker" in call["user"] and "<question>" in call["user"]
    assert "T2: 9 words, 6 s, 1.5 s before starting" in call["user"]
    q = client.get(f"/api/sessions/{sid}").json()["questions"]
    assert q[0]["answer"] == "You were specific: you named the tools."
    assert q[0]["quotes"] == [{"turn": 2, "quote": "habit tracker with FastAPI"}, {"turn": 2, "quote": "and pytest"}]
    # A follow-up sees the earlier question and answer.
    client.post(f"/api/sessions/{sid}/ask", json={"question": "And how could I improve it?"})
    assert "<earlier_questions>" in fake_claude.calls[-1]["user"] and "Was my project answer" in fake_claude.calls[-1]["user"]
    assert client.delete(f"/api/questions/{q[0]['id']}").json()["ok"]
    assert len(client.get(f"/api/sessions/{sid}").json()["questions"]) == 1


def test_ask_needs_something_said(client):
    sid = client.post("/api/sessions", json={"space_id": space_id(client), "mode": "interview"}).json()["session"]["id"]
    assert client.post(f"/api/sessions/{sid}/ask", json={"question": "How did I do?"}).status_code == 422


def test_checked_quotes_tolerates_punctuation_and_case():
    turns = [{"idx": 1, "text": "Well, I — honestly — love Monzo’s app!"}]
    assert checked_quotes([{"turn": 1, "quote": "love monzo's app"}], turns) == [{"turn": 1, "quote": "love monzo's app"}]
    assert checked_quotes([{"turn": 1, "quote": "hate it"}], turns) == []


def test_cli_transcript_and_search(client, store):
    sid = session(client)
    out = cli.cmd_transcript(store, type("A", (), {"id": sid})())
    you = [t for t in out["turns"] if t["speaker"] == "you"]
    assert you[0] == {"turn": 2, "speaker": "you", "text": "I built a habit tracker with FastAPI and pytest.", "at": you[0]["at"],
                      "kind": "speech", "spoken": True, "words": 9, "seconds_to_start": 1.5}
    assert you[1]["kind"] == "hint"
    res = cli.cmd_search(store, type("A", (), {"words": ["pytest"], "space": None})())["results"]
    assert res[0]["id"] == sid and res[0]["match_count"] == 1

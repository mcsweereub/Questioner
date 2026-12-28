"""One-way (recorded) interview practice: set up, timed answers, report. Synthetic audio only."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from questioner import one_way, voice
from questioner.api.app import create_app
from questioner.jobs import Jobs
from questioner.live import Live
from questioner.spaces import BUILTIN_BY_KEY
from questioner.store import Store

from .conftest import AUTH, TOKEN, FakeConversation, space_id
from .test_voice import FakeMic, FakeTranscriber, feed_in_blocks, quiet, speech


def make_role(store, client, questions=("Why us?", "Tell me about a conflict.", "What are you proud of?")) -> int:
    role = client.post("/api/roles", json={"company": "Monzo", "title": "Backend Engineer"}).json()["role"]
    for q in questions:
        store.add_prep_question(role["id"], q)
    return role["id"]


def start(client, role_id, **extra):
    return client.post("/api/sessions", json={"space_id": space_id(client), "mode": "one_way", "role_id": role_id, **extra})


def answer(client, sid, question, **body):
    return client.post(f"/api/sessions/{sid}/answer", json={"question": question, **body})


def test_setup_takes_the_likely_questions_and_default_timings(store, client):
    rid = make_role(store, client)
    r = start(client, rid, length=2)
    assert r.status_code == 200, r.text
    session = r.json()["session"]
    assert session["setup"]["one_way"] == {"questions": ["Why us?", "Tell me about a conflict."], "prep_seconds": 30,
                                           "answer_seconds": 120, "rerecord": False}
    assert not FakeConversation.instances  # no live call, not even warmed
    assert session["system"] == ""


def test_timings_are_remembered_for_the_role_and_other_modes_keep_them(store, client):
    rid = make_role(store, client)
    client.post("/api/sessions", json={"space_id": space_id(client), "mode": "interview", "role_id": rid,
                                       "focus": ["Technical"], "difficulty": "tough"})
    one = start(client, rid, prep_seconds=45, answer_seconds=90, rerecord=True).json()["session"]["setup"]
    assert one["focus"] == [] and store.role(rid)["setup"]["focus"] == ["Technical"]
    assert store.role(rid)["setup"]["difficulty"] == "tough"
    client.post("/api/sessions", json={"space_id": space_id(client), "mode": "interview", "role_id": rid, "use_prep": False})
    remembered = store.role(rid)["setup"]
    assert remembered["answer_seconds"] == 90 and remembered["use_prep"] is False and remembered["mode"] == "interview"
    cfg = start(client, rid).json()["session"]["setup"]["one_way"]
    assert (cfg["prep_seconds"], cfg["answer_seconds"], cfg["rerecord"]) == (45, 90, True)


def test_needs_a_role_with_questions(store, client):
    sid = space_id(client)
    r = client.post("/api/sessions", json={"space_id": sid, "mode": "one_way"})
    assert r.status_code == 422 and "company and role" in r.json()["detail"]
    r = start(client, make_role(store, client, questions=()))
    assert r.status_code == 422 and "likely questions" in r.json()["detail"]
    assert start(client, make_role(store, client), answer_seconds=5).status_code == 422


def test_questions_not_yet_practised_come_first(store, client):
    rid = make_role(store, client)
    first = start(client, rid, length=2).json()["session"]["id"]
    answer(client, first, 0, text="Because.")
    cfg = start(client, rid, length=2).json()["session"]["setup"]["one_way"]
    assert cfg["questions"] == ["Tell me about a conflict.", "What are you proud of?"]  # "Why us?" was asked


def test_answers_are_stored_in_order_once_with_time_used(store, client, fake_claude):
    rid = make_role(store, client)
    sid = start(client, rid, answer_seconds=60).json()["session"]["id"]
    assert answer(client, sid, 1, text="Too soon.").status_code == 409
    q, a = answer(client, sid, 0, text="I built it.", spoken=True, lead_ms=2000, audio_ms=30_000).json()["turns"]
    assert (q["speaker"], q["kind"], q["text"]) == ("claude", "question", "Why us?")
    assert (a["used_ms"], a["limit_ms"]) == (32_000, 60_000)  # start of the answer to the last word
    assert answer(client, sid, 0, text="Again.").status_code == 409  # one go each
    a = answer(client, sid, 1, spoken=True, lead_ms=None, audio_ms=0).json()["turns"][1]
    assert (a["text"], a["used_ms"]) == ("", 0)  # nothing said
    a = answer(client, sid, 2, text="Typed.", used_ms=999_000).json()["turns"][1]
    assert a["used_ms"] == 60_000  # never more than the limit
    assert answer(client, sid, 3, text="There is no fourth.").status_code == 409
    assert fake_claude.calls == [] and not FakeConversation.instances
    assert client.post(f"/api/sessions/{sid}/turn", json={"text": "hello"}).status_code == 409


def test_report_has_timing_and_claude_is_told_about_the_format(store, client, fake_claude):
    rid = make_role(store, client)
    store.update_prep_question(store.prep_questions(rid)[0]["id"], {"bullets": "- the mission"})
    sid = start(client, rid, answer_seconds=60, use_prep=False).json()["session"]["id"]
    answer(client, sid, 0, text="I like the mission.", spoken=True, lead_ms=1000, audio_ms=59_000)
    answer(client, sid, 1)
    client.post(f"/api/sessions/{sid}/end", json={})
    report = client.get(f"/api/sessions/{sid}").json()["session"]["report"]
    assert report["timing"] == [
        {"question": "Why us?", "turn": 2, "used_seconds": 60, "limit_seconds": 60, "ran_out": True, "answered": True},
        {"question": "Tell me about a conflict.", "turn": 4, "used_seconds": 0, "limit_seconds": 60, "ran_out": False,
         "answered": False}]
    assert report["delivery"]["per_answer"][0]["used_seconds"] == 60
    call = next(c for c in fake_claude.calls if c["feature"] == "report")
    assert "one-way (recorded)" in call["system"] and "Never present any score" in call["system"]
    assert "[T2] 60 s of 60 s (ran out of time)" in call["user"] and "(no answer)" in call["user"]
    assert "- the mission" in call["user"]  # your bullets always go with one-way questions
    assert "Difficulty:" not in call["user"]


def test_other_modes_report_without_timing(client, fake_claude):
    sid = client.post("/api/sessions", json={"space_id": space_id(client), "mode": "interview"}).json()["session"]["id"]
    client.post(f"/api/sessions/{sid}/turn", json={"text": "I built a habit tracker."})
    client.post(f"/api/sessions/{sid}/end", json={})
    report = client.get(f"/api/sessions/{sid}").json()["session"]["report"]
    assert "timing" not in report and "used_seconds" not in report["delivery"]["per_answer"][0]
    assert "one-way" not in fake_claude.calls[-1]["system"]


def test_an_existing_interview_space_gets_the_mode_once(tmp_path):
    path = tmp_path / "old.sqlite3"
    s = Store(path)
    space = next(x for x in s.spaces() if x["key"] == "interview")
    s.update_space(space["id"], {"modes": ["interview", "quiz"]})  # as seeded before the mode existed
    s.write("DELETE FROM meta WHERE key = 'one_way_added'")
    s.close()
    s = Store(path)
    assert s.space(space["id"])["modes"] == ["interview", "one_way", "quiz"]
    s.update_space(space["id"], {"modes": ["interview"]})  # unticked by the user: stays off
    s.close()
    s = Store(path)
    assert s.space(space["id"])["modes"] == ["interview"]
    s.close()
    assert "one_way" in BUILTIN_BY_KEY["interview"].modes


def test_a_copy_of_interview_prep_leaves_the_mode_behind(client):
    copy = client.post(f"/api/spaces/{space_id(client)}/copy").json()["space"]
    assert "one_way" not in copy["modes"] and "interview" in copy["modes"]


# -- timing in the recorder ----------------------------------------------------------------------
def test_recording_stops_at_the_limit_and_silence_never_ends_it():
    rec = voice.Recording(1, FakeTranscriber(), auto_end_seconds=0, limit_ms=6000)
    feed_in_blocks(rec.feed, np.concatenate([speech(1), quiet(4)]))
    assert not rec.auto_end and not rec.limit_reached
    feed_in_blocks(rec.feed, speech(5))
    snap = rec.snapshot()
    assert snap["limit_reached"] and not snap["auto_end"] and snap["elapsed_ms"] <= 6000
    out = rec.finish()
    assert out["lead_ms"] + out["audio_ms"] <= 6000


def test_a_recording_without_a_limit_is_unchanged():
    rec = voice.Recording(1, FakeTranscriber(), auto_end_seconds=5)
    feed_in_blocks(rec.feed, np.concatenate([speech(1), quiet(6)]))
    assert rec.auto_end and not rec.limit_reached and rec.snapshot()["limit_ms"] == 0
    rec.discard()


@pytest.fixture
def vclient(store, monkeypatch):
    mics: list[FakeMic] = []
    v = voice.Voice(transcriber=FakeTranscriber(), mic_factory=lambda d, cb: mics.append(FakeMic(d, cb)) or mics[-1])
    monkeypatch.setattr(v, "available", lambda: (True, ""))
    app = create_app(store, token=TOKEN, jobs=Jobs(synchronous=True), live=Live(store, FakeConversation, synchronous=True),
                     speech=v, complete=lambda *a, **k: pytest.fail("Claude isn't called while answering"))
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        yield c, mics


def test_voice_uses_the_answer_limit_and_keeps_the_recording(store, vclient):
    c, mics = vclient
    store.save_settings({"polish": False})
    sid = start(c, make_role(store, c), answer_seconds=30).json()["session"]["id"]
    rec = c.post("/api/voice/start", json={"session_id": sid}).json()["recording"]
    assert rec["limit_ms"] == 30_000 and rec["auto_end_ms"] == 0
    feed_in_blocks(mics[-1].on_audio, np.concatenate([quiet(0.5), speech(2), quiet(20)]))
    assert not c.get("/api/voice/state").json()["recording"]["auto_end"]  # 20 s of silence, still recording
    out = c.post("/api/voice/stop", json={"id": rec["id"]}).json()
    _, a = answer(c, sid, 0, text=out["text"], spoken=True, audio_ms=out["audio_ms"], lead_ms=out["lead_ms"],
                  recording_id=out["id"]).json()["turns"]
    assert 2000 <= a["used_ms"] <= 3000 and a["limit_ms"] == 30_000
    assert c.get(f"/api/turns/{a['id']}/audio").status_code == 200


def test_picking_and_config_defaults():
    assert one_way.config({}, {"answer_seconds": 180}, ["q"]) == {
        "questions": ["q"], "prep_seconds": 30, "answer_seconds": 180, "rerecord": False}
    assert one_way.config({"rerecord": False}, {"rerecord": True}, [])["rerecord"] is False  # a choice now wins

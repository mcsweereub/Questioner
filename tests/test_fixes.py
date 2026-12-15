"""Transcript accuracy: Claude's checked fixes for mis-heard words, kept recordings, re-checks, your words."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from questioner import fixes, prompts, voice
from questioner.api.app import create_app
from questioner.jobs import Jobs
from questioner.live import Live

from .conftest import AUTH, TOKEN, FakeClaude, FakeConversation, space_id
from .test_voice import SR, FakeTranscriber, quiet, speech

ANSWER = "So you register in program CS on Build2Services. Um, I would pick H1 depending on the needs, I did not."


class Rechecker(FakeTranscriber):
    def __init__(self):
        super().__init__()
        self.model_name = "large-v3-turbo"

    def transcribe_words(self, audio, prompt="", *, words=True):
        self.calls.append((len(audio) / SR, prompt))
        return "Heard again: pick each one.", ["each"]


@pytest.fixture
def setup(store, tmp_path):
    fake = FakeClaude()
    audio = voice.AudioStore(tmp_path / "audio")
    v = voice.Voice(transcriber=FakeTranscriber(), polisher=voice.Polisher(Rechecker()))
    app = create_app(store, token=TOKEN, complete=fake, jobs=Jobs(synchronous=True),
                     live=Live(store, FakeConversation, synchronous=True), speech=v, audio=audio)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        sp = store.space(space_id(c))
        s = store.add_session(space=sp, mode="interview", setup={"context": "Developer at FNZ"}, system="",
                              turn_model="", title="Mock")
        store.add_turn(s["id"], "claude", "How do you register services, and which lifetime would you pick?")
        you = store.add_turn(s["id"], "you", ANSWER, spoken=True, audio_ms=9000)
        store.update_session(s["id"], {"status": "ended"})
        yield c, fake, audio, s["id"], you["id"], v


def test_checks_keep_fillers_meaning_and_length():
    turn = {"speaker": "you", "kind": "speech", "edited": 0}
    ok = lambda h, m: fixes.check(turn, {"heard": h, "meant": m}, ANSWER)  # noqa: E731
    assert ok("pick H1", "pick each one") == ""
    assert ok("program CS on Build2Services", "Program.cs on builder.Services") == ""
    assert ok("Um, I would", "I would") == "changes filler words"
    assert ok("I did not", "I did") == "changes the meaning"
    assert ok("H", "each") == "not in the transcript"  # whole words only
    assert ok("pick H1 depending on the needs, I", "x") == "too long to be a mis-hearing"
    assert ok("Steve", "see") == "not in the transcript"
    assert fixes.check({**turn, "edited": 1}, {"heard": "pick H1", "meant": "x"}, ANSWER) == "not an uncorrected answer"


def test_fix_job_applies_only_checked_fixes_and_undo(setup, store):
    c, fake, _audio, sid, tid, _v = setup
    fake.fixes = [prompts.Fix(turn=2, heard="pick H1", meant="pick each one", why="sounds like it; asked about lifetimes"),
                  prompts.Fix(turn=2, heard="program CS on Build2Services", meant="Program.cs on builder.Services", why="ASP.NET"),
                  prompts.Fix(turn=2, heard="Um, I would", meant="I would", why="tidier"),     # fillers: refused
                  prompts.Fix(turn=1, heard="register", meant="add", why="Claude's own turn"),  # not an answer
                  prompts.Fix(turn=2, heard="the needs", meant="the nodes", why="unclear", certain=False)]
    job = c.post(f"/api/sessions/{sid}/transcript/fix").json()["job"]
    assert job["state"] == "done" and job["result"] == {"checked": 1, "fixed": 2, "rejected": 3}
    t = store.turn(tid)
    assert t["text"] == ("So you register in Program.cs on builder.Services. Um, I would pick each one depending on "
                         "the needs, I did not.")
    assert t["heard"] == ANSWER and [f["meant"] for f in t["fixes"]] == ["pick each one", "Program.cs on builder.Services"]
    call = fake.calls[-1]
    assert call["feature"] == "transcript-fix" and "Developer at FNZ" in call["user"] and "<transcript>" in call["user"]
    # Undo one fix: what the speech model heard comes back.
    t = c.delete(f"/api/turns/{tid}/fixes/0").json()["turn"]
    assert "pick H1" in t["text"] and len(t["fixes"]) == 1
    assert c.delete(f"/api/turns/{tid}/fixes/5").status_code == 409


def test_report_fixes_once_and_drops_the_recording(setup, store):
    c, fake, audio, sid, tid, _v = setup
    audio.save(sid, tid, [speech(1.0), speech(0.5)])
    assert c.get(f"/api/sessions/{sid}").json()["audio_turns"] == [tid]
    fake.fixes = [prompts.Fix(turn=2, heard="pick H1", meant="pick each one", why="")]
    job = c.post(f"/api/sessions/{sid}/report").json()["job"]
    assert job["state"] == "done", job
    assert [x["feature"] for x in fake.calls] == ["transcript-fix", "report"]
    assert "pick each one" in fake.calls[-1]["user"]  # the report reads the fixed text
    assert not audio.has(sid, tid)
    # A second report doesn't ask again (the answer was checked since its last re-check).
    c.post(f"/api/sessions/{sid}/report")
    assert [x["feature"] for x in fake.calls].count("transcript-fix") == 1


def test_kept_recordings_play_and_recheck_with_your_words(setup, store):
    c, fake, audio, sid, tid, v = setup
    c.put("/api/settings", json={"keep_audio": True, "my_words": "FNZ, builder.Services\nscoped"})
    audio.save(sid, tid, [speech(1.0), speech(0.5)])
    wav = c.get(f"/api/turns/{tid}/audio")
    assert wav.status_code == 200 and wav.content[:4] == b"RIFF"
    store.update_turn(tid, {"fixes": [{"heard": "a", "meant": "b", "why": ""}], "heard": ANSWER})
    job = c.post(f"/api/sessions/{sid}/transcript/recheck").json()["job"]
    assert job["state"] == "done" and job["result"]["rechecked"] == 1
    t = store.turn(tid)
    assert t["text"] == "Heard again: pick each one." and t["fixes"] == [] and t["heard_by"] == "large-v3-turbo"
    assert t["doubts"] == ["each"]
    prompt = v.polisher.transcriber.calls[-1][1]
    assert prompt.startswith("Glossary: FNZ, builder.Services, scoped")
    # Kept recordings survive the report; your own corrections are never overwritten by a re-check.
    c.post(f"/api/sessions/{sid}/report")
    assert audio.has(sid, tid)
    c.put(f"/api/turns/{tid}", json={"text": "My own words."})
    c.post(f"/api/sessions/{sid}/transcript/recheck")
    assert store.turn(tid)["text"] == "My own words."
    assert c.post("/api/sessions/999/transcript/recheck").status_code == 404


def test_recordings_of_deleted_sessions_are_purged(setup, store, tmp_path):
    c, fake, audio, sid, tid, _v = setup
    audio.save(sid, tid, [speech(0.5)])
    audio.save(4242, 1, [speech(0.5)])  # no such session
    create_app(store, token=TOKEN, complete=fake, jobs=Jobs(synchronous=True), audio=audio)
    assert audio.has(sid, tid) and not audio.has(4242, 1)
    c.delete(f"/api/sessions/{sid}")
    assert not audio.has(sid, tid)


def test_audio_round_trip_keeps_phrases_and_chunks_never_split_one():
    a, b = speech(1.2), speech(0.7) + quiet(0.7)
    joined = voice.split_at_gaps(np.concatenate([a, np.zeros(int(SR * voice.GAP), np.float32), b]))
    assert [len(x) for x in joined] == [len(a), len(b)]
    parts = voice.chunks([speech(10), speech(10), speech(10), speech(30)], limit_ms=25_000)
    assert [round(len(p) / SR) for p in parts] == [20, 10, 30]


def test_own_words_come_first_in_the_glossary():
    assert voice.own_words("FNZ, Program.cs\nfnz ; captive dependency") == ["FNZ", "Program.cs", "captive dependency"]
    v = voice.vocabulary("Developer at Monzo using FastAPI", own="FNZ")
    assert v.startswith("FNZ, ") and "FastAPI" in v

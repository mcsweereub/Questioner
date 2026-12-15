from __future__ import annotations

import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from questioner import voice
from questioner.api.app import create_app
from questioner.jobs import Jobs
from questioner.live import Live

from .conftest import AUTH, TOKEN, FakeClaude, FakeConversation, space_id

SR = voice.SAMPLE_RATE
rng = np.random.default_rng(0)


def speech(seconds: float) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    return (0.15 * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))).astype(np.float32)


def quiet(seconds: float) -> np.ndarray:
    return (0.0015 * rng.standard_normal(int(SR * seconds))).astype(np.float32)


def feed_in_blocks(target, audio: np.ndarray, block: int = 777) -> None:  # odd block size on purpose
    for i in range(0, len(audio), block):
        target(audio[i:i + block])


class FakeTranscriber(voice.Transcriber):
    def __init__(self):
        super().__init__("base.en")
        self.status = "ready"
        self.calls: list[tuple[float, str]] = []

    def load(self) -> bool:
        return True

    def load_in_background(self) -> None:
        pass

    def transcribe(self, audio, prompt=""):
        self.calls.append((len(audio) / SR, prompt))
        return f"phrase {len(self.calls)}."

    def transcribe_words(self, audio, prompt="", *, words=True):
        return self.transcribe(audio, prompt), (["unsure"] if words else [])


class FakeMic:
    def __init__(self, device, on_audio):
        self.device, self.on_audio = device, on_audio
        self.started = self.closed = False

    def start(self):
        self.started = True

    def close(self):
        self.closed = True


# -- segmentation --------------------------------------------------------------------------------
def test_phrases_are_cut_at_pauses_not_inside_speech():
    got: list[voice.Phrase] = []
    s = voice.Segmenter(got.append)
    feed_in_blocks(s.feed, np.concatenate([quiet(1), speech(2), quiet(0.3), speech(1), quiet(1.2), speech(1.5), quiet(0.5)]))
    s.flush()
    snapshots = [p for p in got if p.provisional]
    got = [p for p in got if not p.provisional]
    assert len(got) == 2  # the 0.3 s gap is inside a phrase; the 1.2 s gap ends one
    assert len(snapshots) == 2 and got[1].same_as_provisional  # each long pause took a snapshot
    assert 3.0 < len(got[0].audio) / SR < 3.9  # 2 + 0.3 + 1 s, plus pre-roll and a little pause
    assert got[0].start_ms == pytest.approx(700, abs=100)  # 300 ms of pre-roll before speech at 1 s
    assert s.first_speech_ms == pytest.approx(1000, abs=90)


def test_clicks_are_not_phrases_and_silence_counts():
    got: list[voice.Phrase] = []
    s = voice.Segmenter(got.append)
    feed_in_blocks(s.feed, np.concatenate([quiet(0.5), speech(0.09), quiet(2)]))
    s.flush()
    assert got == []
    assert s.silence_ms > 1500


def test_long_speech_is_split_below_whispers_window():
    got: list[voice.Phrase] = []
    s = voice.Segmenter(got.append, max_phrase_ms=5000)
    feed_in_blocks(s.feed, speech(12))
    s.flush()
    assert len(got) >= 3 and all(len(p.audio) / SR <= 5.1 for p in got)
    assert abs(sum(len(p.audio) for p in got) / SR - 12) < 0.5  # nothing lost or doubled


def test_noise_floor_adapts_to_a_steady_hum():
    got: list[voice.Phrase] = []
    s = voice.Segmenter(got.append)
    hum = (0.01 * np.sin(2 * np.pi * 50 * np.arange(SR * 3) / SR)).astype(np.float32)  # loud, steady
    feed_in_blocks(s.feed, hum)
    assert not s.in_speech


def test_resampling_to_16k():
    assert len(voice.to_16k(np.zeros((4800, 1), np.float32), 48_000)) == 1600
    assert len(voice.to_16k(np.zeros(4410, np.float32), 44_100)) == 1600


def test_vocabulary_picks_technical_terms():
    v = voice.vocabulary("junior developer at Monzo", "We use FastAPI, SQLite and PostgreSQL. Banking is hard.")
    assert "FastAPI" in v and "SQLite" in v and "PostgreSQL" in v and "Monzo" in v
    assert "Banking" not in v and "We" not in v


# -- a recording ---------------------------------------------------------------------------------
def test_recording_transcribes_as_you_go_and_finishes_quickly():
    t = FakeTranscriber()
    rec = voice.Recording(1, t, vocab="FastAPI")
    feed_in_blocks(rec.feed, np.concatenate([quiet(0.6), speech(1.5), quiet(1.0)]))
    deadline = time.time() + 2
    while not (rec.phrases and rec.phrases[0].done) and time.time() < deadline:
        time.sleep(0.01)
    assert rec.phrases[0].done  # the first phrase was done while "still talking"
    feed_in_blocks(rec.feed, np.concatenate([speech(1.0), quiet(0.2)]))
    out = rec.finish()
    assert out["text"] == "phrase 1. phrase 2."
    assert out["lead_ms"] == pytest.approx(600, abs=90)
    assert out["audio_ms"] == pytest.approx(3500, abs=150)
    assert t.calls[0][1] == "Glossary: FastAPI. " and "phrase 1." in t.calls[1][1]  # earlier text primes the next


def test_auto_end_after_silence_only_once_you_have_spoken():
    rec = voice.Recording(1, FakeTranscriber(), auto_end_seconds=5)
    feed_in_blocks(rec.feed, quiet(6))
    assert not rec.auto_end  # waiting for you to start
    feed_in_blocks(rec.feed, np.concatenate([speech(1), quiet(4)]))
    assert not rec.auto_end
    feed_in_blocks(rec.feed, quiet(1.2))
    assert rec.auto_end and rec.snapshot()["auto_end"]
    rec.discard()


# -- the API ---------------------------------------------------------------------------------------
@pytest.fixture
def vclient(store, monkeypatch):
    t = FakeTranscriber()
    mics: list[FakeMic] = []

    def factory(device, on_audio):
        m = FakeMic(device, on_audio)
        mics.append(m)
        return m

    v = voice.Voice(transcriber=t, mic_factory=factory)
    monkeypatch.setattr(v, "available", lambda: (True, ""))
    app = create_app(store, token=TOKEN, complete=FakeClaude(), jobs=Jobs(synchronous=True),
                     live=Live(store, FakeConversation, synchronous=True), speech=v)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        yield c, mics, t


def test_voice_round_trip_then_spoken_turn(vclient):
    c, mics, t = vclient
    sid = c.post("/api/sessions", json={"space_id": space_id(c), "mode": "interview", "context": "Data role at Monzo"}).json()["session"]["id"]
    rec = c.post("/api/voice/start", json={"session_id": sid}).json()["recording"]
    assert mics[-1].started
    feed_in_blocks(mics[-1].on_audio, np.concatenate([quiet(0.9), speech(2), quiet(0.3)]))
    state = c.get("/api/voice/state").json()["recording"]
    assert state["has_speech"] and state["id"] == rec["id"]
    out = c.post("/api/voice/stop", json={"id": rec["id"]}).json()
    assert out["text"] == "phrase 1." and mics[-1].closed
    assert "Monzo" in t.calls[0][1]  # the session's vocabulary primed Whisper
    assert c.get("/api/voice/state").json()["recording"] is None
    r = c.post(f"/api/sessions/{sid}/turn", json={"text": out["text"], "spoken": True, "audio_ms": out["audio_ms"], "lead_ms": out["lead_ms"]})
    user = [line for line in r.text.splitlines() if '"user"' in line][0]
    assert '"lead_ms": ' in user and '"spoken": 1' in user
    assert c.post("/api/voice/stop", json={"id": rec["id"]}).status_code == 409


def test_one_recording_at_a_time_and_ending_the_session_drops_it(vclient):
    c, mics, _ = vclient
    sid = c.post("/api/sessions", json={"space_id": space_id(c), "mode": "interview"}).json()["session"]["id"]
    first = c.post("/api/voice/start", json={"session_id": sid}).json()["recording"]["id"]
    second = c.post("/api/voice/start", json={"session_id": sid}).json()["recording"]["id"]
    assert first != second and mics[0].closed and not mics[1].closed
    c.post(f"/api/sessions/{sid}/end", json={"report": False})
    assert mics[1].closed and c.get("/api/voice/state").json()["recording"] is None
    assert c.post("/api/voice/start", json={"session_id": sid}).status_code == 409


def test_voice_settings_are_validated(vclient):
    c, _, _ = vclient
    assert c.put("/api/settings", json={"stt_model": "large-v3"}).status_code == 422
    assert c.put("/api/settings", json={"auto_end_seconds": 2}).status_code == 422
    assert c.put("/api/settings", json={"auto_end_seconds": 20, "hands_free": False}).json()["settings"]["auto_end_seconds"] == 20


def test_a_pause_is_transcribed_provisionally_and_reused():
    t = FakeTranscriber()
    rec = voice.Recording(1, t)
    feed_in_blocks(rec.feed, np.concatenate([quiet(0.5), speech(2), quiet(0.55)]))  # past 450 ms: snapshot
    deadline = time.time() + 2
    while not (rec.prov and rec.prov.done) and time.time() < deadline:
        time.sleep(0.01)
    assert rec.prov and rec.prov.done and len(t.calls) == 1
    out = rec.finish()  # Space pressed: no second transcription needed
    assert out["text"] == "phrase 1." and len(t.calls) == 1 and rec.reused == 1


def test_a_declined_snapshot_never_stands_in_for_the_phrase():
    got: list[voice.Phrase] = []
    calls = {"n": 0}

    def on_phrase(p):
        got.append(p)
        if p.provisional:
            calls["n"] += 1
            return calls["n"] == 1  # take the first snapshot, decline the second (worker busy)
        return True

    s = voice.Segmenter(on_phrase)
    feed_in_blocks(s.feed, np.concatenate([quiet(0.5), speech(1.5), quiet(0.55), speech(1.0), quiet(0.9)]))
    final = [p for p in got if not p.provisional]
    assert len(final) == 1 and not final[0].same_as_provisional  # words after snapshot 1 must be kept


def test_speech_after_a_snapshot_discards_it():
    t = FakeTranscriber()
    rec = voice.Recording(1, t)
    feed_in_blocks(rec.feed, np.concatenate([quiet(0.5), speech(1.5), quiet(0.5), speech(1.0), quiet(1.0)]))
    out = rec.finish()
    assert rec.reused == 0 or out["text"].count("phrase") == 1  # never the stale snapshot plus the full phrase
    assert len(rec.phrases) == 1
    assert t.calls[-1][0] > 3.0  # the final transcription covered the whole phrase


class SlowPolishTranscriber(FakeTranscriber):
    def __init__(self):
        super().__init__()
        self.model_name = "small.en"

    def transcribe(self, audio, prompt=""):
        time.sleep(0.05)
        self.calls.append((len(audio) / SR, prompt))
        return f"accurate {len(self.calls)}."


def test_spoken_answer_is_rechecked_before_the_report(store, monkeypatch):
    polish = SlowPolishTranscriber()
    mics: list[FakeMic] = []
    v = voice.Voice(transcriber=FakeTranscriber(), polisher=voice.Polisher(polish),
                    mic_factory=lambda d, cb: mics.append(FakeMic(d, cb)) or mics[-1])
    monkeypatch.setattr(v, "available", lambda: (True, ""))
    fake = FakeClaude()
    app = create_app(store, token=TOKEN, complete=fake, jobs=Jobs(synchronous=True),
                     live=Live(store, FakeConversation, synchronous=True), speech=v)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        sid = c.post("/api/sessions", json={"space_id": space_id(c), "mode": "interview"}).json()["session"]["id"]
        rec = c.post("/api/voice/start", json={"session_id": sid}).json()["recording"]
        feed_in_blocks(mics[-1].on_audio, np.concatenate([quiet(0.5), speech(1.5), quiet(1.0), speech(1.0), quiet(0.8)]))
        out = c.post("/api/voice/stop", json={"id": rec["id"]}).json()
        assert out["text"] == "phrase 1. phrase 2."  # the live model
        c.post(f"/api/sessions/{sid}/turn", json={"text": out["text"], "spoken": True, "recording_id": rec["id"]})
        c.post(f"/api/sessions/{sid}/end", json={})  # the report waits for the re-check
        you = [t for t in c.get(f"/api/sessions/{sid}").json()["turns"] if t["speaker"] == "you"][0]
        # Both phrases are re-checked together, as one chunk.
        assert you["text"] == "accurate 1." and you["heard_by"] == "large-v3-turbo" and you["doubts"] == ["unsure"]
        assert "accurate 1." in fake.calls[-1]["user"]
        assert len(polish.calls) == 1 and 2.5 < polish.calls[0][0] < 4.5


def test_recheck_never_overwrites_your_fix(store, monkeypatch):
    import json
    import threading

    gate = threading.Event()

    class Gated(SlowPolishTranscriber):
        def transcribe(self, audio, prompt=""):
            gate.wait(5)
            return "accurate."

    v = voice.Voice(transcriber=FakeTranscriber(), polisher=voice.Polisher(Gated()), mic_factory=FakeMic)
    monkeypatch.setattr(v, "available", lambda: (True, ""))
    app = create_app(store, token=TOKEN, complete=FakeClaude(), jobs=Jobs(synchronous=True),
                     live=Live(store, FakeConversation, synchronous=True), speech=v)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        sid = c.post("/api/sessions", json={"space_id": space_id(c), "mode": "interview"}).json()["session"]["id"]
        rec = c.post("/api/voice/start", json={"session_id": sid}).json()["recording"]
        feed_in_blocks(v.current.feed, np.concatenate([quiet(0.5), speech(1.5), quiet(0.9)]))
        out = c.post("/api/voice/stop", json={"id": rec["id"]}).json()
        r = c.post(f"/api/sessions/{sid}/turn", json={"text": out["text"], "spoken": True, "recording_id": rec["id"]})
        tid = json.loads([line for line in r.text.splitlines() if '"user"' in line][0])["turn"]["id"]
        assert c.get(f"/api/sessions/{sid}").json()["polishing"] is True
        c.put(f"/api/turns/{tid}", json={"text": "My own words."})
        gate.set()
        assert v.polisher.wait(sid, 5)
        assert store.turn(tid)["text"] == "My own words."

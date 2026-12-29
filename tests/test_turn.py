"""Smart Turn in shadow mode: the features, the log (with a fake model) and the report. No real model."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from questioner import turn, voice
from questioner.api.app import create_app

from .conftest import AUTH, TOKEN, space_id
from .pipecat_whisper_features import compute_whisper_log_mel_features
from .test_voice import FakeMic, FakeTranscriber, feed_in_blocks, quiet, speech

_spec = importlib.util.spec_from_file_location("turn_report", Path(__file__).parents[1] / "scripts" / "turn_report.py")
turn_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(turn_report)


class FakeModel:
    def __init__(self, *probabilities: float):
        self.probabilities = list(probabilities)
        self.heard: list[np.ndarray] = []

    def complete(self, audio):
        self.heard.append(audio)
        return self.probabilities.pop(0) if self.probabilities else 0.5


def rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def answer(log: turn.ShadowLog | None, audio: np.ndarray, **kw) -> tuple[voice.Recording, dict]:
    rec = voice.Recording(1, FakeTranscriber(), shadow=log, **kw)
    feed_in_blocks(rec.feed, audio)
    out = rec.finish()
    if log:
        log.wait()
    return rec, out


# -- features ------------------------------------------------------------------------------------
@pytest.mark.parametrize("seconds", [1.3, 8.0, 11.0])
def test_features_match_pipecats_reference(seconds):
    audio = np.concatenate([speech(seconds - 0.5), quiet(0.5)])
    last = audio[-turn.SAMPLES:]
    front_padded = np.pad(last, (turn.SAMPLES - len(last), 0))  # what Pipecat's analyser passes in
    ours, reference = turn.features(audio), compute_whisper_log_mel_features(front_padded)
    assert ours.shape == reference.shape == (80, 800)
    assert ours.dtype == np.float32
    np.testing.assert_allclose(ours, reference, atol=1e-3)


# -- the log -------------------------------------------------------------------------------------
def test_each_pause_is_logged_with_how_it_turned_out(tmp_path):
    model = FakeModel(0.2, 0.9)
    log = turn.ShadowLog(tmp_path / "shadow.jsonl", loader=lambda: model)
    rec, out = answer(log, np.concatenate([quiet(0.5), speech(2), quiet(2), speech(1), quiet(3)]))
    first, second = rows(log.path)
    assert set(first) == {"at", "answer", "p", "infer_ms", "pause_ms", "resumed"}  # no audio, no words
    assert first["answer"] == second["answer"] == rec.id
    assert (first["p"], first["resumed"]) == (0.2, True)
    assert first["pause_ms"] == pytest.approx(2000, abs=100)
    assert (second["p"], second["resumed"]) == (0.9, False)
    assert second["pause_ms"] == pytest.approx(3000, abs=100)
    assert first["infer_ms"] >= 0
    # the model heard the whole answer so far (not just the latest phrase), with ~180 ms of the pause
    assert len(model.heard[0]) / voice.SAMPLE_RATE == pytest.approx(2.68, abs=0.1)
    assert len(model.heard[1]) / voice.SAMPLE_RATE == pytest.approx(5.68, abs=0.1)


def test_the_model_hears_at_most_the_last_8_seconds(tmp_path):
    model = FakeModel()
    log = turn.ShadowLog(tmp_path / "shadow.jsonl", loader=lambda: model)
    answer(log, np.concatenate([speech(12), quiet(1)]))
    assert 7.5 < len(model.heard[0]) / voice.SAMPLE_RATE <= 8.1


def test_a_click_during_a_pause_is_not_carrying_on(tmp_path):
    model = FakeModel(0.8, 0.1)
    log = turn.ShadowLog(tmp_path / "shadow.jsonl", loader=lambda: model)
    answer(log, np.concatenate([quiet(0.5), speech(2), quiet(2), speech(0.09), quiet(2)]))
    (only,) = rows(log.path)
    assert only["p"] == 0.8 and not only["resumed"] and only["pause_ms"] == pytest.approx(4100, abs=150)
    assert len(model.heard) == 1


def test_auto_end_is_unchanged_whatever_the_model_says(tmp_path):
    log = turn.ShadowLog(tmp_path / "shadow.jsonl", loader=lambda: FakeModel(1.0))
    rec = voice.Recording(1, FakeTranscriber(), auto_end_seconds=5, shadow=log)
    feed_in_blocks(rec.feed, np.concatenate([speech(1), quiet(4.5)]))
    assert not rec.auto_end and rec.snapshot()["auto_end_ms"] == 5000
    feed_in_blocks(rec.feed, quiet(0.8))
    assert rec.auto_end
    rec.discard()


def test_one_way_answers_and_thrown_away_answers_log_nothing(tmp_path):
    model = FakeModel()
    log = turn.ShadowLog(tmp_path / "shadow.jsonl", loader=lambda: model)
    answer(log, np.concatenate([speech(2), quiet(2)]), auto_end_seconds=0, limit_ms=60_000)
    assert not model.heard
    rec = voice.Recording(1, FakeTranscriber(), shadow=log)
    feed_in_blocks(rec.feed, np.concatenate([speech(2), quiet(2)]))
    rec.discard()  # Esc
    log.wait()
    assert rows(log.path) == []


def _fails_to_load():
    raise OSError("no network")


class BrokenModel:
    def complete(self, audio):
        raise RuntimeError("bad graph")


class BrokenWatch(turn.ShadowLog):
    def run_model(self, pause, audio):
        raise RuntimeError("anything at all")


@pytest.mark.parametrize("make", [lambda p: turn.ShadowLog(p, loader=_fails_to_load),
                                  lambda p: turn.ShadowLog(p, loader=BrokenModel),
                                  lambda p: BrokenWatch(p)])
def test_a_model_that_fails_changes_nothing(tmp_path, make):
    audio = np.concatenate([quiet(0.5), speech(2), quiet(1), speech(1), quiet(6)])
    plain_rec, plain = answer(None, audio, auto_end_seconds=5)
    log = make(tmp_path / "shadow.jsonl")
    rec, out = answer(log, audio, auto_end_seconds=5)
    assert (out["text"], out["audio_ms"], out["lead_ms"]) == (plain["text"], plain["audio_ms"], plain["lead_ms"])
    assert rec.auto_end == plain_rec.auto_end is True
    logged = rows(log.path)
    assert all("error" in r for r in logged) and len(logged) <= 1  # noted once, not per pause


def test_an_error_in_the_watcher_never_reaches_the_recording(tmp_path):
    class Exploding:
        def pause(self, *a):
            raise RuntimeError

        speech = ended = pause

    got: list[voice.Phrase] = []
    s = voice.Segmenter(got.append, watch=Exploding())
    feed_in_blocks(s.feed, np.concatenate([quiet(0.5), speech(2), quiet(1)]))
    s.flush()
    assert [p.provisional for p in got] == [True, False]


def test_the_api_logs_to_the_data_folder(store, monkeypatch, tmp_path):
    monkeypatch.setattr(turn, "load_model", lambda: FakeModel(0.7))
    mics: list[FakeMic] = []
    v = voice.Voice(transcriber=FakeTranscriber(), mic_factory=lambda d, cb: mics.append(FakeMic(d, cb)) or mics[-1],
                    shadow=turn.ShadowLog(tmp_path / "data" / turn.LOG_NAME, loader=turn.load_model))
    monkeypatch.setattr(v, "available", lambda: (True, ""))
    app = create_app(store, token=TOKEN, speech=v)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        sid = c.post("/api/sessions", json={"space_id": space_id(c), "mode": "interview"}).json()["session"]["id"]
        rec = c.post("/api/voice/start", json={"session_id": sid}).json()["recording"]
        feed_in_blocks(mics[-1].on_audio, np.concatenate([quiet(0.5), speech(2), quiet(1)]))
        c.post("/api/voice/stop", json={"id": rec["id"]})
    v.shadow.wait()
    (row,) = rows(tmp_path / "data" / turn.LOG_NAME)
    assert row["p"] == 0.7 and row["answer"] == rec["id"]


# -- the download --------------------------------------------------------------------------------
def test_the_model_file_is_downloaded_once_and_its_hash_checked(tmp_path):
    good = b"model"
    calls = []

    def download(folder):
        calls.append(folder)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / turn.FILE).write_bytes(good)

    digest = hashlib.sha256(good).hexdigest()
    path = turn.fetch(tmp_path / "m", downloader=download, sha256=digest)
    assert turn.fetch(tmp_path / "m", downloader=download, sha256=digest) == path and len(calls) == 1
    path.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        turn.fetch(tmp_path / "m", downloader=download, sha256=digest)
    assert not path.exists()


# -- the report ----------------------------------------------------------------------------------
def pause(answer_id, p, pause_ms, resumed):
    return {"answer": answer_id, "p": p, "infer_ms": 80.0, "pause_ms": pause_ms, "resumed": resumed}


def test_report_counts_false_cuts_and_time_saved(tmp_path):
    pauses = [pause("a", 0.9, 2000, True), pause("a", 0.9, 5000, True), pause("a", 0.9, 15_000, False),
              pause("b", 0.2, 9000, True), pause("b", 0.8, 15_000, False),
              pause("c", 0.6, 2500, False)]  # Space pressed before the wait was up
    r = turn_report.evaluate(pauses, 4, 0.5)
    assert r == {"false_cuts": 1, "answers_cut": 1, "real_ends": 3, "shortened": 1, "saved_s": 11.0,
                 "saved_per_end_s": pytest.approx(11 / 3)}
    stricter = turn_report.evaluate(pauses, 6, 0.5)
    assert (stricter["false_cuts"], stricter["shortened"], stricter["saved_s"]) == (0, 2, 18.0)

    path = tmp_path / "log.jsonl"
    path.write_text("\n".join([*(json.dumps(p) for p in pauses), '{"at": "x", "error": "load: OSError"}', '{"p":']),
                    encoding="utf-8")
    read, errors = turn_report.read(path)
    assert read == pauses and len(errors) == 1
    text = turn_report.summary(read, [4], [0.5])
    assert "3 answers with pauses, 6 pauses" in text and "1 of 3" in text and "3/20" in text

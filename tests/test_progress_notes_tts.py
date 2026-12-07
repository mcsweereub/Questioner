"""Progress over sessions, Save to Notes (MyHub's inbox), Piper voices, and the CLI's open-session hand-off."""

from __future__ import annotations

import io
import json
import wave

import pytest
from fastapi.testclient import TestClient

from questioner import tts
from questioner.api.app import create_app
from questioner.jobs import Jobs

from .conftest import AUTH, TOKEN, FakeConversation, space_id


class FakeVoiceModel:
    def __init__(self, path):
        self.path = path
        self.said: list[str] = []

    def synthesize_wav(self, text, w, syn_config=None):
        self.said.append(text)
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"\0\0" * 2205)


@pytest.fixture
def piper(tmp_path):
    loads, downloads = [], []

    def downloader(voice_id, folder):
        downloads.append(voice_id)
        (folder / f"{voice_id}.onnx").write_bytes(b"x")
        (folder / f"{voice_id}.onnx.json").write_text("{}")

    def loader(path):
        loads.append(path.name)
        return FakeVoiceModel(path)

    folder = tmp_path / "piper"
    folder.mkdir()
    p = tts.Piper(folder=lambda: folder, loader=loader, downloader=downloader)
    p.loads, p.downloads = loads, downloads  # type: ignore[attr-defined]
    return p


@pytest.fixture
def client(store, fake_claude, live, piper):
    app = create_app(store, token=TOKEN, complete=fake_claude, jobs=Jobs(synchronous=True), live=live, piper=piper)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        yield c


def reported(client, text="I built a habit tracker with FastAPI.") -> int:
    sid = client.post("/api/sessions", json={"space_id": space_id(client), "mode": "interview"}).json()["session"]["id"]
    FakeConversation.script = ["Tell me about a project."]
    client.post(f"/api/sessions/{sid}/turn", json={"kind": "start"})
    FakeConversation.script = ["Thanks."]
    client.post(f"/api/sessions/{sid}/turn", json={"text": text})
    client.post(f"/api/sessions/{sid}/end", json={"report": True})
    return sid


# -- progress --------------------------------------------------------------------------------------
def test_progress(client, store):
    assert client.get("/api/progress").json()["points"] == []
    a, b = reported(client), reported(client, "Second answer, with um more words in it.")
    store.update_session(b, {"report": {**store.session(b)["report"], "overall_score": 9}})
    p = client.get(f"/api/progress?space_id={space_id(client)}").json()
    assert [x["id"] for x in p["points"]] == [a, b] and [x["score"] for x in p["points"]] == [7, 9]
    assert p["points"][0]["rubric"] == {"Structure": 4}
    assert p["criteria"][0] == "Structure"
    assert p["points"][1]["delivery"]["fillers_per_100"] > 0
    assert p["summary"]["sessions"] == 2 and p["summary"]["avg_score"] == 8.0
    assert p["summary"]["early_avg"] == 7.0 and p["summary"]["recent_avg"] == 9.0
    assert p["latest"]["id"] == b and p["latest"]["next_steps"] == ["Practise STAR"]
    assert client.get("/api/progress?space_id=999").status_code == 404


# -- notes -----------------------------------------------------------------------------------------
def test_notes_unavailable_standalone(client, monkeypatch):
    monkeypatch.delenv("HUB_NOTES_INBOX", raising=False)
    assert client.get("/api/notes").json()["available"] is False
    sid = reported(client)
    r = client.post(f"/api/sessions/{sid}/notes", json={"items": [{"topic": "Interviews"}]})
    assert r.status_code == 503 and "inside MyHub" in r.json()["detail"]


def test_save_to_notes(client, monkeypatch, tmp_path):
    inbox, notes_dir = tmp_path / "inbox", tmp_path / "Notes"
    (notes_dir / "Topics").mkdir(parents=True)
    (notes_dir / "Topics" / "job-interviews.md").write_text("---\ntitle: Job interviews\ntags: []\n---\nBody", encoding="utf-8")
    monkeypatch.setenv("HUB_NOTES_INBOX", str(inbox))
    monkeypatch.setenv("HUB_NOTES_DIR", str(notes_dir))
    st = client.get("/api/notes").json()
    assert st["available"] and st["topics"] == ["Job interviews"]

    sid = reported(client)
    r = client.post(f"/api/sessions/{sid}/notes", json={"items": [
        {"segment_idx": 1, "topic": "Job interviews"}, {"topic": "Interview prep"}]})
    assert r.status_code == 200, r.text
    files = sorted(inbox.glob("*.json"))
    assert len(files) == 2 and not list(inbox.glob("*.tmp"))  # written atomically
    reqs = [json.loads(f.read_text(encoding="utf-8")) for f in files]
    seg = next(q for q in reqs if q["title"] == "Projects")
    assert seg["action"] == "append" and seg["topic"] == "Job interviews" and seg["folder"] == "Topics"
    assert "- FastAPI" in seg["markdown"] and set(seg["tags"]) == {"projects", "interview-prep"}
    whole = next(q for q in reqs if q["topic"] == "Interview prep")
    assert "### Projects" in whole["markdown"] and "**Next time**" in whole["markdown"]
    exp = client.get(f"/api/sessions/{sid}").json()["notes_exports"]
    assert [(e["segment_idx"], e["topic"]) for e in exp] == [(1, "Job interviews"), (None, "Interview prep")]
    bad = client.post(f"/api/sessions/{sid}/notes", json={"items": [{"segment_idx": 7, "topic": "X"}]})
    assert bad.status_code == 422


# -- Piper -----------------------------------------------------------------------------------------
def test_piper_download_once_then_speak(client, piper):
    v = client.get("/api/tts").json()
    assert v["available"] and {x["status"] for x in v["voices"]} == {"missing"}
    r = client.post("/api/tts/speak", json={"text": "Hello  there.", "voice": "en_GB-alba-medium", "rate": 1.2})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    with wave.open(io.BytesIO(r.content)) as w:
        assert w.getframerate() == 22050 and w.getnframes() == 2205
    assert piper.model.said == ["Hello there."]
    client.post("/api/tts/speak", json={"text": "Again.", "voice": "en_GB-alba-medium"})
    assert piper.downloads == ["en_GB-alba-medium"] and piper.loads == ["en_GB-alba-medium.onnx"]  # kept loaded
    st = {x["id"]: x["status"] for x in client.get("/api/tts").json()["voices"]}
    assert st["en_GB-alba-medium"] == "loaded" and st["en_US-ryan-medium"] == "missing"
    assert client.post("/api/tts/speak", json={"text": "Hi", "voice": "xx_XX-nobody-medium"}).status_code == 422


def test_piper_download_failure_is_reported(client, piper):
    def broken(voice_id, folder):
        raise OSError("no network")
    piper.downloader = broken
    r = client.post("/api/tts/speak", json={"text": "Hi", "voice": "en_US-ryan-medium"})
    assert r.status_code == 422 and "no network" in r.json()["detail"]
    v = {x["id"]: x for x in client.get("/api/tts").json()["voices"]}["en_US-ryan-medium"]
    assert v["status"] == "error" and "no network" in v["error"]


def test_settings_accept_the_voice_engine(client):
    s = client.put("/api/settings", json={"tts_engine": "piper", "piper_voice": "en_US-ryan-medium"}).json()["settings"]
    assert s["tts_engine"] == "piper" and s["piper_voice"] == "en_US-ryan-medium"
    assert client.put("/api/settings", json={"tts_engine": "cloud"}).status_code == 422


# -- the CLI's hand-off --------------------------------------------------------------------------
def test_open_session_handoff(client, store):
    assert client.get("/api/status").json()["open_session"] is None
    store.set_meta("open_session", 5)
    assert client.get("/api/status").json()["open_session"] == 5
    client.post("/api/open-session/done")
    assert client.get("/api/status").json()["open_session"] is None

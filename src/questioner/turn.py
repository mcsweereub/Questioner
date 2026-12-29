"""Pipecat Smart Turn v3.2 ("has the speaker finished?"), in shadow mode: it only writes a log.

Nothing here changes when an answer ends. At each pause the model's probability is recorded, then how the
pause turned out (you spoke again, or the answer ended), so scripts/turn_report.py can say what a shorter
silence timer would have done. The log holds numbers only: no audio, no words.

- `TurnModel`: the ONNX file (downloaded once into models_dir()/smart-turn, hash checked), on one CPU thread.
- `ShadowLog`: the worker thread that loads the model, runs it and appends the log lines, so the microphone
  thread never waits for any of it. A failure to load or run is noted in the log and otherwise ignored.
- `PauseWatch`: one answer's pauses; `voice.Segmenter` tells it when you go quiet and when you speak.

Research: research/end-of-turn/FINDINGS.md in claude-config.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

REPO = "pipecat-ai/smart-turn-v3"
REVISION = "f766f81d3cfdf7737ac64aad813d91bbfd56bf93"
FILE = "smart-turn-v3.2-gpu.onnx"  # the unquantised (fp32) file, despite its name; it runs on the CPU
SHA256 = "ab8dc64b88713f90b571c15b714bd1330e6c883cad8763dacf65c9376dc539be"
SAMPLES = 8 * 16_000  # the model hears the last 8 s of the answer
LOG_NAME = "turn_shadow.jsonl"
# Less speech than this after a pause is a click or a cough, not you carrying on (voice.MIN_SPEECH_MS).
MIN_SPEECH_MS = 240
FRAME_MS = 30


def features(audio: np.ndarray, extractor: Any = None) -> np.ndarray:
    """16 kHz float samples -> the model's (80, 800) log-mel input: the last 8 s, zeros in front if shorter,
    normalised over the whole buffer."""
    if extractor is None:
        from faster_whisper.feature_extractor import FeatureExtractor

        extractor = FeatureExtractor(chunk_length=8)
    x = np.asarray(audio, dtype=np.float32)[-SAMPLES:]
    x = np.pad(x, (SAMPLES - len(x), 0))
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)
    return extractor(x.astype(np.float32), padding=0).astype(np.float32)


def _download(folder: Path) -> None:
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from huggingface_hub import hf_hub_download

    folder.mkdir(parents=True, exist_ok=True)
    hf_hub_download(REPO, FILE, revision=REVISION, local_dir=folder)


def fetch(folder: Path, *, downloader: Callable[[Path], None] = _download, sha256: str = SHA256) -> Path:
    """The model file, downloaded if it isn't there. A file with the wrong hash is deleted, never loaded."""
    path = folder / FILE
    if not path.is_file():
        downloader(folder)
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if digest != sha256:
        path.unlink()
        raise ValueError("the downloaded Smart Turn file doesn't match its pinned hash")
    return path


class TurnModel:
    def __init__(self, path: Path):
        import onnxruntime
        from faster_whisper.feature_extractor import FeatureExtractor

        so = onnxruntime.SessionOptions()
        so.intra_op_num_threads = 1  # leave the cores to Whisper
        so.inter_op_num_threads = 1
        self.session = onnxruntime.InferenceSession(str(path), sess_options=so, providers=["CPUExecutionProvider"])
        self.extractor = FeatureExtractor(chunk_length=8)

    def complete(self, audio: np.ndarray) -> float:
        """The probability that the speaker has finished their turn."""
        mel = features(audio, self.extractor)
        return float(self.session.run(None, {"input_features": mel[None]})[0].flat[0])


def load_model() -> TurnModel:
    from .voice import models_dir

    return TurnModel(fetch(models_dir() / "smart-turn"))


@dataclass
class Pause:
    answer: str  # the recording's id: which pauses belong to the same answer
    quiet_from_ms: int
    p: float | None = None
    ms: float = 0.0


class ShadowLog:
    """Runs the model and writes the log on one background thread, in the order things happened."""

    def __init__(self, path: Path, loader: Callable[[], Any] = load_model):
        self.path = path
        self.loader = loader
        self.model: Any = None
        self.failed = False  # the model wouldn't load: don't try again until the next start
        self.jobs: queue.Queue[Callable[[], None]] = queue.Queue()
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self.noted: set[str] = set()

    def watch(self, answer: str) -> PauseWatch:
        return PauseWatch(self, answer)

    def submit(self, job: Callable[[], None]) -> None:
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._loop, daemon=True, name="questioner-turn")
                self.thread.start()
        self.jobs.put(job)

    def wait(self) -> None:
        """Until everything submitted so far is done (tests)."""
        self.jobs.join()

    def run_model(self, pause: Pause, audio: np.ndarray) -> None:
        if self.failed:
            return
        if self.model is None:
            try:
                self.model = self.loader()
            except Exception as e:  # noqa: BLE001 - shadow mode never affects the answer
                self.failed = True
                self._note("load", e)
                return
        try:
            started = time.perf_counter()
            pause.p = float(self.model.complete(audio))
            pause.ms = (time.perf_counter() - started) * 1000
        except Exception as e:  # noqa: BLE001
            self._note("run", e)

    def write(self, pause: Pause, length_ms: int, resumed: bool) -> None:
        if pause.p is None:
            return
        self._append({"answer": pause.answer, "p": round(pause.p, 4), "infer_ms": round(pause.ms, 1),
                      "pause_ms": length_ms, "resumed": resumed})

    def _note(self, stage: str, e: Exception) -> None:
        """Once per stage and kind of error, so an empty log can be explained."""
        what = f"{stage}: {e.__class__.__name__}: {str(e)[:200]}"
        key = f"{stage}: {e.__class__.__name__}"
        if key not in self.noted:
            self.noted.add(key)
            print(f"[questioner] Smart Turn (log only) failed, {what}", file=sys.stderr, flush=True)
            self._append({"error": what})

    def _append(self, row: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), **row}) + "\n")

    def _loop(self) -> None:
        while True:
            job = self.jobs.get()
            try:
                job()
            except Exception:  # noqa: BLE001 - e.g. the log can't be written
                pass
            finally:
                self.jobs.task_done()


class PauseWatch:
    """One answer's pauses. Times are the segmenter's, in ms of audio. Called from the microphone thread
    (and `ended` when the answer is finished), never at the same time."""

    def __init__(self, log: ShadowLog, answer: str):
        self.log = log
        self.answer = answer
        self.pending: Pause | None = None
        self.resumed_at: int | None = None
        self.resumed_ms = 0

    def pause(self, audio: np.ndarray, quiet_from_ms: int) -> None:
        """You've gone quiet; `audio` is the end of the answer so far."""
        if self.pending is not None:  # only a click since the last pause: it's still the same pause
            self.resumed_at, self.resumed_ms = None, 0
            return
        pause = self.pending = Pause(self.answer, quiet_from_ms)
        self.log.submit(lambda: self.log.run_model(pause, audio))

    def speech(self, start_ms: int, frames: int) -> None:
        if self.pending is None:
            return
        if self.resumed_at is None:
            self.resumed_at = start_ms
        self.resumed_ms += frames * FRAME_MS
        if self.resumed_ms >= MIN_SPEECH_MS:
            self._resolve(self.resumed_at, resumed=True)

    def ended(self, now_ms: int) -> None:
        if self.pending is not None:
            self._resolve(now_ms, resumed=False)

    def _resolve(self, until_ms: int, *, resumed: bool) -> None:
        pause, self.pending = self.pending, None
        self.resumed_at, self.resumed_ms = None, 0
        length = until_ms - pause.quiet_from_ms
        self.log.submit(lambda: self.log.write(pause, length, resumed))

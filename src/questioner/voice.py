"""Your answers, spoken: microphone capture in the backend and local speech recognition (faster-whisper).

Why the backend: MyHub's module browser denies permission requests, so a page can't use the microphone.
Recording here works the same standalone and in the hub, and audio never leaves the machine.

How it stays quick: while you speak, `Segmenter` cuts the audio into phrases at natural pauses (an
energy-based voice detector with an adaptive noise floor) and each phrase is transcribed on a worker
thread as soon as it ends. And as soon as you go quiet for PROVISIONAL_MS, the phrase so far is
transcribed provisionally: if you then press Space (or the pause becomes a phrase break) and you
haven't spoken since, that result is used as is, so there's usually nothing left to do when you finish. Measured on the user's laptop (i5-1335U, int8): small.en takes ~2 s per
phrase (any length up to 30 s), base.en ~0.8 s.

A Smart Turn model also watches the pauses (turn.py), in shadow mode: it only writes a log, and doesn't
change when your answer ends.

Pieces, each testable on its own:
- `Segmenter`: pure logic over 16 kHz float samples: levels, speech/silence, phrases, auto-end.
- `Transcriber`: loads the Whisper model lazily (downloaded once to models_dir()) and transcribes.
- `Recording`: one answer: a Segmenter, the phrases' transcripts in order, timings.
- `Voice`: the service the API uses: one recording at a time, the microphone stream, the model.
- `Polisher`: re-checks each finished answer with a bigger model (large-v3-turbo by default: much better
  with accents), in chunks of whole phrases up to CHUNK_MS, each primed with your words and what came
  before. It also reports the words the model was unsure of (for the Claude clean-up in fixes.py).
- `AudioStore`: each answer's audio as a 16 kHz WAV on this PC, until the report is written (or for good
  if you choose to keep recordings), so answers can be re-checked again later and played back.

The speaker isn't echo-cancelled, so the UI opens the microphone only when Claude has finished speaking.
"""

from __future__ import annotations

import os
import queue
import re
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .turn import PauseWatch, ShadowLog

SAMPLE_RATE = 16_000
FRAME = 480  # 30 ms
FRAME_MS = 30
PAUSE_MS = 700  # a pause this long ends a phrase
PROVISIONAL_MS = 450  # a pause this long starts transcribing the phrase so far, in case you've finished
PRE_ROLL_MS = 300  # audio kept before speech starts
MAX_PHRASE_MS = 20_000
MIN_SPEECH_MS = 240  # shorter bursts are clicks, not words
AUTO_END_SECONDS = 15
TAIL_FRAMES = 8_000 // FRAME_MS + 1  # the end of the answer, for the end-of-turn model (8 s)
MODELS = [("base.en", "Fast (base.en, ~145 MB)"), ("small.en", "Accurate (small.en, ~480 MB, ~2 s slower)"),
          ("tiny.en", "Fastest (tiny.en, ~75 MB)")]
# The re-check runs after each answer (and while Claude talks), so it can afford a much bigger model.
RECHECK_MODELS = [("large-v3-turbo", "Best, also with accents (large-v3-turbo, ~1.6 GB)"),
                  ("medium.en", "Good (medium.en, ~1.5 GB)"),
                  ("small.en", "Quicker (small.en, ~480 MB)")]
MODEL_NAMES = {m for m, _ in MODELS} | {m for m, _ in RECHECK_MODELS}
DEFAULT_MODEL = "base.en"  # live
POLISH_MODEL = "large-v3-turbo"  # the after-the-turn re-check (setting recheck_model)
CHUNK_MS = 25_000  # the re-check transcribes whole phrases together, up to this long (Whisper's window is 30 s)
GAP = 0.25  # seconds of silence put between phrases joined for the re-check
DOUBT_BELOW = 0.45  # a word the model gives less probability than this is "unsure"
# Whisper's well-known inventions on near-silence.
HALLUCINATIONS = re.compile(r"^\W*(thank you( for watching)?|thanks for watching|you|bye|\.+)\W*$", re.I)


def models_dir() -> Path:
    """Where Whisper models are kept: outside the data folder (they're big and re-downloadable)."""
    env = os.environ.get("QUESTIONER_MODELS_DIR")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".cache")
    return Path(base) / "Questioner" / "models"


# -- segmentation -----------------------------------------------------------------------------
@dataclass
class Phrase:
    audio: np.ndarray
    start_ms: int
    end_ms: int
    provisional: bool = False  # a snapshot taken at a short pause; the phrase may still go on
    same_as_provisional: bool = False  # no speech since the last snapshot: its transcript still holds


class Segmenter:
    """Cuts a stream of 16 kHz mono float samples into phrases at pauses.

    on_phrase(phrase) gets final phrases and provisional snapshots; returning False for a snapshot
    declines it (it then can't stand in for the final phrase).

    Speech = a frame's RMS above max(3 x noise floor, MIN_RMS); the floor adapts to steady background
    noise. Speech starts after 2 loud frames in a row and ends after PAUSE_MS of quiet. Very long
    phrases are cut at their quietest recent frame, so Whisper never gets more than its 30 s window.

    `watch` (turn.PauseWatch) is told about pauses, with the last 8 s heard, and about speech. It only
    observes: nothing it does or raises changes the segmentation.
    """

    MIN_RMS = 0.006  # about -44 dBFS

    def __init__(self, on_phrase: Callable[[Phrase], bool | None], *, pause_ms: int = PAUSE_MS,
                 max_phrase_ms: int = MAX_PHRASE_MS, provisional_ms: int = PROVISIONAL_MS,
                 watch: PauseWatch | None = None):
        self.on_phrase = on_phrase
        self.watch = watch
        self.tail: deque[np.ndarray] = deque(maxlen=TAIL_FRAMES)  # every frame, speech or not
        self.prov_frames = provisional_ms // FRAME_MS
        self.prov_start: int | None = None  # phrase start (frame) of the latest snapshot
        self.loud_since_prov = False
        self.pause_frames = pause_ms // FRAME_MS
        self.max_frames = max_phrase_ms // FRAME_MS
        self.pre_frames = PRE_ROLL_MS // FRAME_MS
        self.rest = np.zeros(0, dtype=np.float32)
        self.frames: list[np.ndarray] = []  # current phrase (with pre-roll)
        self.loud: list[bool] = []
        self.rms_hist: list[float] = []
        self.pre: list[np.ndarray] = []
        self.floor: float | None = None
        self.in_speech = False
        self.run_loud = 0
        self.run_quiet = 0
        self.n = 0  # frames seen
        self.phrase_start = 0
        self.first_speech_ms: int | None = None
        self.last_speech_ms: int | None = None
        self.speech_ms = 0
        self.level = 0.0  # 0..1, smoothed, for the UI meter

    @property
    def elapsed_ms(self) -> int:
        return self.n * FRAME_MS

    @property
    def silence_ms(self) -> int:
        """Quiet time since the last speech (or since the start, if nothing was said yet)."""
        return self.elapsed_ms - (self.last_speech_ms if self.last_speech_ms is not None else 0)

    def feed(self, samples: np.ndarray) -> None:
        data = np.concatenate([self.rest, samples.astype(np.float32, copy=False)])
        whole = len(data) // FRAME * FRAME
        for i in range(0, whole, FRAME):
            self._frame(data[i:i + FRAME])
        self.rest = data[whole:]

    def _frame(self, f: np.ndarray) -> None:
        self.n += 1
        if self.watch is not None:
            self.tail.append(f)
        rms = float(np.sqrt(np.mean(f * f)) + 1e-9)
        if self.floor is None:
            self.floor = min(rms, 0.02)
        threshold = max(self.floor * 3.0, self.MIN_RMS)
        loud = rms > threshold
        if not loud:  # adapt to the room: quickly down, slowly up
            self.floor = rms if rms < self.floor else self.floor * 0.98 + rms * 0.02
        db = 20 * np.log10(rms)
        self.level = 0.6 * self.level + 0.4 * float(np.clip((db + 60) / 50, 0, 1))
        self.run_loud = self.run_loud + 1 if loud else 0
        self.run_quiet = 0 if loud else self.run_quiet + 1

        if not self.in_speech:
            self.pre.append(f)
            del self.pre[:-max(self.pre_frames, 2)]
            if self.run_loud >= 2:
                self.in_speech = True
                self.frames = list(self.pre)
                self.loud = [False] * (len(self.frames) - 2) + [True, True]
                self.rms_hist = [0.0] * len(self.frames)
                self.phrase_start = self.n - len(self.frames)
                self.pre = []
                self._spoke(2)
            return
        self.frames.append(f)
        self.loud.append(loud)
        self.rms_hist.append(rms)
        if loud:
            self._spoke(1)
            self.loud_since_prov = True
        if self.run_quiet == self.prov_frames and self.watch is not None:
            self._watch_pause()
        if self.run_quiet == self.prov_frames and self.run_quiet < self.pause_frames:
            self._snapshot()
        if self.run_quiet >= self.pause_frames:
            self._emit(len(self.frames) - self.run_quiet + 6)  # keep ~180 ms of the pause
            self.in_speech = False
        elif len(self.frames) >= self.max_frames:
            tail = self.rms_hist[-50:]
            cut = len(self.frames) - len(tail) + int(np.argmin(tail)) + 1
            self._emit(cut, keep_rest=True)

    def _snapshot(self) -> None:
        loud = self.loud[: len(self.frames)]
        if sum(loud) * FRAME_MS < MIN_SPEECH_MS:
            return
        upto = len(self.frames) - self.run_quiet + 6
        taken = self.on_phrase(Phrase(np.concatenate(self.frames[:upto]), self.phrase_start * FRAME_MS,
                                      (self.phrase_start + upto) * FRAME_MS, provisional=True))
        if taken is not False:  # a skipped snapshot must not vouch for the phrase later
            self.prov_start, self.loud_since_prov = self.phrase_start, False

    def _watch_pause(self) -> None:
        if self.speech_ms < MIN_SPEECH_MS:
            return
        try:  # like a snapshot, keep ~180 ms of the pause
            audio = np.concatenate(list(self.tail)[:len(self.tail) - max(0, self.run_quiet - 6)])
            self.watch.pause(audio, self.last_speech_ms)
        except Exception:  # noqa: BLE001 - log only: never breaks the recording
            self.watch = None

    def _spoke(self, frames: int) -> None:
        now = self.elapsed_ms
        if self.first_speech_ms is None:
            self.first_speech_ms = now - frames * FRAME_MS
        self.last_speech_ms = now
        self.speech_ms += frames * FRAME_MS
        if self.watch is not None:
            try:
                self.watch.speech(now - frames * FRAME_MS, frames)
            except Exception:  # noqa: BLE001
                self.watch = None

    def _emit(self, upto: int, *, keep_rest: bool = False) -> None:
        upto = max(1, min(upto, len(self.frames)))
        chunk, loud = self.frames[:upto], self.loud[:upto]
        start = self.phrase_start
        same = not keep_rest and self.prov_start == start and not self.loud_since_prov
        self.prov_start = None
        if keep_rest:
            self.frames, self.loud, self.rms_hist = self.frames[upto:], self.loud[upto:], self.rms_hist[upto:]
            self.phrase_start += upto
        else:
            self.frames, self.loud, self.rms_hist = [], [], []
        if sum(loud) * FRAME_MS >= MIN_SPEECH_MS:
            self.on_phrase(Phrase(np.concatenate(chunk), start * FRAME_MS, (start + upto) * FRAME_MS,
                                  same_as_provisional=same))

    def flush(self) -> None:
        """The answer ended: send what's left of the current phrase."""
        if self.in_speech and self.frames:
            end = len(self.frames) - max(0, self.run_quiet - 6)
            self._emit(end)
        self.in_speech = False
        if self.watch is not None:
            try:
                self.watch.ended(self.elapsed_ms)
            except Exception:  # noqa: BLE001
                pass
            self.watch = None


# -- recognition ------------------------------------------------------------------------------
class Transcriber:
    """faster-whisper on the CPU (int8), loaded on first use. Thread-safe; one transcription at a time."""

    def __init__(self, model: str = DEFAULT_MODEL):
        self.model_name = model if model in MODEL_NAMES else DEFAULT_MODEL
        self.fallback = DEFAULT_MODEL
        self.model: Any = None
        self.status = "idle"  # idle | loading | ready | error
        self.error = ""
        self.lock = threading.Lock()
        self.load_lock = threading.Lock()

    def set_model(self, name: str) -> None:
        name = name if name in MODEL_NAMES else self.fallback
        if name != self.model_name:
            with self.load_lock:
                self.model_name, self.model, self.status, self.error = name, None, "idle", ""

    def load(self) -> bool:
        with self.load_lock:
            if self.model is not None:
                return True
            self.status, self.error = "loading", ""
            try:
                os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                from faster_whisper import WhisperModel

                root = models_dir()
                root.mkdir(parents=True, exist_ok=True)
                self.model = WhisperModel(self.model_name, device="cpu", compute_type="int8", download_root=str(root),
                                          cpu_threads=max(2, (os.cpu_count() or 4) // 2))
                self.status = "ready"
                return True
            except Exception as e:  # noqa: BLE001 - shown to the user
                self.status, self.error = "error", f"Couldn't load speech recognition ({e.__class__.__name__}: {str(e)[:200]})"
                return False

    def load_in_background(self) -> None:
        if self.model is None and self.status != "loading":
            threading.Thread(target=self.load, daemon=True, name="questioner-whisper").start()

    def transcribe(self, audio: np.ndarray, prompt: str = "") -> str:
        return self.transcribe_words(audio, prompt, words=False)[0]

    def transcribe_words(self, audio: np.ndarray, prompt: str = "", *, words: bool = True) -> tuple[str, list[str]]:
        """The text, and (with words=True) the words the model was unsure of, in order."""
        if not self.load():
            raise RuntimeError(self.error)
        with self.lock:
            segments, _ = self.model.transcribe(
                audio, language="en", beam_size=1 if self.model_name in ("base.en", "tiny.en") else 5,
                initial_prompt=prompt or None, condition_on_previous_text=False, vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500}, word_timestamps=words)
            out: list[str] = []
            doubts: list[str] = []
            for s in segments:
                text = s.text.strip()
                if not text or (s.no_speech_prob > 0.6 and s.avg_logprob < -1.0) or HALLUCINATIONS.match(text):
                    continue
                out.append(text)
                for w in (s.words or []) if words else []:
                    word = w.word.strip(" .,!?;:\"'")
                    if word and w.probability < DOUBT_BELOW:
                        doubts.append(word)
        return " ".join(out).strip(), doubts


def own_words(text: str, limit: int = 40) -> list[str]:
    """Your words list (Settings → My words): one per line or comma-separated, in your order."""
    out: list[str] = []
    for w in re.split(r"[,\n;]+", text or ""):
        w = " ".join(w.split())[:60]
        if w and w.lower() not in (x.lower() for x in out):
            out.append(w)
    return out[:limit]


def vocabulary(setup: str, *texts: str, limit: int = 60, own: str = "") -> str:
    """Words worth priming Whisper with: your own words first (names, jargon it mishears), then technical
    and proper-noun-like tokens (FastAPI, SQLite, Monzo...) so it spells them the way you mean. Names in your
    setup count from their first mention; in resources a plain capitalised word needs two (sentence starts
    are capitalised too)."""
    mine = own_words(own)
    seen: dict[str, int] = {}
    for weight, t in [(2, setup), *((1, x) for x in texts)]:
        for w in re.findall(r"[A-Za-z][A-Za-z0-9+#.\-]*[A-Za-z0-9+#]", t or ""):
            techy = bool(re.search(r"[a-z][A-Z]|[A-Z]{2,}|\d|[+#]", w))
            proper = w[0].isupper() and w[1:].islower() and len(w) > 3
            if techy or proper:
                seen[w] = seen.get(w, 0) + (3 if techy else weight)
    lower = {m.lower() for m in mine}
    words = [w for w, n in sorted(seen.items(), key=lambda kv: -kv[1]) if n >= 2 and w.lower() not in lower]
    return ", ".join((mine + words)[:max(limit, len(mine))])


# -- one answer -------------------------------------------------------------------------------
@dataclass
class PhraseText:
    start_ms: int
    end_ms: int
    text: str = ""
    done: bool = False
    error: str = ""


@dataclass
class Recording:
    session_id: int
    transcriber: Transcriber
    vocab: str = ""
    auto_end_seconds: int = AUTO_END_SECONDS  # 0 = silence never ends the answer
    limit_ms: int = 0  # nothing after this is recorded (one-way mode); 0 = no limit
    shadow: ShadowLog | None = None  # end-of-turn model, log only (turn.py)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    phrases: list[PhraseText] = field(default_factory=list)
    stopped: bool = False

    def __post_init__(self) -> None:
        self.prov: PhraseText | None = None
        self.busy = False
        self.audio: list[np.ndarray] = []  # every final phrase, kept (in memory only) for the re-check
        self.reused = 0  # phrases whose provisional transcript was kept (for tests and tuning)
        # Where silence never ends the answer (one-way mode), there's no end of turn to judge.
        watch = self.shadow.watch(self.id) if self.shadow and self.auto_end_seconds > 0 else None
        self.segmenter = Segmenter(self._phrase, watch=watch)
        self.room = self.limit_ms * SAMPLE_RATE // 1000 if self.limit_ms else None  # samples still allowed
        self.work: queue.Queue[tuple[PhraseText, np.ndarray] | None] = queue.Queue()
        self.lock = threading.Lock()
        self.worker = threading.Thread(target=self._transcribe_loop, daemon=True, name=f"questioner-stt-{self.id}")
        self.worker.start()

    def feed(self, samples: np.ndarray) -> None:
        if not self.stopped:
            with self.lock:
                if self.room is not None:
                    samples = samples[:self.room]
                    self.room -= len(samples)
                self.segmenter.feed(samples)

    @property
    def limit_reached(self) -> bool:
        return self.room == 0

    def _phrase(self, p: Phrase) -> bool:
        if p.provisional:
            if self.busy or not self.work.empty():
                return False  # a guess is only worth it when it costs nothing
            self.prov = PhraseText(p.start_ms, p.end_ms)
            self.work.put((self.prov, p.audio))
            return True
        self.audio.append(p.audio)
        prov, self.prov = self.prov, None
        if p.same_as_provisional and prov is not None and prov.start_ms == p.start_ms:
            self.phrases.append(prov)  # already transcribed (or being transcribed): no second pass
            self.reused += 1
            return True
        pt = PhraseText(p.start_ms, p.end_ms)
        self.phrases.append(pt)
        self.work.put((pt, p.audio))
        return True

    def _prompt(self) -> str:
        said = " ".join(p.text for p in self.phrases if p.done and p.text)[-400:]
        return (f"Glossary: {self.vocab}. " if self.vocab else "") + said

    def _transcribe_loop(self) -> None:
        while True:
            item = self.work.get()
            if item is None:
                return
            pt, audio = item
            if pt is not self.prov and not any(x is pt for x in self.phrases):
                continue  # a snapshot overtaken by more speech
            self.busy = True
            try:
                pt.text = self.transcriber.transcribe(audio, self._prompt())
            except Exception as e:  # noqa: BLE001
                pt.error = str(e)[:300]
            finally:
                self.busy = False
            pt.done = True

    @property
    def auto_end(self) -> bool:
        s = self.segmenter
        return (self.auto_end_seconds > 0 and s.first_speech_ms is not None and not s.in_speech
                and s.silence_ms >= self.auto_end_seconds * 1000)

    def text(self) -> str:
        return " ".join(p.text for p in self.phrases if p.text).strip()

    def snapshot(self) -> dict[str, Any]:
        s = self.segmenter
        return {"id": self.id, "session_id": self.session_id, "level": round(s.level, 3), "speaking": s.in_speech,
                "elapsed_ms": s.elapsed_ms, "silence_ms": s.silence_ms, "has_speech": s.first_speech_ms is not None,
                "auto_end": self.auto_end, "auto_end_ms": self.auto_end_seconds * 1000,
                "limit_ms": self.limit_ms, "limit_reached": self.limit_reached,
                "pending": sum(1 for p in self.phrases if not p.done) + (1 if s.in_speech else 0),
                "provisional": self.prov.text if self.prov and self.prov.done else "",
                "text": self.text(), "errors": [p.error for p in self.phrases if p.error][-1:],
                "model_status": self.transcriber.status, "model_error": self.transcriber.error}

    def finish(self, timeout: float = 60.0) -> dict[str, Any]:
        """Stop listening, transcribe what's left, and return the answer."""
        with self.lock:
            self.stopped = True
            self.segmenter.flush()
        self.work.put(None)
        self.worker.join(timeout)
        s = self.segmenter
        first, last = s.first_speech_ms, s.last_speech_ms
        errors = [p.error for p in self.phrases if p.error]
        return {"id": self.id, "text": self.text(),
                "audio_ms": (last - first) if first is not None and last is not None else 0,
                "lead_ms": first, "error": errors[-1] if errors and not self.text() else ""}

    def discard(self) -> None:
        self.stopped = True
        self.work.put(None)


# -- the after-the-turn re-check --------------------------------------------------------------
@dataclass
class Heard:
    """What the re-check heard: the text, the words it was unsure of, and which model heard it."""
    text: str
    doubts: list[str]
    model: str


def chunks(phrases: list[np.ndarray], limit_ms: int = CHUNK_MS) -> list[np.ndarray]:
    """Whole phrases joined (with a short gap) into pieces up to limit_ms, so the model hears sentences in
    context rather than one pause-to-pause fragment at a time. A phrase is never split."""
    gap = np.zeros(int(SAMPLE_RATE * GAP), dtype=np.float32)
    out: list[np.ndarray] = []
    cur: list[np.ndarray] = []
    size = 0
    for p in phrases:
        if cur and (size + len(p)) * 1000 / SAMPLE_RATE > limit_ms:
            out.append(np.concatenate(cur))
            cur, size = [], 0
        if cur:
            cur.append(gap)
            size += len(gap)
        cur.append(p.astype(np.float32, copy=False))
        size += len(p)
    if cur:
        out.append(np.concatenate(cur))
    return out


def hear(transcriber: Transcriber, phrases: list[np.ndarray], vocab: str) -> Heard | None:
    """Re-transcribe one answer's phrases in chunks, each primed with the glossary and what came before."""
    said: list[str] = []
    doubts: list[str] = []
    for audio in chunks(phrases):
        prompt = (f"Glossary: {vocab}. " if vocab else "") + " ".join(said)[-300:]
        text, unsure = transcriber.transcribe_words(audio, prompt)
        if text:
            said.append(text)
            doubts += unsure
    if not said:
        return None
    return Heard(" ".join(said), doubts[:80], transcriber.model_name)


class Polisher:
    """Re-transcribes finished answers with the accurate model, one at a time, in the background.

    `submit(session_id, phrases, vocab, on_done)`: on_done(Heard) gets the new transcript (not called
    if it comes out empty). `wait(session_id)` blocks until that session's re-checks are done (the
    report calls it, so it reads the accurate text)."""

    def __init__(self, transcriber: Transcriber | None = None):
        self.transcriber = transcriber or Transcriber(POLISH_MODEL)
        self.transcriber.fallback = POLISH_MODEL
        self.jobs: queue.Queue[tuple[int, list[np.ndarray], str, Callable[[Heard], None]]] = queue.Queue()
        self.pending: dict[int, int] = {}
        self.cond = threading.Condition()
        self.thread: threading.Thread | None = None

    def submit(self, session_id: int, phrases: list[np.ndarray], vocab: str, on_done: Callable[[Heard], None]) -> None:
        if not phrases:
            return
        with self.cond:
            self.pending[session_id] = self.pending.get(session_id, 0) + 1
            if self.thread is None:
                self.thread = threading.Thread(target=self._loop, daemon=True, name="questioner-polish")
                self.thread.start()
        self.jobs.put((session_id, phrases, vocab, on_done))

    def _loop(self) -> None:
        while True:
            sid, phrases, vocab, on_done = self.jobs.get()
            try:
                heard = hear(self.transcriber, phrases, vocab)
                if heard:
                    on_done(heard)
            except Exception:  # noqa: BLE001 - the live transcript stands
                pass
            finally:
                with self.cond:
                    self.pending[sid] -= 1
                    self.cond.notify_all()

    def busy(self, session_id: int) -> bool:
        return self.pending.get(session_id, 0) > 0

    def wait(self, session_id: int, timeout: float = 600.0) -> bool:
        with self.cond:
            return self.cond.wait_for(lambda: self.pending.get(session_id, 0) == 0, timeout)


# -- keeping answers' audio (on this PC only) -------------------------------------------------
class AudioStore:
    """One WAV (16 kHz mono, 16-bit) per spoken answer: <folder>/<session id>/<turn id>.wav. The phrases
    are stored joined with a short gap (the long silences between them aren't kept)."""

    def __init__(self, folder: Path):
        self.folder = folder

    def path(self, session_id: int, turn_id: int) -> Path:
        return self.folder / str(int(session_id)) / f"{int(turn_id)}.wav"

    def save(self, session_id: int, turn_id: int, phrases: list[np.ndarray]) -> Path | None:
        import wave

        if not phrases:
            return None
        gap = np.zeros(int(SAMPLE_RATE * GAP), dtype=np.float32)
        parts: list[np.ndarray] = []
        for p in phrases:
            parts += [p.astype(np.float32, copy=False), gap]
        audio = np.clip(np.concatenate(parts[:-1]), -1.0, 1.0)
        path = self.path(session_id, turn_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes((audio * 32767).astype("<i2").tobytes())
        os.replace(tmp, path)
        return path

    def load(self, session_id: int, turn_id: int) -> list[np.ndarray] | None:
        """The stored answer, split back into its phrases at the gaps (so a re-check chunks it the same way)."""
        import wave

        path = self.path(session_id, turn_id)
        if not path.is_file():
            return None
        with wave.open(str(path), "rb") as w:
            audio = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32767
        return split_at_gaps(audio)

    def has(self, session_id: int, turn_id: int) -> bool:
        return self.path(session_id, turn_id).is_file()

    def turn_ids(self, session_id: int) -> set[int]:
        d = self.folder / str(int(session_id))
        return {int(p.stem) for p in d.glob("*.wav") if p.stem.isdigit()} if d.is_dir() else set()

    def bytes(self, session_id: int, turn_id: int) -> bytes | None:
        path = self.path(session_id, turn_id)
        return path.read_bytes() if path.is_file() else None

    def delete_session(self, session_id: int) -> None:
        import shutil

        d = self.folder / str(int(session_id))
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)

    def sessions(self) -> list[int]:
        return [int(p.name) for p in self.folder.iterdir() if p.is_dir() and p.name.isdigit()] if self.folder.is_dir() else []


def split_at_gaps(audio: np.ndarray) -> list[np.ndarray]:
    """Undo AudioStore.save's joining: cut at runs of exact silence at least GAP long."""
    n = int(SAMPLE_RATE * GAP)
    zero = audio == 0
    out: list[np.ndarray] = []
    start = i = 0
    while i < len(audio):
        if zero[i]:
            j = i
            while j < len(audio) and zero[j]:
                j += 1
            if j - i >= n:
                if i > start:
                    out.append(audio[start:i])
                start = j
            i = j
        else:
            i += 1
    if start < len(audio):
        out.append(audio[start:])
    return [p for p in out if len(p)]


# -- the microphone ---------------------------------------------------------------------------
def to_16k(block: np.ndarray, rate: int) -> np.ndarray:
    """Mono float32 at 16 kHz. Integer ratios average-pool (a cheap low-pass), others interpolate."""
    x = block.mean(axis=1) if block.ndim == 2 else block
    x = x.astype(np.float32, copy=False)
    if rate == SAMPLE_RATE:
        return x
    ratio = rate / SAMPLE_RATE
    if abs(ratio - round(ratio)) < 1e-6:
        k = int(round(ratio))
        n = len(x) // k * k
        return x[:n].reshape(-1, k).mean(axis=1)
    n_out = int(len(x) / ratio)
    return np.interp(np.linspace(0, len(x) - 1, n_out), np.arange(len(x)), x).astype(np.float32)


class MicStream:
    """sounddevice input at the device's own rate (WASAPI won't resample), converted to 16 kHz."""

    def __init__(self, device: int | None, on_audio: Callable[[np.ndarray], None]):
        import sounddevice as sd

        info = sd.query_devices(device if device is not None else sd.default.device[0], "input")
        self.rate = int(info["default_samplerate"])
        self.on_audio = on_audio
        self.blocks: queue.Queue[np.ndarray | None] = queue.Queue()
        self.stream = sd.InputStream(device=device, channels=1, samplerate=self.rate, dtype="float32",
                                     blocksize=int(self.rate * 0.03), callback=self._callback)
        self.feeder = threading.Thread(target=self._feed, daemon=True, name="questioner-mic")

    def _callback(self, indata, frames, time_info, status) -> None:  # noqa: ARG002 - PortAudio's signature
        self.blocks.put(indata.copy())  # no work in the audio thread

    def _feed(self) -> None:
        while True:
            b = self.blocks.get()
            if b is None:
                return
            self.on_audio(to_16k(b, self.rate))

    def start(self) -> None:
        self.feeder.start()
        self.stream.start()

    def close(self) -> None:
        try:
            self.stream.stop()
            self.stream.close()
        finally:
            self.blocks.put(None)


def input_devices() -> list[dict[str, Any]]:
    """Microphones from one host API: WASAPI on Windows (full, correctly encoded names; MME truncates
    them to 31 characters and mangles symbols), else the system's default host API."""
    try:
        import sounddevice as sd

        apis = sd.query_hostapis()
        pick = next((i for i, a in enumerate(apis) if a["name"] == "Windows WASAPI"), None)
        if pick is None:
            pick = sd.default.hostapi if isinstance(sd.default.hostapi, int) and sd.default.hostapi >= 0 else 0
        default = apis[pick].get("default_input_device", -1)
        out = []
        for i in apis[pick]["devices"]:
            d = sd.query_devices(i)
            if d["max_input_channels"] < 1 or "Stereo Mix" in d["name"]:
                continue
            out.append({"index": i, "name": d["name"].strip(), "default": i == default})
        return out
    except Exception:  # noqa: BLE001 - no audio stack: voice is unavailable
        return []


def find_device(name: str) -> int | None:
    """A saved device name back to an index (indices change when devices come and go). None = default."""
    if not name:
        return None
    for d in input_devices():
        if d["name"] == name:
            return d["index"]
    return None


# -- the service ------------------------------------------------------------------------------
class VoiceError(Exception):
    pass


class Voice:
    """One recording at a time. `mic_factory(device, on_audio)` makes the input stream (tests pass a fake)."""

    def __init__(self, *, transcriber: Transcriber | None = None, mic_factory=None, polisher: Polisher | None = None,
                 shadow: ShadowLog | None = None):
        self.shadow = shadow
        self.transcriber = transcriber or Transcriber()
        self.polisher = polisher or Polisher()
        self.mic_factory = mic_factory or (lambda device, on_audio: MicStream(device, on_audio))
        self.current: Recording | None = None
        self.finished: dict[str, Recording] = {}  # recent answers, until their turn is stored and re-checked
        self.mic: Any = None
        self.lock = threading.Lock()

    def available(self) -> tuple[bool, str]:
        try:
            import faster_whisper  # noqa: F401
            import sounddevice  # noqa: F401
        except Exception as e:  # noqa: BLE001
            return False, f"Speech packages aren't installed ({e.__class__.__name__})."
        return True, ""

    def prepare(self, model: str, *, recheck: bool = True) -> None:
        """Load the live model now (and the re-check model after it), so the first answer doesn't wait."""
        self.transcriber.set_model(model)
        polish = self.polisher.transcriber
        both = recheck and polish.model_name != self.transcriber.model_name

        def load() -> None:
            self.transcriber.load()
            if both:
                polish.load()

        if self.transcriber.model is None or (both and polish.model is None):
            threading.Thread(target=load, daemon=True, name="questioner-whisper").start()

    def start(self, session_id: int, *, model: str, device: str = "", vocab: str = "",
              auto_end_seconds: int = AUTO_END_SECONDS, limit_ms: int = 0) -> Recording:
        with self.lock:
            self._drop()
            self.transcriber.set_model(model)
            self.transcriber.load_in_background()
            rec = Recording(session_id, self.transcriber, vocab=vocab, auto_end_seconds=auto_end_seconds,
                            limit_ms=limit_ms, shadow=self.shadow)
            try:
                self.mic = self.mic_factory(find_device(device), rec.feed)
                self.mic.start()
            except Exception as e:  # noqa: BLE001 - PortAudio errors vary
                rec.discard()
                self.mic = None
                raise VoiceError(f"Couldn't open the microphone ({e.__class__.__name__}: {str(e)[:200]}).") from e
            self.current = rec
            return rec

    def get(self, rec_id: str) -> Recording:
        rec = self.current
        if not rec or rec.id != rec_id:
            raise VoiceError("That recording has ended.")
        return rec

    def stop(self, rec_id: str) -> dict[str, Any]:
        with self.lock:
            rec = self.get(rec_id)
            self._close_mic()
            self.current = None
        started = time.monotonic()
        out = rec.finish()
        out["finish_ms"] = round((time.monotonic() - started) * 1000)
        self.finished[rec.id] = rec
        for old in list(self.finished)[:-5]:
            del self.finished[old]
        return out

    def take(self, rec_id: str) -> Recording | None:
        """A finished answer (once): its phrases' audio and glossary, to store and re-check."""
        return self.finished.pop(rec_id, None)

    def polish(self, rec: Recording, on_done: Callable[[Heard], None]) -> bool:
        """Re-check a finished answer with the accurate model (skipped when it already used it)."""
        if rec.transcriber.model_name == self.polisher.transcriber.model_name:
            return False
        self.polisher.submit(rec.session_id, rec.audio, rec.vocab, on_done)
        return True

    def cancel(self, rec_id: str | None = None) -> None:
        with self.lock:
            if self.current and (rec_id is None or self.current.id == rec_id):
                self._drop()

    def _drop(self) -> None:
        self._close_mic()
        if self.current:
            self.current.discard()
            self.current = None

    def _close_mic(self) -> None:
        mic, self.mic = self.mic, None
        if mic is not None:
            try:
                mic.close()
            except Exception:  # noqa: BLE001 - closing must not fail the request
                pass

"""Claude's voice with Piper: natural-sounding speech synthesised on this PC (nothing leaves it).

An alternative to the browser's speech synthesis (Settings: "Voice engine"). Each voice is a ~63 MB
ONNX model downloaded once from the Piper voices repository (Hugging Face, rhasspy/piper-voices) into
the same folder as the Whisper models. The UI asks for one sentence at a time and plays the WAV with
the Web Audio API while the next one is made (measured: 0.3-0.45 s per sentence on this laptop).

One voice is kept loaded. `Piper(loader=..., downloader=...)` lets tests replace the model.
"""

from __future__ import annotations

import io
import threading
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import voice as stt

VOICES: list[tuple[str, str]] = [
    ("en_GB-alba-medium", "Alba · British (Scottish), female"),
    ("en_GB-jenny_dioco-medium", "Jenny · British, female"),
    ("en_GB-cori-medium", "Cori · British, female"),
    ("en_GB-alan-medium", "Alan · British, male"),
    ("en_GB-northern_english_male-medium", "Northern English, male"),
    ("en_US-lessac-medium", "Lessac · American, female"),
    ("en_US-amy-medium", "Amy · American, female"),
    ("en_US-ryan-medium", "Ryan · American, male"),
    ("en_US-joe-medium", "Joe · American, male"),
]
VOICE_IDS = {v for v, _ in VOICES}
DEFAULT_VOICE = "en_GB-alba-medium"
MAX_TEXT = 2000


class TtsError(Exception):
    pass


def voices_dir() -> Path:
    return stt.models_dir() / "piper"


def available() -> tuple[bool, str]:
    try:
        import piper_tts  # noqa: F401
    except ImportError:
        return False, "Piper isn't installed (uv sync)."
    return True, ""


def _download(voice_id: str, folder: Path) -> None:
    from piper_tts.download_voices import download_voice

    folder.mkdir(parents=True, exist_ok=True)
    download_voice(voice_id, folder)


THREADS = 4  # Whisper's background re-check often runs while Claude speaks: don't take every core


def _load(path: Path) -> Any:
    """PiperVoice.load, but with a bounded, non-spinning thread pool. With onnxruntime's default (a
    spinning thread per core) Piper and Whisper running at once slowed a sentence from 0.3 s to 10+ s."""
    import json

    import onnxruntime as ort
    from piper_tts import PiperVoice
    from piper_tts.config import PiperConfig
    from piper_tts.voice import ESPEAK_DATA_DIR

    config = PiperConfig.from_dict(json.loads(Path(f"{path}.json").read_text(encoding="utf-8")))
    so = ort.SessionOptions()
    so.intra_op_num_threads = THREADS
    so.inter_op_num_threads = 1
    so.add_session_config_entry("session.intra_op.allow_spinning", "0")
    session = ort.InferenceSession(str(path), sess_options=so, providers=["CPUExecutionProvider"])
    return PiperVoice(config=config, session=session, espeak_data_dir=Path(ESPEAK_DATA_DIR), download_dir=path.parent)


class Piper:
    def __init__(self, *, folder: Callable[[], Path] = voices_dir, loader=_load, downloader=_download):
        self.folder = folder
        self.loader = loader
        self.downloader = downloader
        self.lock = threading.Lock()        # synthesis and loading
        self.state_lock = threading.Lock()
        self.loaded_id = ""
        self.model: Any = None
        self.busy: dict[str, str] = {}      # voice id -> "downloading" | "loading"
        self.errors: dict[str, str] = {}

    def path(self, voice_id: str) -> Path:
        return self.folder() / f"{voice_id}.onnx"

    def downloaded(self, voice_id: str) -> bool:
        p = self.path(voice_id)
        return p.is_file() and p.with_suffix(".onnx.json").is_file()

    def status(self, voice_id: str) -> str:
        """missing | downloading | loading | ready (downloaded) | loaded | error"""
        with self.state_lock:
            if voice_id in self.busy:
                return self.busy[voice_id]
            if voice_id in self.errors:
                return "error"
        if voice_id == self.loaded_id and self.model is not None:
            return "loaded"
        return "ready" if self.downloaded(voice_id) else "missing"

    def info(self) -> list[dict[str, Any]]:
        return [{"id": v, "label": label, "status": self.status(v), "error": self.errors.get(v, "")} for v, label in VOICES]

    def _ensure(self, voice_id: str) -> Any:
        """Download (once) and load the voice. Call with self.lock held."""
        if voice_id not in VOICE_IDS:
            raise TtsError("Unknown voice.")
        if self.loaded_id == voice_id and self.model is not None:
            return self.model
        try:
            if not self.downloaded(voice_id):
                with self.state_lock:
                    self.busy[voice_id] = "downloading"
                self.downloader(voice_id, self.folder())
            with self.state_lock:
                self.busy[voice_id] = "loading"
            self.model, self.loaded_id = None, ""
            self.model = self.loader(self.path(voice_id))
            self.loaded_id = voice_id
            with self.state_lock:
                self.errors.pop(voice_id, None)
            return self.model
        except TtsError:
            raise
        except Exception as e:  # network, disk, a bad model file
            with self.state_lock:
                self.errors[voice_id] = f"Couldn't get the voice ({e.__class__.__name__}: {str(e)[:200]})."
            raise TtsError(self.errors[voice_id]) from e
        finally:
            with self.state_lock:
                self.busy.pop(voice_id, None)

    def prepare(self, voice_id: str) -> None:
        """Download and load in the background (Settings' "Get voice", or the start of a call)."""
        if voice_id not in VOICE_IDS:
            raise TtsError("Unknown voice.")
        with self.state_lock:
            self.errors.pop(voice_id, None)
            if voice_id in self.busy:
                return
            self.busy[voice_id] = "loading" if self.downloaded(voice_id) else "downloading"

        def run() -> None:
            with self.lock:
                try:
                    self._ensure(voice_id)
                except TtsError:
                    pass

        threading.Thread(target=run, daemon=True, name="questioner-piper").start()

    def synth(self, voice_id: str, text: str, rate: float = 1.0) -> bytes:
        """One sentence (or a few) as a 16-bit mono WAV."""
        text = " ".join(text.split())[:MAX_TEXT]
        if not text:
            raise TtsError("Nothing to say.")
        from_config = _config(rate)
        with self.lock:
            model = self._ensure(voice_id)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                model.synthesize_wav(text, w, syn_config=from_config)
        return buf.getvalue()


def _config(rate: float) -> Any:
    try:
        from piper_tts import SynthesisConfig
    except ImportError:  # tests without Piper
        return None
    return SynthesisConfig(length_scale=1 / max(0.7, min(1.4, rate)))

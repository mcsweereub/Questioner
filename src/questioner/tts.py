"""Claude's voice, synthesised on this PC (nothing leaves it). Two engines, picked in Settings:

- **Phonon** (Gradium's phonon-31m-en, Apache 2.0, Oct 2026): the default "natural" voice. A 65 MB model
  with a Rust runtime (the `ptts` wheel: no PyTorch, no espeak) and 15 British English voices. Ranked
  above Kokoro and Piper-class models in independent blind listening votes (Artificial Analysis Speech
  Arena). Model and voices are pinned to a revision and downloaded once into models_dir()/phonon.
- **Piper** (rhasspy/piper-voices, ~63 MB a voice): the older, flatter voices, kept as a fallback.

The UI asks for one sentence at a time and plays the WAV with the Web Audio API while the next one is
made, so speech starts as soon as the first sentence is ready (scripts/voice_bench.py measures it).

One voice per engine is kept loaded. Each engine takes `loader=` and `downloader=` so tests can replace
the model.
"""

from __future__ import annotations

import io
import json
import queue
import re
import threading
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from . import voice as stt

MAX_TEXT = 2000
THREADS = 4  # Whisper's background re-check often runs while Claude speaks: don't take every core


class TtsError(Exception):
    pass


def _clean(text: str) -> str:
    return " ".join(text.split())[:MAX_TEXT]


def _wav(pcm16: bytes, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm16)
    return buf.getvalue()


class Engine:
    """Download-once, keep-one-loaded bookkeeping shared by the engines. A subclass gives its voices,
    where they live, how to download and load one, and how to speak with a loaded model."""

    id = ""
    label = ""
    voices: list[tuple[str, str]] = []
    default = ""
    sample_rate = 22050

    def __init__(self, *, folder: Callable[[], Path], loader: Callable[..., Any], downloader: Callable[..., Any]):
        self.folder = folder
        self.loader = loader
        self.downloader = downloader
        self.lock = threading.Lock()        # synthesis and loading
        self.state_lock = threading.Lock()
        self.loaded_id = ""
        self.model: Any = None
        self.busy: dict[str, str] = {}      # voice id -> "downloading" | "loading"
        self.errors: dict[str, str] = {}

    # -- per engine ---------------------------------------------------------------------------
    def available(self) -> tuple[bool, str]:
        raise NotImplementedError

    def downloaded(self, voice_id: str) -> bool:
        raise NotImplementedError

    def _download(self, voice_id: str) -> None:
        raise NotImplementedError

    def _load(self, voice_id: str) -> Any:
        raise NotImplementedError

    def _pcm(self, model: Any, voice_id: str, text: str, rate: float) -> Iterator[bytes]:
        """16-bit mono PCM at self.sample_rate, in chunks as they're made. Called with self.lock held."""
        raise NotImplementedError

    # -- shared --------------------------------------------------------------------------------
    @property
    def voice_ids(self) -> set[str]:
        return {v for v, _ in self.voices}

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

    def info(self) -> dict[str, Any]:
        ok, why = self.available()
        return {"id": self.id, "label": self.label, "available": ok, "reason": why, "default": self.default,
                "folder": str(self.folder()),
                "voices": [{"id": v, "label": label, "status": self.status(v), "error": self.errors.get(v, "")}
                           for v, label in self.voices]}

    def _ensure(self, voice_id: str) -> Any:
        """Download (once) and load the voice. Call with self.lock held."""
        if voice_id not in self.voice_ids:
            raise TtsError("Unknown voice.")
        if self.loaded_id == voice_id and self.model is not None:
            return self.model
        try:
            if not self.downloaded(voice_id):
                with self.state_lock:
                    self.busy[voice_id] = "downloading"
                self._download(voice_id)
            with self.state_lock:
                self.busy[voice_id] = "loading"
            self.model = self._load(voice_id)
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

    def load_now(self, voice_id: str) -> None:
        with self.lock:
            self._ensure(voice_id)

    def prepare(self, voice_id: str) -> None:
        """Download and load in the background (Settings' "Get voice", or the start of a call)."""
        if voice_id not in self.voice_ids:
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

        threading.Thread(target=run, daemon=True, name=f"questioner-{self.id}").start()

    def stream(self, voice_id: str, text: str, rate: float = 1.0) -> Iterator[bytes]:
        """16-bit PCM chunks as they're made (used by the benchmark)."""
        text = self.prepare_text(_clean(text))
        if not text:
            raise TtsError("Nothing to say.")
        with self.lock:
            model = self._ensure(voice_id)
            yield from self._pcm(model, voice_id, text, rate)

    def live(self, voice_id: str, text: str, rate: float = 1.0) -> Iterator[bytes]:
        """PCM chunks for an HTTP response. Made on a worker thread into a queue, so a slow reader never
        holds the voice; closing the iterator (the client went away) stops it. Raises TtsError before
        any audio if the voice can't speak."""
        q: queue.Queue[bytes | BaseException | None] = queue.Queue()
        stop = threading.Event()

        def work() -> None:
            try:
                for chunk in self.stream(voice_id, text, rate):
                    if stop.is_set():
                        break
                    q.put(chunk)
            except BaseException as e:  # noqa: BLE001 - handed to the reader
                q.put(e)
            finally:
                q.put(None)

        threading.Thread(target=work, daemon=True, name=f"questioner-{self.id}-stream").start()
        first = q.get()
        if isinstance(first, BaseException):
            raise first if isinstance(first, TtsError) else TtsError(f"Couldn't speak ({first.__class__.__name__}).")

        def rest() -> Iterator[bytes]:
            try:
                item = first
                while item is not None and not isinstance(item, BaseException):
                    yield item
                    item = q.get()
            finally:
                stop.set()

        return rest()

    def synth(self, voice_id: str, text: str, rate: float = 1.0) -> bytes:
        """One sentence (or a few) as a 16-bit mono WAV."""
        return _wav(b"".join(self.stream(voice_id, text, rate)), self.sample_rate)

    def prepare_text(self, text: str) -> str:
        return text


# -- Piper ----------------------------------------------------------------------------------------
PIPER_VOICES: list[tuple[str, str]] = [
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
VOICES = PIPER_VOICES  # older name
DEFAULT_VOICE = "en_GB-alba-medium"


def voices_dir() -> Path:
    return stt.models_dir() / "piper"


def _piper_download(voice_id: str, folder: Path) -> None:
    from piper_tts.download_voices import download_voice

    folder.mkdir(parents=True, exist_ok=True)
    download_voice(voice_id, folder)


def _piper_load(path: Path) -> Any:
    """PiperVoice.load, but with a bounded, non-spinning thread pool. With onnxruntime's default (a
    spinning thread per core) Piper and Whisper running at once slowed a sentence from 0.3 s to 10+ s."""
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


def _piper_config(rate: float) -> Any:
    try:
        from piper_tts import SynthesisConfig
    except ImportError:  # tests without Piper
        return None
    return SynthesisConfig(length_scale=1 / max(0.7, min(1.4, rate)))


class Piper(Engine):
    id = "piper"
    label = "Piper (older, flatter)"
    voices = PIPER_VOICES
    default = DEFAULT_VOICE

    def __init__(self, *, folder: Callable[[], Path] = voices_dir, loader=_piper_load, downloader=_piper_download):
        super().__init__(folder=folder, loader=loader, downloader=downloader)

    def available(self) -> tuple[bool, str]:
        try:
            import piper_tts  # noqa: F401
        except ImportError:
            return False, "Piper isn't installed (uv sync)."
        return True, ""

    def path(self, voice_id: str) -> Path:
        return self.folder() / f"{voice_id}.onnx"

    def downloaded(self, voice_id: str) -> bool:
        p = self.path(voice_id)
        return p.is_file() and p.with_suffix(".onnx.json").is_file()

    def _download(self, voice_id: str) -> None:
        self.downloader(voice_id, self.folder())

    def _load(self, voice_id: str) -> Any:
        self.model, self.loaded_id = None, ""
        return self.loader(self.path(voice_id))

    def _pcm(self, model: Any, voice_id: str, text: str, rate: float) -> Iterator[bytes]:
        # Piper writes a whole WAV; read its frames back (and its rate: voices differ).
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            model.synthesize_wav(text, w, syn_config=_piper_config(rate))
        buf.seek(0)
        with wave.open(buf, "rb") as r:
            self.sample_rate = r.getframerate()
            yield r.readframes(r.getnframes())


# -- Phonon ---------------------------------------------------------------------------------------
PHONON_MODEL = ("gradium/phonon-31m-en", "92741c5b07d085ff840e26fea8ce43110b87852f")
PHONON_MODEL_FILES = ("config.json", "model.q8.gguf", "tokenizer.json")
PHONON_CATALOG = ("gradium/phonon-voices", "48cc4f312168a83651a71485b58640f09ad4bc36")
# The catalog's British English (en-gb) voices, then a few American ones. id -> (catalog file, label)
PHONON_FILES: dict[str, str] = {
    "Maeve": "6PWnV0Nq4wu7RVBT", "Imogen": "gDT1nz7Ie36ZhL-C", "Tilly": "4rdlkbxRv4m3UQTW",
    "Bryony": "gfP44RlHwr2kEwk7", "Pippa": "uem82D50GRv2Dwma", "Lottie": "m9MxpY6IUGXtWp76",
    "Freya": "GgfEkEJtxZR7gnpy", "Elodie-Rose": "y9bQqIDnyxwqK01t",
    "Edwin": "zUCxzrOrugTSis03", "Hugh": "YyKcxPG7iIgS3jsK", "Spencer": "JOW0vchyswkQUMDS",
    "Reuben": "CF0NgaMwHMMrHZn0", "Toby": "dME3IWyZBvmh1n1q", "Alfie": "X6NceqF285Gr04gb",
    "Teddy": "Zn7g6NxLqXlJb7Qi",
}
PHONON_VOICES: list[tuple[str, str]] = [
    ("Maeve", "Maeve · British, female, adult"),
    ("Imogen", "Imogen · British, female, adult, friendly"),
    ("Tilly", "Tilly · British, female, middle-aged, warm"),
    ("Bryony", "Bryony · British, female, middle-aged, relaxed"),
    ("Pippa", "Pippa · British, female, adult, upbeat"),
    ("Lottie", "Lottie · British, female, young adult"),
    ("Freya", "Freya · British, female, young"),
    ("Elodie-Rose", "Elodie-Rose · British, female, young"),
    ("Edwin", "Edwin · British, male, middle-aged, firm"),
    ("Hugh", "Hugh · British, male, middle-aged, soft"),
    ("Spencer", "Spencer · British, male, middle-aged, patient"),
    ("Reuben", "Reuben · British, male, middle-aged, upbeat"),
    ("Toby", "Toby · British, male, adult"),
    ("Alfie", "Alfie · British, male, young adult"),
    ("Teddy", "Teddy · British, male, young adult"),
]
PHONON_DEFAULT = "Maeve"


def phonon_dir() -> Path:
    return stt.models_dir() / "phonon"


def _phonon_download(kind: str, filename: str, folder: Path) -> None:
    """One pinned file from Hugging Face into folder (keeping the repo's sub-folders)."""
    import os

    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from huggingface_hub import hf_hub_download

    repo, revision = PHONON_MODEL if kind == "model" else PHONON_CATALOG
    folder.mkdir(parents=True, exist_ok=True)
    hf_hub_download(repo, filename, revision=revision, local_dir=folder)


def _phonon_load(model_dir: Path, catalog_dir: Path) -> Any:
    import ptts

    ptts.set_num_threads(THREADS)
    return ptts.TTS(str(model_dir), lang="en", quant="q8_0", voice_catalog=str(catalog_dir))


_POUNDS_PENCE = re.compile(r"£(\d[\d,]*)\.(\d\d)\b")
_PENCE = re.compile(r"\b(\d+)p\b")


def phonon_text(text: str) -> str:
    """Fix what Phonon's own normaliser says the American way ("5 pounds and 50 cents")."""
    text = _POUNDS_PENCE.sub(lambda m: f"{m[1]} pounds {m[2]}", text)
    return _PENCE.sub(lambda m: f"{m[1]} {'penny' if m[1] == '1' else 'pence'}", text)


def phonon_duration(rate: float) -> float:
    """Speech rate (0.7-1.4, 1 = normal) as Phonon's duration_delta condition (0 = normal, negative =
    faster). Measured on one sentence: -0.5 made it 0.74x as long, -0.2 0.86x, +0.2 1.1x, +0.5 1.18x."""
    rate = max(0.7, min(1.4, rate))
    return round(max(-0.6, min(0.6, 2 * (1 / rate - 1))), 2)


class Phonon(Engine):
    id = "phonon"
    label = "Phonon (natural)"
    voices = PHONON_VOICES
    default = PHONON_DEFAULT
    sample_rate = 24000

    def __init__(self, *, folder: Callable[[], Path] = phonon_dir, loader=_phonon_load, downloader=_phonon_download):
        super().__init__(folder=folder, loader=loader, downloader=downloader)
        self.duration = 0.0

    def available(self) -> tuple[bool, str]:
        try:
            import ptts  # noqa: F401
        except ImportError:
            return False, "Phonon isn't installed (uv sync)."
        return True, ""

    def model_dir(self) -> Path:
        return self.folder() / "phonon-31m-en"

    def catalog_dir(self) -> Path:
        return self.folder() / "voices"

    def voice_file(self, voice_id: str) -> str:
        return f"voices/{PHONON_FILES[voice_id]}.safetensors"

    def _model_downloaded(self) -> bool:
        return all((self.model_dir() / f).is_file() for f in PHONON_MODEL_FILES)

    def downloaded(self, voice_id: str) -> bool:
        return (voice_id in PHONON_FILES and self._model_downloaded()
                and (self.catalog_dir() / "voices.jsonl").is_file()
                and (self.catalog_dir() / self.voice_file(voice_id)).is_file())

    def _download(self, voice_id: str) -> None:
        for f in PHONON_MODEL_FILES:
            if not (self.model_dir() / f).is_file():
                self.downloader("model", f, self.model_dir())
        for f in ("voices.jsonl", self.voice_file(voice_id)):
            if not (self.catalog_dir() / f).is_file():
                self.downloader("voices", f, self.catalog_dir())

    def _load(self, voice_id: str) -> Any:
        # One model speaks with any voice: switching voice needs no reload.
        if self.model is None:
            self.model = self.loader(self.model_dir(), self.catalog_dir())
            self.duration = 0.0
        return self.model

    def prepare_text(self, text: str) -> str:
        return phonon_text(text)

    def _pcm(self, model: Any, voice_id: str, text: str, rate: float) -> Iterator[bytes]:
        import numpy as np

        duration = phonon_duration(rate)
        if duration != self.duration:
            model.set_conditions({"duration_delta": duration})
            self.duration = duration
        with model.stream(text, voice=voice_id) as audio:
            for chunk in audio:
                yield (np.clip(chunk, -1.0, 1.0) * 32767).astype("<i2").tobytes()


# -- engines --------------------------------------------------------------------------------------
ENGINES: dict[str, Callable[[], Engine]] = {"phonon": Phonon, "piper": Piper}


def engine(name: str) -> Engine:
    return ENGINES[name]()


def available() -> tuple[bool, str]:
    """Piper's availability (older name)."""
    return Piper().available()

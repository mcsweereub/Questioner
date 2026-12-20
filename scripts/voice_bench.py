"""Time Claude's voices on this PC: load time, time to first audio, speed and memory.

    uv run python scripts/voice_bench.py phonon --voice Maeve --threads 4
    uv run python scripts/voice_bench.py piper --voice en_GB-alba-medium --threads 4

Run each engine in its own process (as above) so the memory figures don't mix. Voices download to the
usual models folder (QUESTIONER_MODELS_DIR to put them elsewhere). Prints one JSON line.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import statistics
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from questioner import tts  # noqa: E402

SENTENCES = [
    "Thanks, that's a good start.",
    "Tell me about a time you disagreed with a colleague, and how you resolved it.",
    "What would you do differently if you ran that project again, knowing what you know now?",
    "In your last role, how did you decide which of the twelve requests to tackle first, and who did you involve?",
]


def peak_mb() -> float:
    """Peak working set of this process (Windows), else max RSS."""
    if sys.platform == "win32":
        class PMC(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong), ("peak", ctypes.c_size_t),
                        ("ws", ctypes.c_size_t)] + [(f"x{i}", ctypes.c_size_t) for i in range(6)]
        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        get = ctypes.windll.kernel32.K32GetProcessMemoryInfo
        get.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        get(ctypes.c_void_p(-1), ctypes.byref(c), c.cb)  # -1: this process
        return c.peak / 2**20
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def machine() -> dict:
    info = {"cpu": platform.processor(), "logical_cpus": os.cpu_count()}
    if sys.platform == "win32":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            info["cpu"] = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()

        class SPS(ctypes.Structure):
            _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("pct", ctypes.c_byte), ("saver", ctypes.c_byte),
                        ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
        s = SPS()
        ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))
        info["on_mains"] = s.ac == 1
    return info


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("engine", choices=["piper", "phonon"])
    ap.add_argument("--voice", default="")
    ap.add_argument("--threads", type=int, default=tts.THREADS)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--whisper-busy", action="store_true",
                    help="keep faster-whisper (base.en) transcribing meanwhile, as the answer re-check does mid-call")
    a = ap.parse_args()
    tts.THREADS = a.threads
    base_mb = peak_mb()
    stop = threading.Event()
    if a.whisper_busy:
        import numpy as np
        from faster_whisper import WhisperModel

        from questioner import voice

        whisper = WhisperModel("base.en", device="cpu", compute_type="int8", download_root=str(voice.models_dir()),
                               cpu_threads=max(2, (os.cpu_count() or 4) // 2))
        noise = (np.random.default_rng(0).standard_normal(16000 * 30) * 0.05).astype(np.float32)

        def busy() -> None:
            while not stop.is_set():
                list(whisper.transcribe(noise, language="en")[0])

        threading.Thread(target=busy, daemon=True).start()
        time.sleep(2)

    engine = tts.engine(a.engine)
    engine.available()  # imports the engine's runtime
    import numpy  # noqa: F401
    imported_mb = peak_mb()
    voice = a.voice or engine.default
    t = time.perf_counter()
    engine.load_now(voice)  # download (if needed) and load
    load_s = time.perf_counter() - t

    first, per_sentence, audio_s, synth_s = [], [], 0.0, 0.0
    for run in range(a.runs + 1):  # the first run warms up and isn't counted
        for text in SENTENCES:
            t = time.perf_counter()
            first_chunk = None
            samples = 0
            for chunk in engine.stream(voice, text):
                if first_chunk is None:
                    first_chunk = time.perf_counter() - t
                samples += len(chunk)
            took = time.perf_counter() - t
            if run:
                first.append(first_chunk or took)
                per_sentence.append(took)
                audio_s += samples / engine.sample_rate
                synth_s += took

    stop.set()
    print(json.dumps({
        **machine(), "engine": a.engine, "voice": voice, "threads": a.threads, "whisper_busy": a.whisper_busy,
        "load_s": round(load_s, 2),
        "first_audio_ms_median": round(statistics.median(first) * 1000),
        "first_audio_ms_max": round(max(first) * 1000),
        "sentence_s_median": round(statistics.median(per_sentence), 3),
        "sentence_s_max": round(max(per_sentence), 3),
        "real_time_factor": round(synth_s / audio_s, 3),
        "peak_mb": round(peak_mb()), "python_baseline_mb": round(base_mb), "after_imports_mb": round(imported_mb),
        "model_and_speaking_mb": round(peak_mb() - imported_mb),
    }))


if __name__ == "__main__":
    main()

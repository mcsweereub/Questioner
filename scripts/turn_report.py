"""What would a shorter silence timer have done? Reads the Smart Turn shadow log (turn.py).

    uv run python scripts/turn_report.py
    uv run python scripts/turn_report.py --wait 3 4 6 --threshold 0.5 0.8

The rule being tried: after `wait` seconds of silence, end the answer if the model gave at least `threshold`;
otherwise carry on as now.

- False cut: a pause where that would have ended the answer, but you then carried on speaking.
- Saved: how much sooner answers would have ended, counting only your real ends. If you pressed Space,
  only the time you actually waited past `wait` can be saved. An answer that would already have been cut
  early saves nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def read(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """(pauses, errors). A half-written or damaged line is skipped."""
    pauses, errors = [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            if "error" in row:
                errors.append(f"{row.get('at', '?')}  {row['error']}")
            else:
                pauses.append({"answer": str(row["answer"]), "p": float(row["p"]), "infer_ms": float(row["infer_ms"]),
                               "pause_ms": int(row["pause_ms"]), "resumed": bool(row["resumed"])})
        except (ValueError, KeyError, TypeError):
            continue
    return pauses, errors


def evaluate(pauses: list[dict[str, Any]], wait_s: float, threshold: float) -> dict[str, Any]:
    wait_ms = wait_s * 1000
    answers: dict[str, list[dict[str, Any]]] = {}
    for p in pauses:  # in the order they happened
        answers.setdefault(p["answer"], []).append(p)

    def fires(p: dict[str, Any]) -> bool:
        return p["p"] >= threshold and p["pause_ms"] >= wait_ms

    cut_early, shortened, saved_ms = 0, 0, 0.0
    for rows in answers.values():
        first = next((p for p in rows if fires(p)), None)
        if first is None:
            continue
        if first["resumed"]:
            cut_early += 1
        else:
            shortened += 1
            saved_ms += first["pause_ms"] - wait_ms
    ends = sum(1 for p in pauses if not p["resumed"])
    return {"false_cuts": sum(1 for p in pauses if fires(p) and p["resumed"]), "answers_cut": cut_early,
            "real_ends": ends, "shortened": shortened, "saved_s": saved_ms / 1000,
            "saved_per_end_s": saved_ms / 1000 / ends if ends else 0.0}


def summary(pauses: list[dict[str, Any]], waits: list[float], thresholds: list[float]) -> str:
    answers = len({p["answer"] for p in pauses})
    ms = sorted(p["infer_ms"] for p in pauses)
    out = [f"{answers} answers with pauses, {len(pauses)} pauses "
           f"({sum(p['resumed'] for p in pauses)} where you carried on). "
           f"Model time: median {ms[len(ms) // 2]:.0f} ms, slowest {ms[-1]:.0f} ms."]
    if answers < 20:
        out.append(f"Fewer than 20 answers so far: don't rely on these numbers yet ({answers}/20).")
    out += ["", "wait   threshold   false cuts   answers cut early   real ends shortened   saved per real end"]
    for w in waits:
        for t in thresholds:
            r = evaluate(pauses, w, t)
            shortened = f"{r['shortened']} of {r['real_ends']}"
            out.append(f"{w:>3g} s   {t:>9.2f}   {r['false_cuts']:>10}   {r['answers_cut']:>17}   "
                       f"{shortened:>19}   {r['saved_per_end_s']:>16.1f} s")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description="False cuts and time saved, from the Smart Turn shadow log.")
    ap.add_argument("--log", type=Path, help="default: turn_shadow.jsonl in Questioner's data folder")
    ap.add_argument("--wait", type=float, nargs="+", default=[2, 3, 4, 6, 8], help="seconds of silence")
    ap.add_argument("--threshold", type=float, nargs="+", default=[0.5, 0.7, 0.9], help="model probability")
    args = ap.parse_args()
    path = args.log
    if path is None:
        from questioner import settings, turn

        path = settings.data_dir() / turn.LOG_NAME
    if not path.is_file():
        sys.exit(f"No log yet at {path}. Answer some questions out loud first.")
    pauses, errors = read(path)
    if errors:
        print(f"{len(errors)} error(s) logged; the latest: {errors[-1]}\n")
    if not pauses:
        sys.exit("No pauses logged yet.")
    print(summary(pauses, args.wait, args.threshold))


if __name__ == "__main__":
    main()

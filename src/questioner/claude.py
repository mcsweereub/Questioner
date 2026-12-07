"""Claude through your own Claude Code (your Claude plan, no API key).

Two ways in, both running `claude -p` with every tool and MCP server switched off, so it can only
read what Questioner sends and reply:
- `complete()`: one structured call that answers in a JSON schema (--json-schema): reports, drafts.
- `Conversation`: one process kept open for a whole practice call (stream-json in and out), so each
  turn skips Claude Code's start-up and the reply streams in as it is written (the UI speaks the
  first sentence while the rest arrives). Measured on the user's laptop: ~3 s to the first word
  for the opening turn, ~1-2 s for later turns.
 ANTHROPIC_API_KEY is removed from
its environment, so it always uses your Claude login rather than the API. The working folder is an
empty temp folder, so no project files or CLAUDE.md are picked up.

The model is HUB_CLAUDE_MODEL (set by MyHub per module) when given, else the setting, else
DEFAULT_MODEL. CLAUDE_CLI points at claude.exe if it isn't found; QUESTIONER_CLAUDE_TIMEOUT
(seconds, default 600) bounds one structured call. Each call's token counts go to HUB_USAGE_FILE for MyHub's usage meter.

Same approach as TheInformant's llm/backends/claude_code.py: keep the two in step.
"""

from __future__ import annotations

import glob
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_TURN_MODEL = "claude-sonnet-5-5"
TURN_TIMEOUT = 120.0  # one conversation turn
DEFAULT_TIMEOUT = 600.0
MODEL_RX = re.compile(r"^[A-Za-z0-9._:\[\]-]{1,100}$")
MODELS = [  # offered in Settings; any valid model id can be typed instead
    ("claude-opus-5-5", "Opus 5.5 (best feedback)"),
    ("claude-sonnet-5-5", "Sonnet 5.5 (faster)"),
    ("claude-fable-5-2", "Fable 5.2"),
    ("claude-haiku-5-5", "Haiku 5.5 (fastest)"),
]


@dataclass
class Result:
    value: BaseModel | None
    model: str
    error: str | None = None
    seconds: float = 0.0
    usage: dict[str, Any] = field(default_factory=dict)


def hub_model() -> str | None:
    m = (os.environ.get("HUB_CLAUDE_MODEL") or "").strip()
    return m if MODEL_RX.fullmatch(m) else None


def choose_model(setting: str | None) -> str:
    """MyHub's choice for this module, else the setting, else the default."""
    if hub_model():
        return hub_model()  # type: ignore[return-value]
    s = (setting or "").strip()
    return s if MODEL_RX.fullmatch(s) else DEFAULT_MODEL


def choose_turn_model(*settings: str | None) -> str:
    """The first valid model among `settings` (the space's, then the app's), else DEFAULT_TURN_MODEL."""
    for s in settings:
        s = (s or "").strip()
        if MODEL_RX.fullmatch(s):
            return s
    return DEFAULT_TURN_MODEL


def find_cli() -> str | None:
    """CLAUDE_CLI, then `claude` on PATH, the native installer, then the newest VS Code extension's binary."""
    env = os.environ.get("CLAUDE_CLI")
    if env and Path(env).is_file():
        return env
    on_path = shutil.which("claude")
    if on_path:
        return on_path
    home = Path.home()
    exe = "claude.exe" if sys.platform == "win32" else "claude"
    native = home / ".local" / "bin" / exe
    if native.is_file():
        return str(native)
    found: list[str] = []
    for ext_dir in (".vscode", ".vscode-insiders", ".cursor"):
        found += glob.glob(str(home / ext_dir / "extensions" / "anthropic.claude-code-*" / "resources" / "native-binary" / exe))

    def version(p: str) -> tuple[int, ...]:
        m = re.search(r"claude-code-(\d+)\.(\d+)\.(\d+)", p)
        return tuple(int(x) for x in m.groups()) if m else (0,)

    return max(found, key=version) if found else None


def _sandbox() -> Path:
    d = Path(tempfile.gettempdir()) / "questioner-claude-code"
    d.mkdir(exist_ok=True)
    return d


def _timeout() -> float:
    try:
        return max(30.0, float(os.environ.get("QUESTIONER_CLAUDE_TIMEOUT") or DEFAULT_TIMEOUT))
    except ValueError:
        return DEFAULT_TIMEOUT


def _child_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items()
            if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "HUB_TOKEN", "HUB_ORIGIN")}


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # type: ignore[attr-defined]


def _explain(detail: str) -> str:
    if re.search(r"log(?:ged)? ?in|auth|sign(?:ed)? ?in", detail, re.I):
        detail += " (open Claude Code once and sign in with your Claude account)"
    return detail


def report_hub_usage(data: dict, model: str, feature: str) -> None:
    """Note one call in the file MyHub names in HUB_USAGE_FILE. Token counts and cost only: never
    the prompt or the answer."""
    path = os.environ.get("HUB_USAGE_FILE")
    usage = data.get("usage")
    if not path or not isinstance(usage, dict):
        return

    def n(key: str) -> int:
        try:
            return max(0, int(usage.get(key) or 0))
        except (TypeError, ValueError):
            return 0

    cost = data.get("total_cost_usd")
    line = {"at": datetime.now(UTC).isoformat(), "model": model, "feature": feature,
            "input_tokens": n("input_tokens"), "output_tokens": n("output_tokens"),
            "cache_read_tokens": n("cache_read_input_tokens"), "cache_write_tokens": n("cache_creation_input_tokens"),
            "cost_usd": cost if isinstance(cost, int | float) else None}
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except OSError:
        pass


def complete(system: str, user: str, schema: type[BaseModel], *, model: str, feature: str = "report",
             cli: str | None = None, run=subprocess.run) -> Result:
    """One structured call: Result.value is an instance of `schema`, or None with Result.error."""
    cli = cli or find_cli()
    if not cli:
        return Result(None, model, "Claude Code isn't installed (or set CLAUDE_CLI to the path of claude.exe).")
    env = _child_env()
    args = [cli, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
            "--no-session-persistence", "--model", model, "--system-prompt", system,
            "--json-schema", json.dumps(schema.model_json_schema(), separators=(",", ":"))]
    flags = _flags()
    timeout = _timeout()
    started = time.monotonic()
    try:
        proc = run(args, input=user, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
                   cwd=str(_sandbox()), env=env, creationflags=flags)
    except subprocess.TimeoutExpired:
        return Result(None, model, f"Claude Code didn't answer within {timeout / 60:.0f} minutes.", time.monotonic() - started)
    except OSError as e:
        return Result(None, model, f"Couldn't start Claude Code ({e.__class__.__name__}).")
    elapsed = time.monotonic() - started

    out = (proc.stdout or "").strip()
    try:
        data = json.loads(out.splitlines()[-1]) if out else {}
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    report_hub_usage(data, model, feature)
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    if proc.returncode != 0 or data.get("is_error"):
        detail = str(data.get("result") or (proc.stderr or "").strip()[:300] or f"exit code {proc.returncode}")
        return Result(None, model, f"Claude Code failed: {_explain(detail)}", elapsed, usage)

    answer = data.get("structured_output")
    if answer is None:  # older Claude Code: the JSON comes back as the reply text
        text = str(data.get("result") or "")
        m = re.search(r"\{.*\}", text, re.S)
        try:
            answer = json.loads(m.group(0)) if m else None
        except json.JSONDecodeError:
            answer = None
    if answer is None:
        return Result(None, model, "Claude Code didn't return the expected JSON.", elapsed, usage)
    try:
        return Result(schema.model_validate(answer), model, None, elapsed, usage)
    except ValidationError:
        return Result(None, model, "Claude Code's answer didn't match the expected shape.", elapsed, usage)


class ConversationError(Exception):
    """The live conversation failed (Claude Code exited, timed out, or reported an error)."""


class Conversation:
    """One practice call: a `claude -p` process kept open, stream-json in and out.

    `send(text)` writes one user message and yields the reply's text as it streams; when the reply
    ends, `last_usage` holds its token counts (also reported to HUB_USAGE_FILE). One turn at a time:
    the caller serialises. A reader thread moves stdout lines into a queue so a turn can time out
    without hanging on a blocked read. If the process dies, `alive` turns False and the caller starts
    a new Conversation with the transcript so far (live.py does).
    """

    def __init__(self, system: str, model: str, *, cli: str | None = None, popen=subprocess.Popen,
                 feature: str = "conversation", turn_timeout: float = TURN_TIMEOUT):
        self.system = system
        self.model = model
        self.cli = cli
        self.popen = popen
        self.feature = feature
        self.turn_timeout = turn_timeout
        self.proc: Any = None
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.stderr_tail = ""
        self.last_usage: dict[str, Any] = {}
        self.last_used = time.monotonic()
        self.turns = 0

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> None:
        """Spawn Claude Code (returns at once; the first send() pays the start-up)."""
        if self.alive:
            return
        cli = self.cli or find_cli()
        if not cli:
            raise ConversationError("Claude Code isn't installed (or set CLAUDE_CLI to the path of claude.exe).")
        args = [cli, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages", "--tools", "", "--strict-mcp-config", "--no-session-persistence",
                "--model", self.model, "--system-prompt", self.system]
        try:
            self.proc = self.popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding="utf-8", cwd=str(_sandbox()), env=_child_env(),
                                   creationflags=_flags(), bufsize=1)
        except OSError as e:
            raise ConversationError(f"Couldn't start Claude Code ({e.__class__.__name__}).") from e
        self.lines = queue.Queue()
        threading.Thread(target=self._read_out, args=(self.proc, self.lines), daemon=True).start()
        threading.Thread(target=self._read_err, args=(self.proc,), daemon=True).start()

    def _read_out(self, proc: Any, lines: queue.Queue[str | None]) -> None:
        try:
            for line in proc.stdout:
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put(None)

    def _read_err(self, proc: Any) -> None:
        try:
            for line in proc.stderr:
                self.stderr_tail = (self.stderr_tail + line)[-1500:]
        except (OSError, ValueError):
            pass

    def send(self, text: str) -> Iterator[str]:
        """Send one user message; yield the reply text in pieces as it is written."""
        self.start()
        self.last_used = time.monotonic()
        msg = {"type": "user", "message": {"role": "user", "content": text}}
        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as e:
            raise ConversationError(self._died("Claude Code stopped")) from e
        streamed = False
        deadline = time.monotonic() + self.turn_timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                self.close()
                raise ConversationError(f"Claude Code didn't answer within {self.turn_timeout:.0f} seconds.")
            try:
                line = self.lines.get(timeout=left)
            except queue.Empty:
                continue
            if line is None:
                raise ConversationError(self._died("Claude Code stopped"))
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue
            kind = ev.get("type")
            if kind == "stream_event":
                inner = ev.get("event") or {}
                delta = inner.get("delta") or {}
                if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    piece = delta.get("text") or ""
                    if piece:
                        streamed = True
                        yield piece
            elif kind == "assistant" and not streamed:
                # No partial messages (older Claude Code): the whole reply arrives at once.
                for block in (ev.get("message") or {}).get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                        streamed = True
                        yield block["text"]
            elif kind == "result":
                self.turns += 1
                self.last_used = time.monotonic()
                report_hub_usage(ev, self.model, self.feature)
                self.last_usage = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
                if ev.get("is_error"):
                    raise ConversationError("Claude Code failed: " + _explain(str(ev.get("result") or "unknown error")))
                return

    def _died(self, what: str) -> str:
        tail = self.stderr_tail.strip().splitlines()[-1:] if self.stderr_tail.strip() else []
        return _explain(f"{what}: {tail[0][:300]}" if tail else f"{what}.")

    def close(self) -> None:
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            p.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            p.kill()
        except Exception:  # noqa: BLE001 - closing must never raise
            pass

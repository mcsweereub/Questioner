"""Live practice calls: one Claude Code conversation per session, kept open between turns.

`Live.turn()` records what the user said, sends it to the session's Conversation and yields events
as the reply streams in:
  {"type": "user", "turn": {...}}      the user's turn as stored (absent for the opening)
  {"type": "delta", "text": "..."}     a piece of Claude's reply (END_MARK never appears)
  {"type": "done", "turn": {...}, "ended": bool}   Claude's turn as stored; ended = it closed the session
  {"type": "error", "message": "..."}  the turn failed (stored as an empty turn with the error)

The reply is produced on a worker thread, so a client that disconnects mid-turn doesn't lose it: the
turn is stored when it completes and the next GET of the session shows it. One turn at a time per
session (Busy otherwise). If the Conversation died (Claude Code exited, the backend restarted), the
next turn starts a new one whose first message carries the transcript so far (prompts.resume_message).
Calls idle for IDLE_SECONDS are closed to free memory; the next turn resumes them the same way.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

from . import prompts
from .claude import Conversation, ConversationError
from .store import Store

IDLE_SECONDS = 20 * 60
MESSAGES = {"start": prompts.OPENING, "hint": prompts.HINT, "skip": prompts.SKIP, "wrap": prompts.WRAP_UP, "retry": prompts.RETRY}


class Busy(Exception):
    pass


class EndFilter:
    """Passes streamed text through, holding back anything that could be the start of END_MARK."""

    def __init__(self, mark: str = prompts.END_MARK):
        self.mark = mark
        self.held = ""
        self.ended = False

    def feed(self, piece: str) -> str:
        text = self.held + piece
        if self.mark in text:
            self.ended = True
            text = text.replace(self.mark, "")
        self.held = ""
        for i in range(max(0, len(text) - len(self.mark) + 1), len(text)):
            if self.mark.startswith(text[i:]):  # the longest tail that could still become the mark
                self.held, text = text[i:], text[:i]
                break
        return text

    def flush(self) -> str:
        text, self.held = self.held, ""
        return text


def _drain(events: queue.Queue) -> Iterator[dict[str, Any]]:
    while True:
        ev = events.get()
        if ev is None:
            return
        yield ev


class Call:
    def __init__(self, conversation: Conversation):
        self.conversation = conversation
        self.lock = threading.Lock()


ConversationFactory = Callable[[str, str], Conversation]


class Live:
    def __init__(self, store: Store, factory: ConversationFactory | None = None, *, synchronous: bool = False):
        """factory(system, model) -> Conversation (tests pass a fake). synchronous: no worker thread (tests)."""
        self.store = store
        self.factory = factory or (lambda system, model: Conversation(system, model))
        self.synchronous = synchronous
        self.calls: dict[int, Call] = {}
        self.lock = threading.Lock()

    # -- lifecycle -----------------------------------------------------------------------------
    def _call(self, session: dict[str, Any]) -> tuple[Call, bool]:
        """The session's call, starting one if needed. Returns (call, is_new)."""
        with self.lock:
            self._reap()
            c = self.calls.get(session["id"])
            if c and c.conversation.alive:
                return c, False
            if c:
                c.conversation.close()
            c = Call(self.factory(session["system"], session["turn_model"]))
            self.calls[session["id"]] = c
            return c, True

    def warm(self, session: dict[str, Any]) -> None:
        """Start Claude Code for a session ahead of its first turn (the start-up overlaps setup)."""
        c, _ = self._call(session)
        try:
            c.conversation.start()
        except ConversationError:
            pass  # reported on the first turn

    def close(self, session_id: int) -> None:
        with self.lock:
            c = self.calls.pop(session_id, None)
        if c:
            c.conversation.close()

    def close_all(self) -> None:
        with self.lock:
            calls, self.calls = list(self.calls.values()), {}
        for c in calls:
            c.conversation.close()

    def _reap(self) -> None:
        cutoff = time.monotonic() - IDLE_SECONDS
        for sid, c in list(self.calls.items()):
            if c.conversation.last_used < cutoff and not c.lock.locked():
                c.conversation.close()
                del self.calls[sid]

    def busy(self, session_id: int) -> bool:
        c = self.calls.get(session_id)
        return bool(c and c.lock.locked())

    # -- a turn --------------------------------------------------------------------------------
    def turn(self, session: dict[str, Any], *, kind: str = "speech", text: str = "", spoken: bool = False,
             audio_ms: int | None = None, lead_ms: int | None = None) -> Iterator[dict[str, Any]]:
        """Start a turn (raises Busy at once if one is running) and return its events."""
        call, new = self._call(session)
        if not call.lock.acquire(blocking=False):
            raise Busy("Claude is still answering.")
        events: queue.Queue[dict[str, Any] | None] = queue.Queue()
        try:
            sid = session["id"]
            if kind == "speech":
                user = self.store.add_turn(sid, "you", text.strip(), spoken=spoken, audio_ms=audio_ms, lead_ms=lead_ms)
                message = text.strip()
                events.put({"type": "user", "turn": user})
            elif kind in ("hint", "skip"):
                user = self.store.add_turn(sid, "you", "", kind=kind)
                message = MESSAGES[kind]
                events.put({"type": "user", "turn": user})
            else:  # start | wrap | retry: nothing said by the user
                message = MESSAGES[kind]
            history = self.store.turns(sid)
            if new and any(t["speaker"] == "claude" for t in history):
                message = prompts.resume_message(history)
        except Exception:
            call.lock.release()
            raise

        def work() -> None:
            try:
                self._reply(sid, call, message, "start" if kind == "start" else "speech", events)
            finally:
                call.lock.release()
                events.put(None)

        if self.synchronous:
            work()
        else:
            threading.Thread(target=work, daemon=True, name=f"questioner-turn-{sid}").start()
        return _drain(events)

    def _reply(self, sid: int, call: Call, message: str, kind: str, events: queue.Queue) -> None:
        f = EndFilter()
        parts: list[str] = []
        try:
            for piece in call.conversation.send(message):
                out = f.feed(piece)
                if out:
                    parts.append(out)
                    events.put({"type": "delta", "text": out})
            tail = f.flush()
            if tail:
                parts.append(tail)
                events.put({"type": "delta", "text": tail})
        except ConversationError as e:
            text = "".join(parts).strip()
            turn = self.store.add_turn(sid, "claude", text, kind=kind, error=str(e))
            call.conversation.close()
            events.put({"type": "error", "message": str(e), "turn": turn})
            return
        turn = self.store.add_turn(sid, "claude", "".join(parts).strip(), kind=kind)
        events.put({"type": "done", "turn": turn, "ended": f.ended})

"""Background jobs: reports and other Claude calls that take tens of seconds.

Three lanes, each with one worker thread, so a slow report never holds up quick calls (drafting a space)
and a company research run (minutes, The Informant) holds up neither.
Jobs live in memory only (a restart forgets them; their results are already in the database). The
UI polls GET /api/jobs/<id>.
"""

from __future__ import annotations

import queue
import threading
import traceback
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

LANES = ("write", "research", "lookup")  # write = reports; research = quick helpers; lookup = The Informant
MAX_PENDING = 10
KEEP = 50


class QueueFull(Exception):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Job:
    def __init__(self, kind: str, label: str, lane: str, session_id: int | None):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.label = label
        self.lane = lane
        self.session_id = session_id
        self.state = "queued"  # queued | running | done | failed | cancelled
        self.messages: list[str] = []
        self.error: str | None = None
        self.result: dict[str, Any] | None = None
        self.created_at = _now()
        self.finished_at: str | None = None
        self.cancel = threading.Event()

    def note(self, msg: str) -> None:
        self.messages.append(msg)
        del self.messages[:-30]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "label": self.label, "lane": self.lane,
                "session_id": self.session_id, "state": self.state, "messages": list(self.messages),
                "error": self.error, "result": self.result, "created_at": self.created_at,
                "finished_at": self.finished_at}


Work = Callable[[Job], dict[str, Any] | None]


class Jobs:
    def __init__(self, *, synchronous: bool = False):
        """synchronous: run each job in submit() (tests)."""
        self.synchronous = synchronous
        self.jobs: dict[str, Job] = {}
        self.order: list[str] = []
        self.lock = threading.Lock()
        self.queues: dict[str, queue.Queue[tuple[Job, Work]]] = {lane: queue.Queue() for lane in LANES}
        if not synchronous:
            for lane in LANES:
                threading.Thread(target=self._worker, args=(lane,), daemon=True, name=f"questioner-{lane}").start()

    def submit(self, kind: str, label: str, work: Work, *, lane: str = "write",
               session_id: int | None = None) -> dict[str, Any]:
        with self.lock:
            pending = sum(1 for j in self.jobs.values() if j.state in ("queued", "running"))
            if pending >= MAX_PENDING:
                raise QueueFull("Too many jobs waiting; try again when some have finished.")
            job = Job(kind, label, lane, session_id)
            self.jobs[job.id] = job
            self.order.append(job.id)
            for old in self.order[:-KEEP]:
                if self.jobs[old].state not in ("queued", "running"):
                    self.jobs.pop(old, None)
            self.order = [i for i in self.order if i in self.jobs]
        if self.synchronous:
            self._run(job, work)
        else:
            self.queues[lane].put((job, work))
        return job.to_dict()

    def get(self, job_id: str) -> dict[str, Any] | None:
        j = self.jobs.get(job_id)
        return j.to_dict() if j else None

    def active(self) -> list[dict[str, Any]]:
        return [self.jobs[i].to_dict() for i in self.order
                if i in self.jobs and self.jobs[i].state in ("queued", "running")]

    def recent(self, session_id: int | None = None) -> list[dict[str, Any]]:
        out = [self.jobs[i].to_dict() for i in reversed(self.order) if i in self.jobs]
        return [j for j in out if session_id is None or j["session_id"] == session_id]

    def cancel(self, job_id: str) -> bool:
        j = self.jobs.get(job_id)
        if not j or j.state not in ("queued", "running"):
            return False
        j.cancel.set()
        if j.state == "queued":
            j.state = "cancelled"
            j.finished_at = _now()
        return True

    def _worker(self, lane: str) -> None:
        while True:
            job, work = self.queues[lane].get()
            if job.state == "cancelled":
                continue
            self._run(job, work)

    def _run(self, job: Job, work: Work) -> None:
        job.state = "running"
        try:
            job.result = work(job) or {}
            job.state = "cancelled" if job.cancel.is_set() else "done"
        except JobError as e:
            job.error = str(e)
            job.state = "cancelled" if job.cancel.is_set() else "failed"
        except Exception as e:  # noqa: BLE001 - a job must never kill its worker
            job.error = f"Unexpected error: {e.__class__.__name__}: {e}"
            job.note(traceback.format_exc(limit=3)[-600:])
            job.state = "failed"
        job.finished_at = _now()


class JobError(Exception):
    """An expected failure, shown to the user as is."""

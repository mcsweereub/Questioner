from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from questioner import prompts
from questioner.api.app import create_app
from questioner.claude import ConversationError, Result
from questioner.jobs import Jobs
from questioner.live import Live
from questioner.store import Store

TOKEN = "test-token-0123456789"  # the hub contract requires at least 16 characters
AUTH = {"X-Hub-Token": TOKEN}


class FakeConversation:
    """Stands in for claude.Conversation: replies from a script, records what it was sent."""

    instances: list[FakeConversation] = []
    script: list[str] = []  # replies in order; when empty, a default question
    fail_next: str | None = None

    def __init__(self, system: str, model: str):
        self.system = system
        self.model = model
        self.sent: list[str] = []
        self.started = False
        self.closed = False
        self.last_used = 1e18
        FakeConversation.instances.append(self)

    @property
    def alive(self) -> bool:
        return not self.closed

    def start(self) -> None:
        self.started = True

    def send(self, text: str):
        self.sent.append(text)
        if FakeConversation.fail_next:
            msg, FakeConversation.fail_next = FakeConversation.fail_next, None
            yield "Half a "
            raise ConversationError(msg)
        reply = FakeConversation.script.pop(0) if FakeConversation.script else "Tell me about a project you're proud of."
        # stream in small pieces, splitting the end mark across pieces as a real stream can
        for i in range(0, len(reply), 4):
            yield reply[i:i + 4]

    def close(self) -> None:
        self.closed = True


class FakeClaude:
    """Stands in for claude.complete: canned answers by schema."""

    def __init__(self):
        self.calls: list[dict[str, Any]] = []
        self.fail: str | None = None
        self.fixes: list[prompts.Fix] = []  # what the transcript check "finds" (none by default)

    def __call__(self, system, user, schema, *, model, feature="report"):
        self.calls.append({"system": system, "user": user, "schema": schema, "model": model, "feature": feature})
        if self.fail:
            return Result(None, model, self.fail)
        if schema is prompts.Report:
            value = prompts.Report(
                title="Monzo backend interview", summary="You did well overall.", overall_score=7,
                rubric=[prompts.RubricScore(criterion="Structure", score=4, evidence="I built", comment="Clear.")],
                strengths=["Specific example"], improvements=["Quantify impact"],
                items=[prompts.Item(prompt="Tell me about a project", turns=[2, 3], you_said="A habit tracker.",
                                    worked="Concrete.", improve="Add numbers.", stronger_answer="I built [x]...",
                                    reusable=True, general_question="Tell me about a project you're proud of")],
                topics=[prompts.Topic(title="Projects", summary="Habit tracker.", key_points=["FastAPI"], first_turn=1,
                                      last_turn=4, tags=["projects"])],
                next_steps=["Practise STAR"], memory="Practised one interview; good examples, needs numbers.")
        elif schema is prompts.SpaceDraft:
            value = prompts.SpaceDraft(name="Woodworking", description="Joinery and tools.", persona="A cabinet maker.",
                                       modes=["discussion", "teach"],
                                       rubric=[prompts.RubricItem(name="Accuracy", description="Right.")],
                                       focus_areas=["Joints", "Finishes"])
        elif schema is prompts.CovrDraft:
            value = prompts.CovrDraft(answers=[
                prompts.MemoryAnswer(item=1, question="Tell me about a project you're proud of",
                                     answer="I built a habit tracker with FastAPI and React.",
                                     changes="You could add how many people use it."),
                prompts.MemoryAnswer(item=9, question="Not a real item", answer="Dropped.", changes="")])
        elif schema is prompts.SessionAnswer:
            value = prompts.SessionAnswer(answer="You were specific: you named the tools.", quotes=[
                prompts.Quote(turn=2, quote="habit tracker with FastAPI"),
                prompts.Quote(turn=9, quote="and pytest"),                 # wrong turn: fixed to T2
                prompts.Quote(turn=2, quote="I led a team of twenty")])    # never said: dropped
        elif schema is prompts.PrepQuestions:
            value = prompts.PrepQuestions(questions=[
                prompts.PrepQuestion(question="Why do you want to work at Monzo?", category="Motivation",
                                     why="Almost always asked; the advert stresses the mission."),
                prompts.PrepQuestion(question="Tell me about a time you disagreed with a colleague.",
                                     category="Behavioural", why="Teamwork is in the advert."),
                prompts.PrepQuestion(question="Why do you want to work at Monzo?", category="Motivation",
                                     why="A repeat: dropped.")])
        elif schema is prompts.TranscriptFixes:
            value = prompts.TranscriptFixes(fixes=list(self.fixes))
        else:
            raise AssertionError(f"unexpected schema {schema}")
        return Result(value, model, None, 1.0)


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("QUESTIONER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("HUB_CLAUDE_MODEL", raising=False)
    monkeypatch.delenv("HUB_USAGE_FILE", raising=False)
    FakeConversation.instances = []
    FakeConversation.script = []
    FakeConversation.fail_next = None


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.sqlite3")
    yield s
    s.close()


@pytest.fixture
def fake_claude():
    return FakeClaude()


@pytest.fixture
def live(store):
    return Live(store, FakeConversation, synchronous=True)


@pytest.fixture
def client(store, fake_claude, live):
    app = create_app(store, token=TOKEN, complete=fake_claude, jobs=Jobs(synchronous=True), live=live)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        yield c


def space_id(client, key: str = "interview") -> int:
    return next(s["id"] for s in client.get("/api/spaces").json()["spaces"] if s["key"] == key)


def events(r) -> list[dict[str, Any]]:
    import json

    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]

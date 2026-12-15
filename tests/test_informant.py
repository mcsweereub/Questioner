"""The Informant link: saved company profiles become resources, new research runs as a job (via its CLI)."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from questioner import cli as qcli
from questioner import informant
from questioner.api.app import create_app
from questioner.jobs import Jobs
from questioner.store import Store

from .conftest import AUTH, TOKEN, space_id

MONZO = {
    "schema_version": "0.4.0", "generated_at": "2026-12-01T10:00:00+00:00",
    "identity": {"company_number": "09446231", "name": "MONZO BANK LIMITED", "status": "active",
                 "website": "https://monzo.com", "description": "Monzo is a UK digital bank."},
    "wikipedia": {"title": "Monzo", "summary": "Monzo is an online bank based in the United Kingdom."},
    "products": [{"name": "Current account", "description": "A free current account with an app."}],
    "history": [{"year": 2015, "event": "Founded as Mondo."}],
    "news": {"items": [{"title": "Monzo reaches 10 million customers", "published_at": "2026-11-20", "relevant": True},
                       {"title": "Unrelated story", "relevant": False}]},
    "officers": [{"name": "A Person"}],
}


@pytest.fixture
def inf_dir(tmp_path):
    d = tmp_path / "TheInformant"
    (d / "src" / "informant").mkdir(parents=True)
    (d / "pyproject.toml").write_text("[project]\nname='informant'\n")
    out = d / "output"
    out.mkdir()
    (out / "09446231-monzo.json").write_text(json.dumps(MONZO), encoding="utf-8")
    (tmp_path / "evil.json").write_text(json.dumps(MONZO), encoding="utf-8")
    return d


class FakeInformantCli:
    """Plays The Informant's CLI (`list`, `search`) and, through popen(), a lookup."""

    def __init__(self, d):
        self.d = d
        self.calls: list[list[str]] = []
        self.lookup_profile: dict | None = None

    def index(self):
        return [{"company_number": "09446231", "name": "MONZO BANK LIMITED", "status": "active",
                 "wikipedia": {"title": "Monzo"}, "file": "09446231-monzo.json", "generated_at": "2026-12-01T10:00:00+00:00"},
                {"company_number": "00502851", "name": "GREGGS PLC", "file": "../../evil.json",
                 "generated_at": "2026-11-12T10:00:00+00:00"}]

    def __call__(self, cmd, *, capture_output, text, encoding, errors, timeout, cwd, env, creationflags):
        args = cmd[cmd.index("informant") + 1:]
        assert args[-1] == "--json" and "HUB_TOKEN" not in env and cwd == str(self.d)
        self.calls.append(args[:-1])
        if args[0] == "list":
            out = {"ok": True, "command": "list", "folder": str(self.d / "output"), "companies": self.index()}
        elif args[0] == "search":
            out = {"ok": True, "results": [{"company_number": "SC123456", "title": "ACME LTD", "status": "active"}]}
        else:
            raise AssertionError(args)
        return SimpleNamespace(stdout="uv noise\n" + json.dumps(out), stderr="", returncode=0)

    def popen(self, cmd, **kw):
        args = cmd[cmd.index("informant") + 1:]
        self.calls.append(args[:-1])
        assert "--skip" in args and "HUB_TOKEN" not in kw["env"]
        profile = self.lookup_profile or {**MONZO, "identity": {**MONZO["identity"], "company_number": args[1]}}
        events = [{"stage": "companies_house", "status": "started"}, {"stage": "crawl", "status": "progress",
                                                                     "message": "3 pages"}]
        return SimpleNamespace(stdout=io.StringIO(json.dumps({"ok": True, "profile": profile})),
                               stderr=io.StringIO("".join(json.dumps(e) + "\n" for e in events) + "a warning\n"),
                               poll=lambda: 0, returncode=0, kill=lambda: None, wait=lambda: 0)


@pytest.fixture
def fake(inf_dir):
    return FakeInformantCli(inf_dir)


@pytest.fixture
def client(store, fake_claude, live, fake, inf_dir):
    link = informant.Informant(lambda: informant.folder(store.settings().get("informant_dir") or str(inf_dir)),
                               run=fake, popen=fake.popen)
    app = create_app(store, token=TOKEN, complete=fake_claude, jobs=Jobs(synchronous=True), live=live,
                     informant_app=link)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(AUTH)
        yield c


def test_brief_leaves_people_and_doubtful_news_out():
    text = informant.brief(MONZO)
    assert "Company: Monzo (MONZO BANK LIMITED)" in text and "Current account" in text and "2015 Founded as Mondo." in text
    assert "10 million customers" in text and "Unrelated story" not in text and "A Person" not in text


def test_status_saved_and_search(client, inf_dir, tmp_path, fake):
    assert client.get("/api/informant").json() == {"available": True, "reason": "", "dir": str(inf_dir)}
    rows = client.get("/api/informant/saved").json()["companies"]
    assert [r["company_number"] for r in rows] == ["09446231", "00502851"] and rows[0]["title"] == "Monzo"
    client.get("/api/informant/saved")
    assert sum(1 for c in fake.calls if c[0] == "list") == 1  # cached
    assert client.get("/api/informant/search?q=acme").json()["results"][0]["title"] == "ACME LTD"
    assert client.get("/api/informant/search?q=a").status_code == 422
    client.put("/api/settings", json={"informant_dir": str(tmp_path / "nowhere")})
    assert not client.get("/api/informant").json()["available"]
    r = client.get("/api/informant/search?q=acme")
    assert r.status_code == 502 and "wasn't found" in r.json()["detail"]


def test_use_a_saved_profile(client, store):
    sid = space_id(client, "interview")
    r = client.post("/api/informant/use", json={"space_id": sid, "company_number": "09446231"}).json()
    assert r["company"] == {"name": "Monzo", "company_number": "09446231"}
    res = r["resource"]
    assert res["title"] == "Company research (The Informant): Monzo"
    assert "Monzo is a UK digital bank." in store.resource(res["id"])["text"]
    # Adding it again updates the same resource.
    again = client.post("/api/informant/use", json={"space_id": sid, "company_number": "09446231"}).json()
    assert again["resource"]["id"] == res["id"]
    # A file outside the Informant's output folder is never read; bad numbers are refused.
    assert client.post("/api/informant/use", json={"space_id": sid, "company_number": "00502851"}).status_code == 404
    assert client.post("/api/informant/use", json={"space_id": sid, "company_number": "../x"}).status_code == 422


def test_research_a_new_company(client, fake):
    sid = space_id(client, "interview")
    job = client.post("/api/informant/lookup", json={"space_id": sid, "company_number": "SC123456"}).json()["job"]
    assert job["state"] == "done" and job["lane"] == "lookup"
    assert job["result"]["company"]["company_number"] == "SC123456"
    assert "Companies House: started" in job["messages"] and "Reading the website: 3 pages" in job["messages"]
    assert any(c[:2] == ["lookup", "SC123456"] for c in fake.calls)
    bad = client.post("/api/informant/lookup", json={"space_id": sid, "company_number": "SC123456", "website": "ftp://x"})
    assert bad.status_code == 422


def test_cli_companies_and_prepare(tmp_path, fake, inf_dir, monkeypatch):
    db = tmp_path / "q.sqlite3"
    Store(db).close()
    monkeypatch.setattr(qcli, "informant_link", lambda store: informant.Informant(lambda: inf_dir, run=fake))
    rows = qcli.run(["companies"], db=db)["companies"]
    assert rows[0] == {"company_number": "09446231", "name": "MONZO BANK LIMITED", "known_as": "Monzo",
                       "status": "active", "website": None, "researched": "2026-12-01"}
    out = qcli.run(["prepare", "--space", "interview", "--context", "Junior Python developer", "--company", "monzo"],
                   db=db)["session"]
    assert out["company"] == {"name": "Monzo", "company_number": "09446231"}
    assert "Company research (The Informant): Monzo" in out["resources"]
    st = Store(db)
    assert "Monzo is a UK digital bank." in st.session(out["id"])["system"]
    st.close()
    with pytest.raises(qcli.CliError, match="no saved profile matching 'tesco'"):
        qcli.run(["prepare", "--space", "interview", "--company", "tesco"], db=db)

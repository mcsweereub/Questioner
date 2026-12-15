"""The `questioner` CLI Claude Code uses: spaces, prepare (incl. from Covr), reports, progress, the skill."""

from __future__ import annotations

import json

import pytest

from questioner import cli, covr
from questioner.store import Store

from .test_covr import FakeCovrCli


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "q.sqlite3"
    Store(path).close()
    return path


def test_spaces_and_space_lookup(db):
    keys = [s["key"] for s in cli.run(["spaces"], db=db)["spaces"]]
    assert keys[:2] == ["interview", "development"]
    st = Store(db)
    assert cli.find_space(st, "hydro")["key"] == "hydroponics"
    assert cli.find_space(st, "Interview prep")["key"] == "interview"
    with pytest.raises(cli.CliError, match="No spaces match 'knitting'"):
        cli.find_space(st, "knitting")
    st.close()


def test_prepare_asks_the_app_to_open_it(db):
    out = cli.run(["prepare", "--space", "interview", "--context", "Designer at Figma", "--focus", "Behavioural (STAR)",
                   "--difficulty", "tough"], db=db)
    s = out["session"]
    assert s["mode"] == "interview" and s["length"] == 6 and out["view"] == f"session:{s['id']}"
    st = Store(db)
    row = st.session(s["id"])
    assert row["status"] == "live" and "Designer at Figma" in row["system"] and "Behavioural (STAR)" in row["system"]
    assert st.meta("open_session") == s["id"]
    st.close()
    # Minutes-based modes default to 15 minutes; a mode the space lacks is refused.
    assert cli.run(["prepare", "--space", "hydroponics", "--mode", "teach", "--no-open"], db=db)["session"]["length"] == 15
    with pytest.raises(cli.CliError, match="doesn't offer the pitch mode"):
        cli.run(["prepare", "--space", "hydroponics", "--mode", "pitch"], db=db)


def test_prepare_from_a_covr_application(db, tmp_path, monkeypatch):
    d = tmp_path / "Covr"
    (d / "src" / "covr").mkdir(parents=True)
    (d / "pyproject.toml").write_text("")
    (d / "src" / "covr" / "cli.py").write_text("")
    fake = FakeCovrCli()
    monkeypatch.setattr(cli, "covr_link", lambda store: covr.Covr(lambda: d, run=fake))
    assert cli.run(["covr-applications"], db=db)["applications"][0]["company"] == "Monzo"
    out = cli.run(["prepare", "--space", "interview", "--covr-application", "3"], db=db)["session"]
    # In Interview prep a Covr application becomes a company and role, with its material as the role's resources.
    assert out["context"] == "Backend Engineer at Monzo. Based in London."
    assert out["resources"] == ["Job advert: Backend Engineer at Monzo", "Company research: Monzo", "CV: My CV"]
    assert out["covr_application"] == {"id": 3, "label": "Backend Engineer at Monzo"}
    assert out["interview"]["company"] == "Monzo" and out["interview"]["role"] == "Backend Engineer"
    st = Store(db)
    assert st.session(out["id"])["setup"]["covr_application_id"] == 3
    assert st.session(out["id"])["role_id"] == out["interview"]["role_id"]
    st.close()
    # Again for the same application: the same role.
    again = cli.run(["prepare", "--space", "interview", "--covr-application", "3", "--no-open"], db=db)["session"]
    assert again["interview"]["role_id"] == out["interview"]["role_id"]
    assert cli.run(["interviews"], db=db)["interviews"][0]["practice_sessions"] == 2


def test_report_and_sessions(db):
    st = Store(db)
    sp = st.spaces()[0]
    s = st.add_session(space=sp, mode="interview", setup={"context": "Monzo"}, system="", turn_model="", title="Monzo")
    st.update_session(s["id"], {"status": "reported", "report": {
        "summary": "Good.", "overall_score": 7, "rubric": [], "strengths": [], "improvements": ["Numbers"],
        "next_steps": ["STAR"], "items": [{"prompt": "Why Monzo?", "you_said": "I use it.", "worked": "", "improve": "",
                                           "stronger_answer": "", "turns": [2], "reusable": True, "general_question": ""}],
        "delivery": {"answers": 1}}})
    st.close()
    assert cli.run(["sessions", "--space", "interview"], db=db)["sessions"][0]["context"] == "Monzo"
    r = cli.run(["report", str(s["id"])], db=db)["report"]
    assert r["overall_score"] == 7 and r["items"] == [{"prompt": "Why Monzo?", "you_said": "I use it.", "worked": "",
                                                      "improve": "", "stronger_answer": ""}]
    assert cli.run(["progress", "--space", "interview"], db=db)["latest"]["improvements"] == ["Numbers"]
    with pytest.raises(cli.CliError, match="No session 99"):
        cli.run(["report", "99"], db=db)


def test_install_skill(tmp_path):
    out = cli.run(["install-skill", "--dest", str(tmp_path / "skill")])
    text = (tmp_path / "skill" / "SKILL.md").read_text(encoding="utf-8")
    assert out["installed"].endswith("SKILL.md")
    assert text.startswith("---\nname: questioner\n") and "{{" not in text
    assert "--project " in text and "questioner prepare" not in text  # commands go through the full prefix
    assert json.dumps(cli.run(["install-skill", "--print"])["skill"]).count("covr-applications") >= 1

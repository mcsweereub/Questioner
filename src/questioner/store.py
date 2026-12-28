"""SQLite storage: spaces, their resources, practice sessions with their turns, reports and topics.

- spaces: a field (Interview prep, Hydroponics...): persona, modes, rubric, focus areas, and a running
  memory of past sessions. Built-in spaces have a stable `key` (spaces.BUILTIN) and can be hidden
  (archived) or reset, not deleted.
- resources: text Claude can draw on in a space (a job ad, a CV, a nutrient chart), pasted or
  extracted from an upload. Each session picks which ones it uses.
- sessions: one practice call. `setup` (JSON) holds the choices made before it started; `system`
  is the exact system prompt used, kept so a restarted call continues the same way.
- turns: what was said, in order: speaker claude | you, kind speech | start | hint | skip | ... .
  Timings and audio length are filled in for spoken turns (delivery stats use them).
- segments: the session split into topics by the report (title, summary, key points, turn range):
  what "Save to Notes" will use.
- covr_exports: answers sent to Covr's memory (which report item, Covr's fact id), so nothing is
  sent twice. A session's `covr_draft` (JSON) holds Claude's suggested versions for the review screen.
- session_questions: the user's questions about a finished session and Claude's answers (with quotes).
- notes_exports: what was saved to MyHub Notes (a topic segment, or the whole session as segment NULL).
- companies / roles: Interview prep is organised by company, with one role per job applied for there
  (a role keeps its details, its own resources, its likely questions and its practice sessions).
  Resources with a role_id belong to that role; role_id NULL = the space's own. `general` marks a
  resource as generally useful (found first when adding from the library).
- prep_questions: a role's likely interview questions (Claude's or yours) with your bullet-point answers;
  `notes_hash` is the hash of the bullets last sent to Orpheus Notes.
- meta: the revision counter, and `open_session` (a session the CLI asked the UI to open).

One connection shared across threads behind a lock. Every write bumps a revision counter; the UI
polls it to notice changes made by background jobs.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import spaces as catalogue

SCHEMA = """
CREATE TABLE IF NOT EXISTS spaces (
  id INTEGER PRIMARY KEY,
  key TEXT UNIQUE,                           -- built-in template key (spaces.BUILTIN); NULL = your own
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  persona TEXT NOT NULL DEFAULT '',          -- who Claude is in this space
  modes TEXT NOT NULL DEFAULT '[]',          -- JSON: mode keys offered (spaces.MODES)
  default_mode TEXT NOT NULL DEFAULT 'discussion',
  rubric TEXT NOT NULL DEFAULT '[]',         -- JSON: [{name, description}]
  focus_areas TEXT NOT NULL DEFAULT '[]',    -- JSON: [str]
  context_label TEXT NOT NULL DEFAULT '',    -- the setup's free-text prompt ("Role and company")
  memory TEXT NOT NULL DEFAULT '',           -- running summary of past sessions (updated by reports)
  turn_model TEXT NOT NULL DEFAULT '',       -- "" = the settings' turn model
  report_model TEXT NOT NULL DEFAULT '',     -- "" = the settings' report model
  color INTEGER NOT NULL DEFAULT 0,          -- palette slot 0..7
  archived INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS resources (
  id INTEGER PRIMARY KEY,
  space_id INTEGER NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  title TEXT NOT NULL DEFAULT '',
  filename TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  use_by_default INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS resources_space ON resources(space_id);
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY,
  space_id INTEGER REFERENCES spaces(id) ON DELETE SET NULL,
  space_name TEXT NOT NULL DEFAULT '',       -- kept if the space is deleted
  title TEXT NOT NULL DEFAULT '',
  mode TEXT NOT NULL,
  setup TEXT NOT NULL DEFAULT '{}',          -- JSON: focus, resource_ids, context, length, difficulty, feedback
  system TEXT NOT NULL DEFAULT '',           -- the system prompt the call runs with
  status TEXT NOT NULL DEFAULT 'live',       -- live | ended | reported
  turn_model TEXT NOT NULL DEFAULT '',
  report TEXT NOT NULL DEFAULT '',           -- JSON: prompts.Report + computed delivery stats
  report_model TEXT NOT NULL DEFAULT '',
  report_error TEXT NOT NULL DEFAULT '',
  covr_draft TEXT NOT NULL DEFAULT '',       -- JSON: prompts.CovrDraft, for the Send to Covr screen
  started_at TEXT NOT NULL,
  ended_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_space ON sessions(space_id);
CREATE TABLE IF NOT EXISTS companies (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  company_number TEXT NOT NULL DEFAULT '',   -- Companies House number (The Informant), if known
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS companies_name ON companies(name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS roles (
  id INTEGER PRIMARY KEY,
  company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  title TEXT NOT NULL,                       -- the job title (Backend Engineer)
  details TEXT NOT NULL DEFAULT '',          -- stage, format, who's interviewing: the practice context
  setup TEXT NOT NULL DEFAULT '{}',          -- JSON: the last practice choices (mode, length, difficulty, focus)
  covr_application_id INTEGER,               -- started from this Covr application
  covr_label TEXT NOT NULL DEFAULT '',
  archived INTEGER NOT NULL DEFAULT 0,
  prep_inputs TEXT NOT NULL DEFAULT '',      -- fingerprint of what the likely questions were made from
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS roles_company ON roles(company_id);
CREATE TABLE IF NOT EXISTS prep_questions (
  id INTEGER PRIMARY KEY,
  role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  question TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT '',         -- Motivation, Experience, Behavioural, Technical...
  why TEXT NOT NULL DEFAULT '',              -- why it's likely here (Claude's)
  bullets TEXT NOT NULL DEFAULT '',          -- your bullet-point answer, one point per line
  mine INTEGER NOT NULL DEFAULT 0,           -- you added it
  notes_hash TEXT NOT NULL DEFAULT '',       -- the bullets last sent to Notes ('' = never)
  notes_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS prep_role ON prep_questions(role_id);
CREATE TABLE IF NOT EXISTS turns (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,                      -- order within the session, from 1
  speaker TEXT NOT NULL,                     -- claude | you
  kind TEXT NOT NULL DEFAULT 'speech',       -- speech | start | hint | skip | resume
  text TEXT NOT NULL DEFAULT '',
  spoken INTEGER NOT NULL DEFAULT 0,         -- 1 = you said it (voice), 0 = typed
  audio_ms INTEGER,                          -- length of your speech (first to last word), for pace
  lead_ms INTEGER,                           -- quiet time before you started speaking ("thinking time")
  edited INTEGER NOT NULL DEFAULT 0,         -- you corrected the transcript
  error TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  heard TEXT NOT NULL DEFAULT '',            -- the speech model's text before Claude's fixes ('' = none yet)
  heard_by TEXT NOT NULL DEFAULT '',         -- the model of the last re-check (large-v3-turbo...)
  doubts TEXT NOT NULL DEFAULT '[]',         -- JSON: words the speech model was unsure of
  fixes TEXT NOT NULL DEFAULT '[]',          -- JSON: Claude's fixes [{heard, meant, why}] (fixes.py)
  used_ms INTEGER,                           -- one-way mode: time used (start of answer to last word)
  limit_ms INTEGER,                          -- one-way mode: the answer's time limit
  UNIQUE(session_id, idx)
);
CREATE TABLE IF NOT EXISTS segments (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  title TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  key_points TEXT NOT NULL DEFAULT '[]',     -- JSON: [str]
  tags TEXT NOT NULL DEFAULT '[]',           -- JSON: [str]
  first_turn INTEGER,
  last_turn INTEGER
);
CREATE INDEX IF NOT EXISTS segments_session ON segments(session_id);
CREATE TABLE IF NOT EXISTS covr_exports (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  item INTEGER NOT NULL,                     -- the report item's number (1-based)
  question TEXT NOT NULL,
  answer TEXT NOT NULL,
  scope TEXT NOT NULL DEFAULT 'general',     -- general | application (Covr's fact scope)
  application_id INTEGER,                    -- Covr's application id, for scope application
  fact_id INTEGER,                           -- Covr's fact id
  sent_at TEXT NOT NULL,
  UNIQUE(session_id, item)
);
CREATE TABLE IF NOT EXISTS session_questions (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  question TEXT NOT NULL,
  answer TEXT NOT NULL DEFAULT '',
  quotes TEXT NOT NULL DEFAULT '[]',         -- JSON: [{turn, quote}] (checked against the transcript)
  model TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes_exports (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  segment_idx INTEGER,                       -- the topic segment's idx; NULL = the whole session
  topic TEXT NOT NULL,                       -- the note it went to
  saved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value INTEGER NOT NULL
);
INSERT OR IGNORE INTO meta(key, value) VALUES ('revision', 0);
"""

DEFAULT_SETTINGS: dict[str, Any] = {
    "turn_model": "",            # "" = claude.DEFAULT_TURN_MODEL (Sonnet: speed matters mid-call)
    "report_model": "",          # "" = claude.DEFAULT_MODEL (MyHub's HUB_CLAUDE_MODEL wins)
    "spelling": "british",       # british | american
    "speak_replies": True,       # read Claude's turns aloud (browser speech synthesis)
    "voice": "",                 # speech synthesis voice name; "" = the system default
    "speech_rate": 1.0,          # 0.7 .. 1.4
    "name": "",                  # what Claude calls you ("" = it doesn't use a name)
    "voice_input": True,         # answer by speaking (microphone + local Whisper)
    "hands_free": True,          # start listening as soon as Claude has finished speaking
    "stt_model": "base.en",      # the live speech model (voice.MODELS)
    "polish": True,              # re-check spoken answers with the accurate model for the report
    "input_device": "",          # microphone name; "" = the system default
    "auto_end_seconds": 15,      # this much silence after you've spoken ends your turn
    "covr_dir": "",              # Covr's folder; "" = settings.default_covr_dir()
    "tts_engine": "phonon",      # phonon (natural local voices) | piper (older local voices) | browser (speechSynthesis)
    "phonon_voice": "Maeve",     # tts.PHONON_VOICES
    "piper_voice": "en_GB-alba-medium",
    "transcript_dir": "",        # where saved transcripts go; "" = settings.default_transcript_dir()
    "informant_dir": "",         # The Informant's folder; "" = settings.default_informant_dir()
    "recheck_model": "large-v3-turbo",  # the after-the-answer re-check (voice.RECHECK_MODELS)
    "keep_audio": False,         # keep answers' recordings after the report (else deleted once it's written)
    "my_words": "",              # names and jargon the speech model should expect (one per line or commas)
    "fix_transcript": True,      # Claude fixes clearly mis-heard words before the report (fixes.py)
}

SPACE_JSON = ("modes", "rubric", "focus_areas")
TURN_JSON = ("doubts", "fixes")
SPACE_FIELDS = ("name", "description", "persona", "modes", "default_mode", "rubric", "focus_areas",
                "context_label", "memory", "turn_model", "report_model", "color", "archived")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        self._migrate()
        self.db.commit()
        self.seed_builtins()
        self._add_new_modes()

    def _migrate(self) -> None:
        """Columns added after the first release."""
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(turns)")}
        if "lead_ms" not in cols:
            self.db.execute("ALTER TABLE turns ADD COLUMN lead_ms INTEGER")
        for col, decl in (("heard", "TEXT NOT NULL DEFAULT ''"), ("heard_by", "TEXT NOT NULL DEFAULT ''"),
                          ("doubts", "TEXT NOT NULL DEFAULT '[]'"), ("fixes", "TEXT NOT NULL DEFAULT '[]'")):
            if col not in cols:
                self.db.execute(f"ALTER TABLE turns ADD COLUMN {col} {decl}")
        for col in ("used_ms", "limit_ms"):
            if col not in cols:
                self.db.execute(f"ALTER TABLE turns ADD COLUMN {col} INTEGER")
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(sessions)")}
        if "covr_draft" not in cols:
            self.db.execute("ALTER TABLE sessions ADD COLUMN covr_draft TEXT NOT NULL DEFAULT ''")
        if "role_id" not in cols:
            self.db.execute("ALTER TABLE sessions ADD COLUMN role_id INTEGER")
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(resources)")}
        if "role_id" not in cols:
            self.db.execute("ALTER TABLE resources ADD COLUMN role_id INTEGER REFERENCES roles(id) ON DELETE CASCADE")
        if "general" not in cols:
            self.db.execute("ALTER TABLE resources ADD COLUMN general INTEGER NOT NULL DEFAULT 0")
            # What was in Interview prep before interviews had their own resources (a CV, notes) stays
            # findable as generally useful.
            self.db.execute("UPDATE resources SET general = 1 WHERE role_id IS NULL AND space_id IN "
                            "(SELECT id FROM spaces WHERE key = 'interview')")
        if "kind" not in cols:
            # 'cv': the user's CV (an interview has one; new interviews start with the latest).
            self.db.execute("ALTER TABLE resources ADD COLUMN kind TEXT NOT NULL DEFAULT ''")
            for r in self.db.execute("SELECT id, title, filename FROM resources").fetchall():
                if looks_like_cv(r[1], r[2]):
                    self.db.execute("UPDATE resources SET kind = 'cv' WHERE id = ?", (r[0],))
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(roles)")}
        if cols and "prep_inputs" not in cols:
            self.db.execute("ALTER TABLE roles ADD COLUMN prep_inputs TEXT NOT NULL DEFAULT ''")

    def close(self) -> None:
        with self.lock:
            self.db.close()

    # -- low level -----------------------------------------------------------------------------
    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, tuple(params)).fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict[str, Any] | None:
        with self.lock:
            r = self.db.execute(sql, tuple(params)).fetchone()
            return dict(r) if r else None

    def write(self, sql: str, params: Iterable[Any] = ()) -> int:
        """Run one write and bump the revision; returns lastrowid."""
        with self.lock:
            cur = self.db.execute(sql, tuple(params))
            self.db.execute("UPDATE meta SET value = value + 1 WHERE key = 'revision'")
            self.db.commit()
            return cur.lastrowid or 0

    def meta(self, key: str) -> int:
        r = self.one("SELECT value FROM meta WHERE key = ?", (key,))
        return int(r["value"]) if r else 0

    def set_meta(self, key: str, value: int) -> None:
        self.write("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                   (key, int(value)))

    def revision(self) -> int:
        r = self.one("SELECT value FROM meta WHERE key = 'revision'")
        return int(r["value"]) if r else 0

    def _update(self, table: str, row_id: int, values: dict[str, Any]) -> None:
        if not values:
            return
        cols = ", ".join(f"{k} = ?" for k in values)
        self.write(f"UPDATE {table} SET {cols}, updated_at = ? WHERE id = ?", [*values.values(), now(), row_id])

    # -- settings ------------------------------------------------------------------------------
    def settings(self) -> dict[str, Any]:
        out = dict(DEFAULT_SETTINGS)
        for r in self.all("SELECT key, value FROM settings"):
            if r["key"] in out:
                out[r["key"]] = json.loads(r["value"])
        return out

    def save_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        for k, v in patch.items():
            if k in DEFAULT_SETTINGS:
                self.write("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                           (k, json.dumps(v)))
        return self.settings()

    # -- spaces --------------------------------------------------------------------------------
    def seed_builtins(self) -> None:
        """Add any built-in space not yet in the database (a new template appears after an update)."""
        have = {r["key"] for r in self.all("SELECT key FROM spaces WHERE key IS NOT NULL")}
        for b in catalogue.BUILTIN:
            if b.key not in have:
                self.add_space(catalogue.template(b))

    def _add_new_modes(self) -> None:
        """A seeded space keeps its own mode list, so a mode added later is put into it, once (if you
        then untick it, it stays off)."""
        if self.meta("one_way_added"):
            return
        for s in self.spaces():
            if s.get("key") == "interview" and "one_way" not in s["modes"]:
                modes = list(s["modes"])
                modes.insert(modes.index("interview") + 1 if "interview" in modes else len(modes), "one_way")
                self.update_space(s["id"], {"modes": modes})
        self.set_meta("one_way_added", 1)

    def spaces(self, *, include_archived: bool = True) -> list[dict[str, Any]]:
        sql = ("SELECT s.*, (SELECT COUNT(*) FROM sessions x WHERE x.space_id = s.id) AS session_count,"
               " (SELECT MAX(started_at) FROM sessions x WHERE x.space_id = s.id) AS last_session_at,"
               " (SELECT COUNT(*) FROM resources r WHERE r.space_id = s.id AND r.role_id IS NULL) AS resource_count FROM spaces s")
        if not include_archived:
            sql += " WHERE s.archived = 0"
        sql += " ORDER BY s.archived, s.id"
        return [decode_space(r) for r in self.all(sql)]

    def space(self, space_id: int) -> dict[str, Any] | None:
        r = self.one("SELECT * FROM spaces WHERE id = ?", (space_id,))
        return decode_space(r) if r else None

    def add_space(self, values: dict[str, Any]) -> dict[str, Any]:
        v = {k: values[k] for k in (*SPACE_FIELDS, "key") if k in values}
        for k in SPACE_JSON:
            if k in v:
                v[k] = json.dumps(v[k])
        t = now()
        cols = [*v.keys(), "created_at", "updated_at"]
        sid = self.write(f"INSERT INTO spaces({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         [*v.values(), t, t])
        return self.space(sid)  # type: ignore[return-value]

    def update_space(self, space_id: int, values: dict[str, Any]) -> dict[str, Any] | None:
        v = {k: values[k] for k in SPACE_FIELDS if k in values}
        for k in SPACE_JSON:
            if k in v:
                v[k] = json.dumps(v[k])
        if "archived" in v:
            v["archived"] = int(bool(v["archived"]))
        self._update("spaces", space_id, v)
        return self.space(space_id)

    def reset_space(self, space_id: int) -> dict[str, Any] | None:
        """A built-in space back to its template (memory, models and resources are kept)."""
        s = self.space(space_id)
        b = catalogue.BUILTIN_BY_KEY.get(s["key"] or "") if s else None
        if not b:
            return None
        t = catalogue.template(b)
        t.pop("key")
        return self.update_space(space_id, t)

    def delete_space(self, space_id: int) -> None:
        self.write("DELETE FROM spaces WHERE id = ?", (space_id,))

    # -- resources -----------------------------------------------------------------------------
    def resources(self, space_id: int) -> list[dict[str, Any]]:
        """The space's own resources (not those belonging to an interview role)."""
        return [decode_resource(r) for r in self.all(
            "SELECT * FROM resources WHERE space_id = ? AND role_id IS NULL ORDER BY id", (space_id,))]

    def role_resources(self, role_id: int) -> list[dict[str, Any]]:
        return [decode_resource(r) for r in self.all(
            "SELECT * FROM resources WHERE role_id = ? ORDER BY id", (role_id,))]

    def resources_by_ids(self, ids: Iterable[int]) -> list[dict[str, Any]]:
        ids = [int(i) for i in ids]
        if not ids:
            return []
        rows = self.all(f"SELECT * FROM resources WHERE id IN ({', '.join('?' * len(ids))})", ids)
        order = {i: n for n, i in enumerate(ids)}
        return sorted((decode_resource(r) for r in rows), key=lambda r: order.get(r["id"], 0))

    def library(self, space_id: int, query: str = "", exclude_role: int | None = None, limit: int = 40) -> list[dict[str, Any]]:
        """Resources of a space (and of all its roles), for adding to another interview: generally useful
        first, then newest. Every word of `query` must match the title, file name, company or role (or,
        failing that, the text). Copies (same title and text, e.g. your CV in each interview) are listed
        once, and none the role `exclude_role` already has."""
        sql = ("SELECT r.id, r.space_id, r.role_id, r.title, r.filename, r.general, r.kind, r.use_by_default, r.created_at,"
               " r.updated_at, r.text, length(r.text) AS chars, substr(r.text, 1, 240) AS preview, ro.title AS role_title,"
               " c.name AS company FROM resources r LEFT JOIN roles ro ON ro.id = r.role_id"
               " LEFT JOIN companies c ON c.id = ro.company_id WHERE r.space_id = ?")
        params: list[Any] = [space_id]
        if exclude_role is not None:
            sql += " AND (r.role_id IS NULL OR r.role_id <> ?)"
            params.append(exclude_role)
        for w in query.lower().split()[:8]:
            like = f"%{w}%"
            sql += (" AND (lower(r.title) LIKE ? OR lower(r.filename) LIKE ? OR lower(coalesce(c.name, '')) LIKE ?"
                    " OR lower(coalesce(ro.title, '')) LIKE ? OR lower(r.text) LIKE ?)")
            params += [like] * 5
        sql += " ORDER BY r.general DESC, r.updated_at DESC, r.id DESC LIMIT ?"
        params.append(limit * 5)
        seen = {(r["title"], r["text"]) for r in self.role_resources(exclude_role)} if exclude_role else set()
        out = []
        for r in self.all(sql, params):
            key = (r["title"], r.pop("text"))
            if key in seen:
                continue
            seen.add(key)
            r["general"], r["use_by_default"] = bool(r["general"]), bool(r["use_by_default"])
            out.append(r)
            if len(out) >= limit:
                break
        return out

    def resource(self, res_id: int) -> dict[str, Any] | None:
        r = self.one("SELECT * FROM resources WHERE id = ?", (res_id,))
        return decode_resource(r) if r else None

    def add_resource(self, space_id: int, title: str, text: str, filename: str = "", use_by_default: bool = True,
                     *, role_id: int | None = None, general: bool = False, kind: str = "") -> dict[str, Any]:
        t = now()
        rid = self.write("INSERT INTO resources(space_id, role_id, title, filename, text, use_by_default, general,"
                         " kind, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (space_id, role_id, title or filename or "Untitled", filename, text, int(use_by_default),
                          int(general), kind, t, t))
        return self.resource(rid)  # type: ignore[return-value]

    def update_resource(self, res_id: int, values: dict[str, Any]) -> dict[str, Any] | None:
        v = {k: values[k] for k in ("title", "text", "use_by_default", "general", "kind") if k in values}
        for k in ("use_by_default", "general"):
            if k in v:
                v[k] = int(bool(v[k]))
        self._update("resources", res_id, v)
        return self.resource(res_id)

    def delete_resource(self, res_id: int) -> None:
        self.write("DELETE FROM resources WHERE id = ?", (res_id,))

    # -- sessions ------------------------------------------------------------------------------
    def sessions(self, space_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
        return self._sessions("s.space_id = ?" if space_id is not None else "", [space_id] if space_id is not None else [], limit)

    def role_sessions(self, role_id: int, limit: int = 200) -> list[dict[str, Any]]:
        return self._sessions("s.role_id = ?", [role_id], limit)

    def unfiled_sessions(self, space_id: int, limit: int = 200) -> list[dict[str, Any]]:
        """Interview sessions not filed under a company and role (from before roles existed)."""
        return self._sessions("s.space_id = ? AND s.role_id IS NULL", [space_id], limit)

    def _sessions(self, where: str, params: list[Any], limit: int) -> list[dict[str, Any]]:
        sql = ("SELECT s.id, s.space_id, s.space_name, s.title, s.mode, s.status, s.started_at, s.ended_at,"
               " s.report_error, s.setup, s.role_id, ro.title AS role_title, c.name AS company,"
               " json_extract(CASE WHEN s.report <> '' THEN s.report END, '$.overall_score') AS score,"
               " (SELECT COUNT(*) FROM turns t WHERE t.session_id = s.id AND t.speaker = 'you') AS answers,"
               " sp.color AS color FROM sessions s LEFT JOIN spaces sp ON sp.id = s.space_id"
               " LEFT JOIN roles ro ON ro.id = s.role_id LEFT JOIN companies c ON c.id = ro.company_id")
        params = list(params)
        if where:
            sql += " WHERE " + where
        sql += " ORDER BY s.started_at DESC, s.id DESC LIMIT ?"
        params.append(limit)
        out = []
        for r in self.all(sql, params):
            r["setup"] = _loads(r["setup"], {})
            out.append(r)
        return out

    def session(self, session_id: int) -> dict[str, Any] | None:
        r = self.one("SELECT * FROM sessions WHERE id = ?", (session_id,))
        return decode_session(r) if r else None

    def add_session(self, *, space: dict[str, Any], mode: str, setup: dict[str, Any], system: str,
                    turn_model: str, title: str, role_id: int | None = None) -> dict[str, Any]:
        t = now()
        sid = self.write("INSERT INTO sessions(space_id, space_name, title, mode, setup, system, turn_model, status,"
                         " started_at, created_at, updated_at, role_id) VALUES (?, ?, ?, ?, ?, ?, ?, 'live', ?, ?, ?, ?)",
                         (space["id"], space["name"], title, mode, json.dumps(setup), system, turn_model, t, t, t, role_id))
        return self.session(sid)  # type: ignore[return-value]

    def update_session(self, session_id: int, values: dict[str, Any]) -> dict[str, Any] | None:
        v = dict(values)
        for k in ("report", "covr_draft"):
            if k in v and not isinstance(v[k], str):
                v[k] = json.dumps(v[k])
        self._update("sessions", session_id, v)
        return self.session(session_id)

    def delete_session(self, session_id: int) -> None:
        self.write("DELETE FROM sessions WHERE id = ?", (session_id,))

    # -- companies and roles (Interview prep) ---------------------------------------------------
    def companies(self) -> list[dict[str, Any]]:
        """Every company with its roles (and their counts), most recently active first."""
        comps = {c["id"]: {**c, "roles": []} for c in self.all("SELECT * FROM companies")}
        rows = self.all(
            "SELECT ro.id, ro.company_id, ro.title, ro.details, ro.archived, ro.created_at, ro.updated_at,"
            " (SELECT COUNT(*) FROM prep_questions q WHERE q.role_id = ro.id) AS questions,"
            " (SELECT COUNT(*) FROM prep_questions q WHERE q.role_id = ro.id AND trim(q.bullets) <> '') AS answered,"
            " (SELECT COUNT(*) FROM sessions s WHERE s.role_id = ro.id) AS sessions,"
            " (SELECT MAX(s.started_at) FROM sessions s WHERE s.role_id = ro.id) AS last_session"
            " FROM roles ro ORDER BY ro.id")
        for r in rows:
            r["active_at"] = max(x for x in (r["updated_at"], r["last_session"] or "") if x)
            if r["company_id"] in comps:
                comps[r["company_id"]]["roles"].append(r)
        out = list(comps.values())
        for c in out:
            c["active_at"] = max([c["updated_at"], *(r["active_at"] for r in c["roles"])])
        return sorted(out, key=lambda c: c["active_at"], reverse=True)

    def company(self, company_id: int) -> dict[str, Any] | None:
        return self.one("SELECT * FROM companies WHERE id = ?", (company_id,))

    def company_named(self, name: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM companies WHERE name = ? COLLATE NOCASE", (" ".join(name.split()),))

    def add_company(self, name: str, company_number: str = "") -> dict[str, Any]:
        name = " ".join(name.split())[:120]
        found = self.company_named(name)
        if found:
            if company_number and not found["company_number"]:
                self._update("companies", found["id"], {"company_number": company_number})
            return self.company(found["id"])  # type: ignore[return-value]
        t = now()
        cid = self.write("INSERT INTO companies(name, company_number, created_at, updated_at) VALUES (?, ?, ?, ?)",
                         (name, company_number, t, t))
        return self.company(cid)  # type: ignore[return-value]

    def update_company(self, company_id: int, values: dict[str, Any]) -> dict[str, Any] | None:
        self._update("companies", company_id, {k: values[k] for k in ("name", "company_number") if k in values})
        return self.company(company_id)

    def delete_company(self, company_id: int) -> None:
        for r in self.all("SELECT id FROM roles WHERE company_id = ?", (company_id,)):
            self.delete_role(r["id"])
        self.write("DELETE FROM companies WHERE id = ?", (company_id,))

    def role(self, role_id: int) -> dict[str, Any] | None:
        r = self.one("SELECT ro.*, c.name AS company, c.company_number FROM roles ro"
                     " JOIN companies c ON c.id = ro.company_id WHERE ro.id = ?", (role_id,))
        if r:
            r["setup"] = _loads(r.get("setup"), {})
            r["archived"] = bool(r["archived"])
        return r

    def role_named(self, company_id: int, title: str) -> dict[str, Any] | None:
        r = self.one("SELECT id FROM roles WHERE company_id = ? AND title = ? COLLATE NOCASE",
                     (company_id, " ".join(title.split())))
        return self.role(r["id"]) if r else None

    def add_role(self, company_id: int, title: str, details: str = "", *, covr_application_id: int | None = None,
                 covr_label: str = "") -> dict[str, Any]:
        t = now()
        rid = self.write("INSERT INTO roles(company_id, title, details, covr_application_id, covr_label, created_at,"
                         " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (company_id, " ".join(title.split())[:150], details, covr_application_id, covr_label, t, t))
        self.write("UPDATE companies SET updated_at = ? WHERE id = ?", (now(), company_id))
        return self.role(rid)  # type: ignore[return-value]

    def update_role(self, role_id: int, values: dict[str, Any]) -> dict[str, Any] | None:
        v = {k: values[k] for k in ("title", "details", "setup", "covr_application_id", "covr_label", "archived",
                                    "prep_inputs") if k in values}
        if "setup" in v:
            v["setup"] = json.dumps(v["setup"])
        if "archived" in v:
            v["archived"] = int(bool(v["archived"]))
        self._update("roles", role_id, v)
        return self.role(role_id)

    def delete_role(self, role_id: int) -> None:
        """The role, its resources and questions go; its practice sessions stay (unfiled)."""
        with self.lock:
            self.write("UPDATE sessions SET role_id = NULL WHERE role_id = ?", (role_id,))
            self.write("DELETE FROM resources WHERE role_id = ?", (role_id,))
            self.write("DELETE FROM roles WHERE id = ?", (role_id,))

    # -- prep questions ------------------------------------------------------------------------
    def prep_questions(self, role_id: int) -> list[dict[str, Any]]:
        rows = self.all("SELECT * FROM prep_questions WHERE role_id = ? ORDER BY idx, id", (role_id,))
        for r in rows:
            r["mine"] = bool(r["mine"])
        return rows

    def prep_question(self, qid: int) -> dict[str, Any] | None:
        r = self.one("SELECT * FROM prep_questions WHERE id = ?", (qid,))
        if r:
            r["mine"] = bool(r["mine"])
        return r

    def add_prep_question(self, role_id: int, question: str, *, category: str = "", why: str = "",
                          mine: bool = False) -> dict[str, Any]:
        t = now()
        with self.lock:
            r = self.one("SELECT COALESCE(MAX(idx), 0) + 1 AS n FROM prep_questions WHERE role_id = ?", (role_id,))
            qid = self.write("INSERT INTO prep_questions(role_id, idx, question, category, why, mine, created_at,"
                             " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (role_id, r["n"] if r else 1, question, category, why, int(mine), t, t))
        return self.prep_question(qid)  # type: ignore[return-value]

    def update_prep_question(self, qid: int, values: dict[str, Any]) -> dict[str, Any] | None:
        self._update("prep_questions", qid,
                     {k: values[k] for k in ("question", "category", "bullets", "notes_hash", "notes_at") if k in values})
        return self.prep_question(qid)

    def delete_prep_question(self, qid: int) -> None:
        self.write("DELETE FROM prep_questions WHERE id = ?", (qid,))

    # -- turns ---------------------------------------------------------------------------------
    @staticmethod
    def _turn_row(t: dict[str, Any] | None) -> dict[str, Any] | None:
        if t:
            for k in TURN_JSON:
                try:
                    t[k] = json.loads(t.get(k) or "[]")
                except (TypeError, json.JSONDecodeError):
                    t[k] = []
        return t

    def turns(self, session_id: int) -> list[dict[str, Any]]:
        return [self._turn_row(t) for t in self.all("SELECT * FROM turns WHERE session_id = ? ORDER BY idx", (session_id,))]  # type: ignore[misc]

    def turn(self, turn_id: int) -> dict[str, Any] | None:
        return self._turn_row(self.one("SELECT * FROM turns WHERE id = ?", (turn_id,)))

    def add_turn(self, session_id: int, speaker: str, text: str, *, kind: str = "speech", spoken: bool = False,
                 audio_ms: int | None = None, lead_ms: int | None = None, error: str = "",
                 used_ms: int | None = None, limit_ms: int | None = None) -> dict[str, Any]:
        t = now()
        with self.lock:
            r = self.one("SELECT COALESCE(MAX(idx), 0) + 1 AS n FROM turns WHERE session_id = ?", (session_id,))
            tid = self.write("INSERT INTO turns(session_id, idx, speaker, kind, text, spoken, audio_ms, lead_ms, error,"
                             " used_ms, limit_ms, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (session_id, r["n"] if r else 1, speaker, kind, text, int(spoken), audio_ms, lead_ms, error,
                              used_ms, limit_ms, t, t))
        return self.turn(tid)  # type: ignore[return-value]

    def update_turn(self, turn_id: int, values: dict[str, Any]) -> dict[str, Any] | None:
        values = {k: (json.dumps(v) if k in TURN_JSON else v) for k, v in values.items()}
        self._update("turns", turn_id, values)
        return self.turn(turn_id)

    # -- Covr exports ---------------------------------------------------------------------------
    def covr_exports(self, session_id: int) -> list[dict[str, Any]]:
        return self.all("SELECT * FROM covr_exports WHERE session_id = ? ORDER BY item", (session_id,))

    def add_covr_export(self, session_id: int, item: int, question: str, answer: str, *, scope: str,
                        application_id: int | None, fact_id: int | None) -> None:
        self.write("INSERT OR REPLACE INTO covr_exports(session_id, item, question, answer, scope, application_id,"
                   " fact_id, sent_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (session_id, item, question, answer, scope, application_id, fact_id, now()))

    # -- questions about a session --------------------------------------------------------------
    def questions(self, session_id: int) -> list[dict[str, Any]]:
        out = self.all("SELECT * FROM session_questions WHERE session_id = ? ORDER BY id", (session_id,))
        for r in out:
            r["quotes"] = _loads(r["quotes"], [])
        return out

    def add_question(self, session_id: int, question: str, answer: str, quotes: list[dict[str, Any]], *,
                     model: str = "", error: str = "") -> int:
        return self.write("INSERT INTO session_questions(session_id, question, answer, quotes, model, error, created_at)"
                          " VALUES (?, ?, ?, ?, ?, ?, ?)", (session_id, question, answer, json.dumps(quotes), model, error, now()))

    def delete_question(self, qid: int) -> None:
        self.write("DELETE FROM session_questions WHERE id = ?", (qid,))

    # -- Notes exports ---------------------------------------------------------------------------
    def notes_exports(self, session_id: int) -> list[dict[str, Any]]:
        return self.all("SELECT * FROM notes_exports WHERE session_id = ? ORDER BY id", (session_id,))

    def add_notes_export(self, session_id: int, segment_idx: int | None, topic: str) -> None:
        self.write("INSERT INTO notes_exports(session_id, segment_idx, topic, saved_at) VALUES (?, ?, ?, ?)",
                   (session_id, segment_idx, topic, now()))

    # -- segments (topics) ---------------------------------------------------------------------
    def segments(self, session_id: int) -> list[dict[str, Any]]:
        out = self.all("SELECT * FROM segments WHERE session_id = ? ORDER BY idx", (session_id,))
        for r in out:
            r["key_points"] = _loads(r["key_points"], [])
            r["tags"] = _loads(r["tags"], [])
        return out

    def replace_segments(self, session_id: int, segments: list[dict[str, Any]]) -> None:
        with self.lock:
            self.db.execute("DELETE FROM segments WHERE session_id = ?", (session_id,))
            for i, s in enumerate(segments, 1):
                self.db.execute("INSERT INTO segments(session_id, idx, title, summary, key_points, tags, first_turn, last_turn)"
                                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                (session_id, i, s["title"], s.get("summary", ""), json.dumps(s.get("key_points", [])),
                                 json.dumps(s.get("tags", [])), s.get("first_turn"), s.get("last_turn")))
            self.db.execute("UPDATE meta SET value = value + 1 WHERE key = 'revision'")
            self.db.commit()


def _loads(s: str | None, default: Any) -> Any:
    if not s:
        return default
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return default


def decode_space(r: dict[str, Any]) -> dict[str, Any]:
    r = dict(r)
    for k in SPACE_JSON:
        r[k] = _loads(r.get(k), [])
    r["archived"] = bool(r.get("archived"))
    r["builtin"] = bool(r.get("key"))
    return r


CV_TITLE = re.compile(r"(?<![a-z])(cv|resume|résumé|curriculum vitae)(?![a-z])")


def looks_like_cv(title: str, filename: str = "") -> bool:
    return bool(CV_TITLE.search(f"{title} {filename}".lower()))


def decode_resource(r: dict[str, Any]) -> dict[str, Any]:
    r = dict(r)
    r["use_by_default"] = bool(r.get("use_by_default"))
    r["general"] = bool(r.get("general"))
    r["chars"] = len(r.get("text") or "")
    return r


def decode_session(r: dict[str, Any]) -> dict[str, Any]:
    r = dict(r)
    r["setup"] = _loads(r.get("setup"), {})
    r["report"] = _loads(r.get("report"), None)
    r["covr_draft"] = _loads(r.get("covr_draft"), None)
    return r

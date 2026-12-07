import { useEffect, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import type { ModeKey, SessionRow } from "../types";
import { MODE_NAMES, PageHead, dateTime, slot } from "../ui";

export function SessionList({ sessions, shell }: { sessions: SessionRow[]; shell: Shell }) {
  return (
    <div className="qst-session-list">
      {sessions.map((s) => (
        <button key={s.id} className="qst-card qst-session-row" onClick={() => shell.go("session", s.id)}>
          <span className="qst-dot" style={{ background: slot(s.color) }} aria-hidden="true" />
          <span className="qst-grow qst-session-main">
            <strong>{s.title}</strong>
            <span className="qst-muted qst-small">
              {s.space_name} · {MODE_NAMES[s.mode]} · {dateTime(s.started_at)} · {s.answers} answer{s.answers === 1 ? "" : "s"}
            </span>
          </span>
          {s.status === "live" ? (
            <span className="qst-badge qst-badge-live">Open</span>
          ) : s.score != null ? (
            <span className="qst-badge num" title="Overall score">
              {s.score}/10
            </span>
          ) : s.report_error ? (
            <span className="qst-badge qst-badge-bad">No report</span>
          ) : (
            <span className="qst-badge">Ended</span>
          )}
        </button>
      ))}
    </div>
  );
}

export function HistoryView({ shell }: { shell: Shell }) {
  const api = useApi();
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const [space, setSpace] = useState<number | "">("");
  const [mode, setMode] = useState<ModeKey | "">("");
  const [q, setQ] = useState("");
  useEffect(() => {
    api.sessions(space === "" ? undefined : space).then((r) => setSessions(r.sessions), () => undefined);
  }, [api, space, shell.version]);
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = sessions.filter(
    (s) => (!mode || s.mode === mode) && words.every((w) => `${s.title} ${s.space_name} ${s.setup?.context ?? ""}`.toLowerCase().includes(w)),
  );
  const modes = [...new Set(sessions.map((s) => s.mode))];
  return (
    <div>
      <PageHead title="Past sessions" sub="Every practice session, newest first. Open one to see its report and transcript.">
        <label className="qst-inline">
          Space
          <select value={space} onChange={(e) => setSpace(e.target.value === "" ? "" : Number(e.target.value))}>
            <option value="">All spaces</option>
            {shell.spaces.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label className="qst-inline">
          Mode
          <select value={mode} onChange={(e) => setMode(e.target.value as ModeKey | "")}>
            <option value="">All</option>
            {modes.map((m) => (
              <option key={m} value={m}>
                {MODE_NAMES[m]}
              </option>
            ))}
          </select>
        </label>
        <input className="qst-small-input" type="search" value={q} placeholder="Search…" aria-label="Search sessions" onChange={(e) => setQ(e.target.value)} />
        <button className="qst-quiet" onClick={() => shell.go("progress", space === "" ? undefined : space)}>
          Progress
        </button>
      </PageHead>
      {sessions.length === 0 ? (
        <p className="qst-muted">No sessions yet.</p>
      ) : shown.length === 0 ? (
        <p className="qst-muted">No sessions match.</p>
      ) : (
        <SessionList sessions={shown} shell={shell} />
      )}
    </div>
  );
}

import { useEffect, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import type { SessionRow } from "../types";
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
  useEffect(() => {
    api.sessions(space === "" ? undefined : space).then((r) => setSessions(r.sessions), () => undefined);
  }, [api, space, shell.version]);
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
      </PageHead>
      {sessions.length === 0 ? <p className="qst-muted">No sessions yet.</p> : <SessionList sessions={sessions} shell={shell} />}
    </div>
  );
}

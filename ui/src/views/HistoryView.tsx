import { useEffect, useState } from "react";
import { focusTurn } from "../focus";
import type { Shell } from "../App";
import { useApi } from "../api";
import type { ModeKey, SessionRow, TranscriptHit } from "../types";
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
              {s.company && !s.title.includes(s.company) ? `${s.company} · ${s.role_title}` : s.space_name} · {MODE_NAMES[s.mode]} · {dateTime(s.started_at)} · {s.answers} answer{s.answers === 1 ? "" : "s"}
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
  const [hits, setHits] = useState<TranscriptHit[] | null>(null);
  // Searching looks inside every transcript (on the backend), not just titles.
  useEffect(() => {
    const query = q.trim();
    if (query.length < 2) {
      setHits(null);
      return;
    }
    const t = window.setTimeout(() => {
      api.searchTranscripts(query, space === "" ? undefined : space).then((r) => setHits(r.results), () => undefined);
    }, 250);
    return () => window.clearTimeout(t);
  }, [api, q, space, shell.version]);
  useEffect(() => {
    api.sessions(space === "" ? undefined : space).then((r) => setSessions(r.sessions), () => undefined);
  }, [api, space, shell.version]);
  const shown = (hits ?? sessions).filter((s) => !mode || s.mode === mode);
  const openAt = (id: number, idx: number) => {
    focusTurn(idx);
    shell.go("transcript", id);
  };
  const modes = [...new Set(sessions.map((s) => s.mode))];
  return (
    <div>
      <PageHead title="Past sessions" sub="Every practice session and its transcript, newest first. Search finds words anywhere in what was said.">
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
        <input className="qst-small-input" type="search" value={q} placeholder="Search transcripts…" aria-label="Search transcripts" onChange={(e) => setQ(e.target.value)} />
        <button className="qst-quiet" onClick={() => shell.go("progress", space === "" ? undefined : space)}>
          Progress
        </button>
      </PageHead>
      {sessions.length === 0 ? (
        <p className="qst-muted">No sessions yet.</p>
      ) : shown.length === 0 ? (
        <p className="qst-muted">{hits ? "No transcript mentions that." : "No sessions match."}</p>
      ) : hits ? (
        <div className="qst-session-list">
          <p className="qst-muted qst-small">
            {shown.length} {shown.length === 1 ? "session mentions" : "sessions mention"} “{q.trim()}”. Click a line to open the transcript there.
          </p>
          {(shown as TranscriptHit[]).map((h) => (
            <div key={h.id} className="qst-card">
              <SessionList sessions={[h]} shell={shell} />
              <div className="qst-hit-list">
                {h.matches.map((m) => (
                  <button key={m.idx} className="qst-link-plain qst-hit-row" onClick={() => openAt(h.id, m.idx)}>
                    <span className="qst-turn-ref">T{m.idx}</span> <strong>{m.speaker === "you" ? "You" : "Claude"}:</strong> {m.snippet}
                  </button>
                ))}
                {h.match_count > h.matches.length && <span className="qst-muted qst-small">and {h.match_count - h.matches.length} more in this transcript</span>}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <SessionList sessions={shown} shell={shell} />
      )}
    </div>
  );
}

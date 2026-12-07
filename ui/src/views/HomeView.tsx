import { useEffect, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import type { SessionRow } from "../types";
import { PageHead, slot, timeAgo } from "../ui";
import { SessionList } from "./HistoryView";

export function HomeView({ shell }: { shell: Shell }) {
  const api = useApi();
  const [recent, setRecent] = useState<SessionRow[]>([]);
  const [showHidden, setShowHidden] = useState(false);
  useEffect(() => {
    api.sessions().then((r) => setRecent(r.sessions.slice(0, 6)), () => undefined);
  }, [api, shell.version]);

  const visible = shell.spaces.filter((s) => !s.archived);
  const hidden = shell.spaces.filter((s) => s.archived);
  const live = recent.filter((s) => s.status === "live");

  return (
    <div>
      <PageHead title="Practise" sub="Pick a space, choose what kind of conversation you want, and talk it through. You get a report at the end." />
      {live.map((s) => (
        <div key={s.id} className="qst-banner qst-banner-info">
          <span>
            <strong>{s.title}</strong> is still open ({timeAgo(s.started_at)}).
          </span>
          <button className="qst-small qst-push" onClick={() => shell.go("session", s.id)}>
            Rejoin
          </button>
        </div>
      ))}
      <div className="qst-space-grid">
        {visible.map((s) => (
          <article key={s.id} className="qst-card qst-space-card" style={{ ["--sp" as string]: slot(s.color) }}>
            <header>
              <h2>{s.name}</h2>
              <button className="qst-quiet qst-small" onClick={() => shell.go("space", s.id)} aria-label={`Edit ${s.name}`}>
                Edit
              </button>
            </header>
            <p className="qst-muted">{s.description}</p>
            <div className="qst-space-meta qst-muted qst-small">
              {s.session_count ? `${s.session_count} session${s.session_count === 1 ? "" : "s"} · last ${timeAgo(s.last_session_at)}` : "Not used yet"}
              {s.resource_count ? ` · ${s.resource_count} resource${s.resource_count === 1 ? "" : "s"}` : ""}
            </div>
            <button className="qst-primary" onClick={() => shell.go("setup", s.id)}>
              Start
            </button>
          </article>
        ))}
        <article className="qst-card qst-space-card qst-space-new">
          <h2>Your own space</h2>
          <p className="qst-muted">Describe a field in a sentence and Claude sets up the persona, modes and rubric for you to adjust.</p>
          <button onClick={() => shell.go("new-space")}>+ New space</button>
        </article>
      </div>
      {hidden.length > 0 && (
        <p className="qst-mt">
          <button className="qst-link" onClick={() => setShowHidden(!showHidden)}>
            {showHidden ? "Hide" : "Show"} {hidden.length} hidden space{hidden.length === 1 ? "" : "s"}
          </button>
          {showHidden &&
            hidden.map((s) => (
              <button key={s.id} className="qst-chip qst-small" onClick={() => shell.go("space", s.id)}>
                {s.name}
              </button>
            ))}
        </p>
      )}
      {recent.length > 0 && (
        <section className="qst-mt">
          <div className="qst-row qst-label-row">
            <h2>Recent sessions</h2>
            <button className="qst-link" onClick={() => shell.go("history")}>
              All sessions
            </button>
          </div>
          <SessionList sessions={recent} shell={shell} />
        </section>
      )}
    </div>
  );
}

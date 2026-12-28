import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useApi } from "./api";
import type { Catalogue, Space, Status } from "./types";
import { slot } from "./ui";
import { CallView } from "./views/CallView";
import { CovrView } from "./views/CovrView";
import { HistoryView } from "./views/HistoryView";
import { HomeView } from "./views/HomeView";
import { InterviewsView } from "./views/InterviewsView";
import { NewSpaceView } from "./views/NewSpaceView";
import { OneWayView } from "./views/OneWayView";
import { ProgressView } from "./views/ProgressView";
import { ReportView } from "./views/ReportView";
import { SettingsView } from "./views/SettingsView";
import { SetupView } from "./views/SetupView";
import { SpaceView } from "./views/SpaceView";
import { TranscriptView } from "./views/TranscriptView";

export type View = "home" | "history" | "settings" | "new-space" | "space" | "setup" | "session" | "covr" | "progress" | "transcript" | "interviews";

/** Shared across views. `version` bumps whenever data changes (here, or when a background job
 *  finishes, noticed by polling the backend), so every view reloads. */
export interface Shell {
  status: Status | null;
  catalogue: Catalogue | null;
  spaces: Space[];
  version: number;
  changed: () => void;
  go: (view: View, id?: number) => void;
  id: number | null;
  navigate?: (appId: string, path: string) => void;
}

const POLL_MS = 3000;
const LINKED = /^(space|setup|session|covr|progress|transcript|interviews):(\d+)$/;
const PLAIN: View[] = ["home", "history", "progress", "settings", "new-space", "interviews"];
const INTERVIEW_KEY = "interview";

export function App({ navigate, initialView }: { navigate?: (appId: string, path: string) => void; initialView?: string }) {
  const api = useApi();
  const linked = LINKED.exec(initialView ?? "");
  const [view, setView] = useState<View>(() => (linked ? (linked[1] as View) : PLAIN.includes(initialView as View) ? (initialView as View) : "home"));
  const [id, setId] = useState<number | null>(linked ? Number(linked[2]) : null);
  const [status, setStatus] = useState<Status | null>(null);
  const [catalogue, setCatalogue] = useState<Catalogue | null>(null);
  const [spaces, setSpaces] = useState<Space[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const rev = useRef<number | null>(null);
  const active = useRef<string>("");
  const handled = useRef<number | null>(null);

  const changed = useCallback(() => {
    api.status().then((s) => {
      rev.current = s.revision;
      setStatus(s);
    }, () => undefined);
    setVersion((v) => v + 1);
  }, [api]);

  useEffect(() => {
    api.catalogue().then(setCatalogue, () => undefined);
  }, [api]);

  useEffect(() => {
    let alive = true;
    const poll = () =>
      api.status().then(
        (s) => {
          if (!alive) return;
          setError(null);
          setStatus(s);
          const ids = s.jobs.map((j) => j.id).sort().join(",");
          if ((rev.current !== null && s.revision !== rev.current) || (active.current && ids !== active.current)) setVersion((v) => v + 1);
          rev.current = s.revision;
          active.current = ids;
          // `questioner prepare` (Claude Code) asked for a session to be shown.
          if (s.open_session && s.open_session !== handled.current) {
            handled.current = s.open_session;
            setId(s.open_session);
            setView("session");
            setVersion((v) => v + 1);
            api.openSessionDone().catch(() => undefined);
          }
        },
        (e) => alive && setError(String(e?.message ?? e)),
      );
    poll();
    const t = window.setInterval(() => document.visibilityState !== "hidden" && poll(), POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [api]);

  useEffect(() => {
    api.spaces().then((r) => setSpaces(r.spaces), () => undefined);
  }, [api, version]);

  const shell: Shell = useMemo(
    () => ({
      status,
      catalogue,
      spaces,
      version,
      changed,
      go: (v, newId) => {
        setId(newId ?? null);
        setView(v);
      },
      id,
      navigate,
    }),
    [status, catalogue, spaces, version, changed, id, navigate],
  );

  // Interview prep has its own screen (companies, roles, likely questions): "setup" for it goes there.
  const interviewSpace = spaces.find((s) => s.key === INTERVIEW_KEY) ?? null;
  useEffect(() => {
    if (view === "setup" && interviewSpace && id === interviewSpace.id) {
      setView("interviews");
      setId(null);
    }
  }, [view, id, interviewSpace]);

  const visible = spaces.filter((s) => !s.archived);
  const jobs = status?.jobs ?? [];
  const spaceOn = (s: Space) => ((view === "space" || view === "setup") && id === s.id) || (view === "interviews" && s.key === INTERVIEW_KEY);

  return (
    <div className="qst-shell">
      <nav className="qst-nav" aria-label="Questioner">
        <div className="qst-brand">
          <span className="qst-logo" aria-hidden="true">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
              <rect x="9" y="3" width="6" height="11" rx="3" />
              <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
            </svg>
          </span>
          Questioner
        </div>
        <div className="qst-nav-group">
          <button className={view === "home" ? "on" : ""} aria-current={view === "home" ? "page" : undefined} onClick={() => shell.go("home")}>
            Practise
          </button>
          <button className={view === "history" ? "on" : ""} aria-current={view === "history" ? "page" : undefined} onClick={() => shell.go("history")}>
            Past sessions
            {status ? <span className="qst-nav-n">{status.counts.sessions}</span> : null}
          </button>
          <button className={view === "progress" ? "on" : ""} aria-current={view === "progress" ? "page" : undefined} onClick={() => shell.go("progress")}>
            Progress
          </button>
        </div>
        <div className="qst-nav-section">Spaces</div>
        <ul className="qst-nav-spaces" aria-label="Spaces">
          {visible.map((s) => (
            <li key={s.id}>
              <button className={spaceOn(s) ? "on" : ""} onClick={() => shell.go("setup", s.id)} title={s.description}>
                <span className="qst-dot" style={{ background: slot(s.color) }} aria-hidden="true" />
                <span className="qst-nav-name">{s.name}</span>
              </button>
            </li>
          ))}
          <li>
            <button className={view === "new-space" ? "on" : ""} onClick={() => shell.go("new-space")}>
              <span className="qst-nav-plus" aria-hidden="true">+</span>
              <span className="qst-nav-name">New space</span>
            </button>
          </li>
        </ul>
        <div className="qst-nav-group">
          <button className={view === "settings" ? "on" : ""} aria-current={view === "settings" ? "page" : undefined} onClick={() => shell.go("settings")}>
            Settings
          </button>
        </div>
        <div className="qst-nav-foot">
          {jobs.length > 0 && (
            <div className="qst-nav-jobs" role="status">
              {jobs.map((j) => (
                <button key={j.id} className="qst-link-plain" onClick={() => j.session_id && shell.go("session", j.session_id)}>
                  <span className="qst-spinner" aria-hidden="true" /> {j.label}
                </button>
              ))}
            </div>
          )}
          {status && (
            <span className="qst-muted" title="Conversation turns use a fast model; reports use the best one">
              Talk: {status.turn_model.replace(/^claude-/, "")} · Report: {status.report_model.replace(/^claude-/, "")}
            </span>
          )}
        </div>
      </nav>
      <main className="qst-main">
        {error && <div className="qst-banner qst-banner-error">Can't reach the Questioner backend: {error}</div>}
        {!status ? null : (
          <>
            {view === "home" && <HomeView shell={shell} />}
            {view === "history" && <HistoryView shell={shell} />}
            {view === "settings" && <SettingsView shell={shell} />}
            {view === "new-space" && <NewSpaceView shell={shell} />}
            {view === "space" && id != null && <SpaceView key={id} shell={shell} spaceId={id} />}
            {view === "setup" && id != null && id !== interviewSpace?.id && <SetupView key={id} shell={shell} spaceId={id} />}
            {view === "interviews" && <InterviewsView shell={shell} roleId={id} />}
            {view === "session" && id != null && <SessionView key={id} shell={shell} sessionId={id} />}
            {view === "transcript" && id != null && <TranscriptView key={id} shell={shell} sessionId={id} />}
            {view === "progress" && <ProgressView key={id ?? "all"} shell={shell} spaceId={id} />}
            {view === "covr" && id != null && <CovrView key={id} shell={shell} sessionId={id} />}
          </>
        )}
      </main>
    </div>
  );
}

/** A live session shows the call; an ended one shows its report. */
function SessionView({ shell, sessionId }: { shell: Shell; sessionId: number }) {
  const api = useApi();
  const [live, setLive] = useState<boolean | null>(null);
  const [oneWay, setOneWay] = useState(false);
  useEffect(() => {
    api.session(sessionId).then(
      (d) => {
        setOneWay(d.session.mode === "one_way");
        setLive(d.session.status === "live");
      },
      () => setLive(false),
    );
  }, [api, sessionId]);
  if (live === null) return null;
  if (live && oneWay) return <OneWayView shell={shell} sessionId={sessionId} onEnded={() => setLive(false)} />;
  return live ? <CallView shell={shell} sessionId={sessionId} onEnded={() => setLive(false)} /> : <ReportView shell={shell} sessionId={sessionId} onReopen={() => setLive(true)} />;
}

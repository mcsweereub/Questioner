import { useEffect, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import type { CovrApplication, ModeKey, Resource, SessionRow, Space } from "../types";
import { AutoText, ErrorNote, FileButton, PageHead, Spinner, slot } from "../ui";
import { CompanyPanel } from "./CompanyPanel";
import { SessionList } from "./HistoryView";

const DIFFICULTY: { key: "gentle" | "realistic" | "tough"; label: string }[] = [
  { key: "gentle", label: "Gentle" },
  { key: "realistic", label: "Realistic" },
  { key: "tough", label: "Tough" },
];

/** Remembered per space between sessions (localStorage; the module's own origin). */
function lastSetup(spaceId: number): Partial<{ mode: ModeKey; focus: string[]; context: string; length: number; difficulty: string; feedback: string }> {
  try {
    return JSON.parse(localStorage.getItem(`questioner.setup.${spaceId}`) ?? "{}");
  } catch {
    return {};
  }
}

export function SetupView({ shell, spaceId }: { shell: Shell; spaceId: number }) {
  const api = useApi();
  const [space, setSpace] = useState<Space | null>(null);
  const [resources, setResources] = useState<Resource[]>([]);
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const [mode, setMode] = useState<ModeKey | null>(null);
  const [focus, setFocus] = useState<string[]>([]);
  const [extraFocus, setExtraFocus] = useState("");
  const [chosen, setChosen] = useState<number[]>([]);
  const [context, setContext] = useState("");
  const [length, setLength] = useState(6);
  const [difficulty, setDifficulty] = useState<"gentle" | "realistic" | "tough">("realistic");
  const [feedback, setFeedback] = useState<"as_you_go" | "end">("as_you_go");
  const [paste, setPaste] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [covrApps, setCovrApps] = useState<CovrApplication[] | null>(null);
  const [covrApp, setCovrApp] = useState<{ id: number; label: string } | null>(null);
  const [importing, setImporting] = useState(false);
  const [company, setCompany] = useState("");

  useEffect(() => {
    api.covr().then((s) => {
      if (s.available) api.covrApplications().then((r) => setCovrApps(r.applications), () => undefined);
    }, () => undefined);
  }, [api]);

  useEffect(() => {
    api.space(spaceId).then(
      (r) => {
        setSpace(r.space);
        setResources(r.resources);
        setSessions(r.sessions.slice(0, 5));
        if (!loaded) {
          const last = lastSetup(spaceId);
          const m = last.mode && r.space.modes.includes(last.mode) ? last.mode : r.space.default_mode;
          setMode(m);
          setFocus(last.focus ?? []);
          setContext(last.context ?? "");
          setLength(last.length ?? 6);
          setDifficulty((last.difficulty as typeof difficulty) ?? "realistic");
          setFeedback((last.feedback as typeof feedback) ?? "as_you_go");
          setChosen(r.resources.filter((x) => x.use_by_default).map((x) => x.id));
          setLoaded(true);
        }
      },
      (e) => setError(String(e.message ?? e)),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, spaceId, shell.version]);

  if (!space || !mode) return error ? <ErrorNote error={error} /> : null;
  const modeInfo = shell.catalogue?.modes.find((m) => m.key === mode);
  const offered = (shell.catalogue?.modes ?? []).filter((m) => space.modes.includes(m.key));
  const counts = modeInfo?.counts ?? "questions";
  const allFocus = [...space.focus_areas, ...focus.filter((f) => !space.focus_areas.includes(f))];

  const toggle = <T,>(list: T[], v: T) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  const addFocus = () => {
    const f = extraFocus.trim();
    if (f && !focus.includes(f)) setFocus([...focus, f]);
    setExtraFocus("");
  };

  const addResource = async (p: Promise<{ resource: Resource }>) => {
    try {
      const r = await p;
      setResources((rs) => [...rs, r.resource]);
      setChosen((c) => [...c, r.resource.id]);
      setPaste(null);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };

  const fromCovr = async (appId: number) => {
    setImporting(true);
    setError(null);
    try {
      const r = await api.covrImport(spaceId, appId);
      setResources((rs) => [...rs.filter((x) => !r.resources.some((n) => n.id === x.id)), ...r.resources]);
      setChosen((c) => [...c.filter((x) => !r.resources.some((n) => n.id === x)), ...r.resources.map((n) => n.id)]);
      setContext(r.context);
      setCovrApp(r.application);
      setCompany(covrApps?.find((a) => a.id === appId)?.company ?? "");
    } catch (e) {
      setError(String((e as Error).message ?? e));
    } finally {
      setImporting(false);
    }
  };

  const start = async () => {
    setStarting(true);
    setError(null);
    localStorage.setItem(`questioner.setup.${spaceId}`, JSON.stringify({ mode, focus, context, length, difficulty, feedback }));
    try {
      const d = await api.startSession({ space_id: spaceId, mode, focus, resource_ids: chosen, context, length, difficulty, feedback, covr_application_id: covrApp?.id ?? null, covr_label: covrApp?.label ?? "" });
      shell.changed();
      shell.go("session", d.session.id);
    } catch (e) {
      setError(String((e as Error).message ?? e));
      setStarting(false);
    }
  };

  return (
    <div className="qst-setup" style={{ ["--sp" as string]: slot(space.color) }}>
      <PageHead title={space.name} sub={space.description}>
        <button className="qst-quiet" onClick={() => shell.go("space", space.id)}>
          Edit space
        </button>
      </PageHead>
      <ErrorNote error={error} onClose={() => setError(null)} />
      <div className="qst-grid-2">
        <div>
          <section className="qst-card">
            <h2>What kind of conversation?</h2>
            <div className="qst-modes" role="radiogroup" aria-label="Mode">
              {offered.map((m) => (
                <label key={m.key} className={`qst-mode ${mode === m.key ? "on" : ""}`}>
                  <input type="radio" name="mode" checked={mode === m.key} onChange={() => setMode(m.key)} />
                  <span>
                    <strong>{m.name}</strong>
                    <span className="qst-muted qst-small">{m.blurb}</span>
                  </span>
                </label>
              ))}
            </div>
          </section>

          <section className="qst-card">
            <label>
              {space.context_label || "What do you want to focus on? (optional)"}
              <AutoText minRows={2} value={context} onChange={(e) => setContext(e.target.value)} maxLength={2000} />
            </label>
            <h4>Focus areas</h4>
            <p className="qst-muted qst-small">Pick any to steer towards; none picked = Claude chooses.</p>
            <div className="qst-chips">
              {allFocus.map((f) => (
                <button key={f} className={`qst-chip ${focus.includes(f) ? "on" : ""}`} aria-pressed={focus.includes(f)} onClick={() => setFocus(toggle(focus, f))}>
                  {focus.includes(f) ? "✓ " : ""}
                  {f}
                </button>
              ))}
              <span className="qst-inline">
                <input
                  className="qst-small-input"
                  value={extraFocus}
                  placeholder="Add a topic…"
                  maxLength={80}
                  onChange={(e) => setExtraFocus(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && addFocus()}
                />
                {extraFocus.trim() && (
                  <button className="qst-small" onClick={addFocus}>
                    Add
                  </button>
                )}
              </span>
            </div>
          </section>

          <section className="qst-card">
            <div className="qst-form-grid">
              <label>
                {counts === "minutes" ? `About ${length} minutes` : `About ${length} ${mode === "pitch" ? "questions after your pitch" : "questions"}`}
                <input type="range" min={counts === "minutes" ? 5 : 2} max={counts === "minutes" ? 45 : 15} step={1} value={length} onChange={(e) => setLength(Number(e.target.value))} />
              </label>
              <div>
                <span className="qst-label-text">Difficulty</span>
                <div className="qst-seg" role="radiogroup" aria-label="Difficulty">
                  {DIFFICULTY.map((d) => (
                    <button key={d.key} className={difficulty === d.key ? "on" : ""} aria-pressed={difficulty === d.key} onClick={() => setDifficulty(d.key)}>
                      {d.label}
                    </button>
                  ))}
                </div>
              </div>
              {mode === "quiz" && (
                <div>
                  <span className="qst-label-text">Feedback</span>
                  <div className="qst-seg">
                    <button className={feedback === "as_you_go" ? "on" : ""} onClick={() => setFeedback("as_you_go")}>
                      After each answer
                    </button>
                    <button className={feedback === "end" ? "on" : ""} onClick={() => setFeedback("end")}>
                      At the end
                    </button>
                  </div>
                </div>
              )}
            </div>
          </section>
        </div>

        <div>
          {mode === "interview" && covrApps && covrApps.length > 0 && (
            <section className="qst-card">
              <h2>Start from a Covr application</h2>
              <p className="qst-muted qst-small">Practise for a job you're applying to: its advert, the company research and your CV from Covr become resources here.</p>
              <div className="qst-row">
                <select className="qst-grow" value={covrApp?.id ?? ""} disabled={importing} onChange={(e) => e.target.value && fromCovr(Number(e.target.value))} aria-label="Covr application">
                  <option value="">Pick an application…</option>
                  {covrApps.map((a) => (
                    <option key={a.id} value={a.id}>
                      {[a.role, a.company].filter(Boolean).join(" at ") || `Application ${a.id}`}
                    </option>
                  ))}
                </select>
                {importing && <Spinner />}
              </div>
              {covrApp && <p className="qst-small qst-mt">Ready: {covrApp.label}. Answers you send to Covr afterwards default to this application.</p>}
            </section>
          )}
          <CompanyPanel
            spaceId={space.id}
            prominent={mode === "interview"}
            suggest={company}
            onAdded={(res) => {
              setResources((rs) => [...rs.filter((x) => x.id !== res.id), res]);
              setChosen((c) => (c.includes(res.id) ? c : [...c, res.id]));
            }}
          />
          <section className="qst-card">
            <h2>Resources</h2>
            <p className="qst-muted qst-small">What Claude can draw on in this session: a job advert, your CV, notes, a brief.</p>
            {resources.length === 0 && <p className="qst-muted">None yet.</p>}
            <ul className="qst-plain-list">
              {resources.map((r) => (
                <li key={r.id}>
                  <label className="qst-check">
                    <input type="checkbox" checked={chosen.includes(r.id)} onChange={() => setChosen(toggle(chosen, r.id))} />
                    <span className="qst-grow">{r.title}</span>
                    <span className="qst-muted qst-small">{r.chars < 1000 ? `${r.chars} chars` : `${Math.round(r.chars / 1000)}k chars`}</span>
                  </label>
                </li>
              ))}
            </ul>
            {paste === null ? (
              <div className="qst-row qst-mt">
                <button className="qst-small" onClick={() => setPaste("")}>
                  Paste text
                </button>
                <FileButton className="qst-small" accept=".pdf,.docx,.txt,.md" onFile={(f) => addResource(api.uploadResource(space.id, f))}>
                  Upload file
                </FileButton>
              </div>
            ) : (
              <div className="qst-mt">
                <AutoText minRows={5} value={paste} autoFocus placeholder="Paste a job advert, notes…" onChange={(e) => setPaste(e.target.value)} />
                <div className="qst-row qst-mt">
                  <button className="qst-small" disabled={!paste.trim()} onClick={() => addResource(api.addResource(space.id, paste))}>
                    Add
                  </button>
                  <button className="qst-small qst-quiet" onClick={() => setPaste(null)}>
                    Cancel
                  </button>
                </div>
              </div>
            )}
          </section>

          {space.memory && (
            <section className="qst-card">
              <h2>What Claude remembers</h2>
              <p className={`qst-muted qst-small qst-pre-line ${memoryOpen ? "" : "qst-clamp"}`}>{space.memory}</p>
              <button className="qst-link qst-small" onClick={() => setMemoryOpen(!memoryOpen)}>
                {memoryOpen ? "Show less" : "Show all"}
              </button>
            </section>
          )}

          <div className="qst-start">
            <button className="qst-primary qst-big" onClick={start} disabled={starting}>
              {starting ? <Spinner /> : null} Start {modeInfo?.name.toLowerCase() ?? "session"}
            </button>
            <p className="qst-muted qst-small">
              {shell.status?.settings.voice_input
                ? `Claude speaks first. Answer out loud, then press Space (or pause for ${shell.status.settings.auto_end_seconds} s). You can type instead at any time.`
                : "Claude speaks first. Type your answers and press Enter to send."}
            </p>
          </div>
        </div>
      </div>

      {sessions.length > 0 && (
        <section className="qst-mt">
          <h2>Past sessions here</h2>
          <SessionList sessions={sessions} shell={shell} />
        </section>
      )}
    </div>
  );
}

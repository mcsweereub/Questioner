import { useCallback, useEffect, useMemo, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import type { CovrApplication, CovrStatus, Job, SessionDetail } from "../types";
import { AutoText, ErrorNote, JobPanel, PageHead, Spinner, dateTime, slot } from "../ui";

type Row = { question: string; answer: string; include: boolean };

const norm = (w: string) => w.toLowerCase().replace(/[^\p{L}\p{N}']/gu, "");

/** Claude's version with the words that aren't in what you said highlighted, so additions are easy to check. */
function Marked({ text, said }: { text: string; said: Set<string> }) {
  return (
    <p className="qst-reading">
      {text.split(/(\s+)/).map((w, i) => {
        const n = norm(w);
        return n && !said.has(n) ? (
          <mark key={i} className="qst-new-word">
            {w}
          </mark>
        ) : (
          <span key={i}>{w}</span>
        );
      })}
    </p>
  );
}

/** Send to Covr: one row per answer. What you said, Claude's tidied version, your version; then send. */
export function CovrView({ shell, sessionId }: { shell: Shell; sessionId: number }) {
  const api = useApi();
  const [d, setD] = useState<SessionDetail | null>(null);
  const [status, setStatus] = useState<CovrStatus | null>(null);
  const [apps, setApps] = useState<CovrApplication[] | null>(null);
  const [rows, setRows] = useState<Record<number, Row>>({});
  const [scope, setScope] = useState<"general" | "application">("general");
  const [appId, setAppId] = useState<number | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  const load = useCallback(
    () =>
      api.session(sessionId).then(
        (r) => {
          setD(r);
          const running = r.jobs.find((j) => j.kind === "covr-draft" && (j.state === "queued" || j.state === "running"));
          if (running) setJob(running);
        },
        (e) => setError(String(e.message ?? e)),
      ),
    [api, sessionId],
  );
  useEffect(() => {
    load();
  }, [load, shell.version]);
  useEffect(() => {
    api.covr().then((s) => {
      setStatus(s);
      if (s.available) api.covrApplications().then((r) => setApps(r.applications), (e) => setError(String(e.message ?? e)));
    }, () => undefined);
  }, [api]);

  // The session's Covr application (if it started from one) is the default target.
  const fromApp = d?.session.setup.covr_application_id ?? null;
  useEffect(() => {
    if (fromApp) {
      setScope("application");
      setAppId(fromApp);
    }
  }, [fromApp]);

  // Fill the editable rows from the draft (keeping anything already typed).
  const draft = d?.session.covr_draft;
  const rep = d?.session.report;
  const sent = useMemo(() => new Map((d?.covr_exports ?? []).map((e) => [e.item, e])), [d]);
  useEffect(() => {
    if (!draft || !rep) return;
    setRows((old) => {
      const next = { ...old };
      for (const a of draft.answers) {
        if (!next[a.item]) next[a.item] = { question: a.question, answer: a.answer, include: !!rep.items[a.item - 1]?.reusable && !sent.has(a.item) };
      }
      return next;
    });
  }, [draft, rep, sent]);

  if (!d) return error ? <ErrorNote error={error} /> : null;
  const { session, turns, space } = d;
  const byIdx = new Map(turns.map((t) => [t.idx, t]));
  const saidFor = (item: number) =>
    (rep?.items[item - 1]?.turns ?? [])
      .map((i) => byIdx.get(i))
      .filter((t) => t && t.speaker === "you" && t.kind === "speech" && t.text)
      .map((t) => t!.text);

  const write = async () => {
    if (draft && !window.confirm("Write them up again? Your changes to the unsent answers are replaced.")) return;
    setError(null);
    try {
      setRows({});
      setJob((await api.covrDraft(sessionId)).job);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const chosen = (draft?.answers ?? []).filter((a) => rows[a.item]?.include && !sent.has(a.item) && rows[a.item].answer.trim() && rows[a.item].question.trim());
  const send = async () => {
    setSending(true);
    setError(null);
    try {
      await api.covrSend(sessionId, {
        items: chosen.map((a) => ({ item: a.item, question: rows[a.item].question.trim(), answer: rows[a.item].answer.trim() })),
        scope,
        application_id: scope === "application" ? appId : null,
      });
      await load();
      shell.changed();
    } catch (e) {
      setError(String((e as Error).message ?? e));
    } finally {
      setSending(false);
    }
  };
  const set = (item: number, patch: Partial<Row>) => setRows((r) => ({ ...r, [item]: { ...r[item], ...patch } }));
  const appName = (id: number | null) => {
    const a = apps?.find((x) => x.id === id);
    return a ? [a.role, a.company].filter(Boolean).join(" at ") || `Application ${a.id}` : id ? `Application ${id}` : "";
  };

  return (
    <div className="qst-covr" style={{ ["--sp" as string]: slot(space?.color) }}>
      <PageHead title="Send answers to Covr" sub={<>{session.title} · {dateTime(session.started_at)}</>}>
        <button className="qst-quiet" onClick={() => shell.go("session", sessionId)}>
          Back to the report
        </button>
      </PageHead>
      <ErrorNote error={error} onClose={() => setError(null)} />
      <p className="qst-muted">
        Answers you send become facts in Covr's memory, so your cover letters can use them. Claude tidies each answer without adding anything; you have the last word on every line.
      </p>
      {status && !status.available && (
        <div className="qst-banner qst-banner-error">
          <span>{status.reason}</span>
          <button className="qst-small qst-push" onClick={() => shell.go("settings")}>
            Settings
          </button>
        </div>
      )}
      {job && <JobPanel job={job} onEnd={() => (setJob(null), load())} hint="Usually 20 to 40 seconds." />}

      {!draft && !job && (
        <section className="qst-card">
          <p>Claude will write up each answer from your exact words: tidied, in order, and with nothing invented. Details you didn't give are left out (it tells you which would help).</p>
          <button className="qst-primary" onClick={write}>
            Write up my answers
          </button>
        </section>
      )}

      {draft && !job && (
        <>
          <section className="qst-card">
            <h2>Use these answers for</h2>
            <div className="qst-row qst-wrap">
              <label className="qst-check">
                <input type="radio" name="scope" checked={scope === "general"} onChange={() => setScope("general")} />
                Every application
              </label>
              <label className="qst-check">
                <input type="radio" name="scope" checked={scope === "application"} onChange={() => setScope("application")} disabled={!apps?.length} />
                One application
              </label>
              {scope === "application" && (
                <select value={appId ?? ""} onChange={(e) => setAppId(e.target.value ? Number(e.target.value) : null)} aria-label="Covr application">
                  <option value="">Pick an application…</option>
                  {(apps ?? []).map((a) => (
                    <option key={a.id} value={a.id}>
                      {[a.role, a.company].filter(Boolean).join(" at ") || `Application ${a.id}`}
                    </option>
                  ))}
                </select>
              )}
            </div>
            <p className="qst-muted qst-small">
              {scope === "general" ? "Stories about you (achievements, strengths, motivation) usually belong here." : "For answers about this one job or company, such as why you want it."}
            </p>
          </section>

          {draft.answers.map((a) => {
            const row = rows[a.item];
            const done = sent.get(a.item);
            const said = saidFor(a.item);
            const words = new Set(said.join(" ").split(/\s+/).map(norm).filter(Boolean));
            if (!row) return null;
            return (
              <article key={a.item} className={`qst-card qst-covr-row ${row.include && !done ? "on" : ""}`}>
                <header className="qst-row">
                  <label className="qst-check">
                    <input type="checkbox" checked={!!done || row.include} disabled={!!done} onChange={(e) => set(a.item, { include: e.target.checked })} aria-label={`Send answer ${a.item}`} />
                  </label>
                  <span className="qst-item-n">{a.item}</span>
                  <input className="qst-grow qst-covr-q" value={row.question} maxLength={300} disabled={!!done} onChange={(e) => set(a.item, { question: e.target.value })} aria-label="Question" />
                  {done ? (
                    <span className="qst-badge qst-badge-good">
                      Sent{done.scope === "application" ? ` for ${appName(done.application_id)}` : ""}
                    </span>
                  ) : rep?.items[a.item - 1]?.reusable ? (
                    <span className="qst-badge">Worth keeping</span>
                  ) : null}
                </header>
                {done ? (
                  <p className="qst-reading qst-muted">{done.answer}</p>
                ) : (
                  <>
                    <div className="qst-covr-cols">
                      <div>
                        <h4>What you said</h4>
                        <div className="qst-exact qst-covr-said">
                          {said.map((t, i) => (
                            <p key={i}>{t}</p>
                          ))}
                        </div>
                      </div>
                      <div>
                        <h4>Claude's version</h4>
                        <Marked text={a.answer} said={words} />
                        {a.changes && <p className="qst-muted qst-small">{a.changes}</p>}
                      </div>
                    </div>
                    <label className="qst-mt">
                      <span className="qst-row">
                        Your version
                        {row.answer !== a.answer && (
                          <button className="qst-link qst-small" onClick={(e) => (e.preventDefault(), set(a.item, { answer: a.answer }))}>
                            Use Claude's again
                          </button>
                        )}
                      </span>
                      <AutoText minRows={3} value={row.answer} maxLength={4000} onChange={(e) => set(a.item, { answer: e.target.value })} />
                    </label>
                  </>
                )}
              </article>
            );
          })}
          <p className="qst-muted qst-small">Highlighted words in Claude's version aren't in what you said: check each one is true.</p>

          <div className="qst-row qst-sticky-save">
            <button className="qst-primary" onClick={send} disabled={sending || !chosen.length || !status?.available || (scope === "application" && !appId)}>
              {sending ? <Spinner /> : null} Send {chosen.length || ""} {chosen.length === 1 ? "answer" : "answers"} to Covr
            </button>
            {scope === "application" && appId && <span className="qst-muted qst-small">for {appName(appId)}</span>}
            <span className="qst-push" />
            <button className="qst-quiet" onClick={write}>
              Write them up again
            </button>
          </div>
        </>
      )}
    </div>
  );
}

import { useCallback, useEffect, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import type { Delivery as DeliveryStats, Job, ReportItem, SessionDetail, Turn } from "../types";
import { focusTurn } from "../focus";
import { AskPanel } from "./AskPanel";
import { NotesPanel } from "./NotesPanel";
import { ErrorNote, JobPanel, MODE_NAMES, PageHead, Score, Spinner, clock, dateTime, slot } from "../ui";

export function ReportView({ shell, sessionId, onReopen }: { shell: Shell; sessionId: number; onReopen: () => void }) {
  const api = useApi();
  const [d, setD] = useState<SessionDetail | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showTranscript, setShowTranscript] = useState(false);

  const load = useCallback(
    () =>
      api.session(sessionId).then(
        (r) => {
          setD(r);
          const running = r.jobs.find((j) => j.kind === "report" && (j.state === "queued" || j.state === "running"));
          if (running) setJob(running);
        },
        (e) => setError(String(e.message ?? e)),
      ),
    [api, sessionId],
  );
  useEffect(() => {
    load();
  }, [load, shell.version]);

  const onJobEnd = useCallback(() => {
    setJob(null);
    load();
    shell.changed();
  }, [load, shell]);

  if (!d) return error ? <ErrorNote error={error} /> : null;
  const { session, turns, segments, space } = d;
  const rep = session.report;
  const byIdx = new Map(turns.map((t) => [t.idx, t]));
  const answersReport = shell.catalogue?.modes.find((m) => m.key === session.mode)?.report === "answers";
  const keep = rep ? rep.items.filter((it) => it.reusable).length : 0;
  const sentCount = d.covr_exports.length;
  // One-way practice: there's no talking to carry on, only questions not yet reached.
  const unasked = session.setup.one_way ? session.setup.one_way.questions.length - turns.filter((t) => t.kind === "question").length : null;

  const regenerate = async () => {
    setError(null);
    try {
      setJob((await api.rerunReport(sessionId)).job);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const reopen = async () => {
    try {
      await api.reopenSession(sessionId);
      shell.changed();
      onReopen();
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const remove = async () => {
    if (!window.confirm("Delete this session, its transcript and report?")) return;
    await api.deleteSession(sessionId);
    shell.changed();
    if (session.role_id) shell.go("interviews", session.role_id);
    else shell.go(session.space_id ? "setup" : "home", session.space_id ?? undefined);
  };

  return (
    <div className="qst-report" style={{ ["--sp" as string]: slot(space?.color) }}>
      <PageHead
        title={session.title}
        sub={
          <>
            {session.role_id ? (
              <button className="qst-link" onClick={() => shell.go("interviews", session.role_id ?? undefined)}>
                {session.space_name}
              </button>
            ) : (
              session.space_name
            )}{" "}
            · {MODE_NAMES[session.mode]} · {dateTime(session.started_at)}
            {session.setup.context ? ` · ${session.setup.context}` : ""}
          </>
        }
      >
        {rep && <Score value={rep.overall_score} />}
      </PageHead>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {job && <JobPanel job={job} onEnd={onJobEnd} hint="Reports usually take 30 seconds to a minute." />}
      {!job && !rep && session.report_error && (
        <div className="qst-banner qst-banner-error">
          <span>No report: {session.report_error}</span>
          <button className="qst-small qst-push" onClick={regenerate}>
            Try again
          </button>
        </div>
      )}
      {!job && !rep && !session.report_error && (
        <div className="qst-banner">
          <span>This session has no report.</span>
          <button className="qst-small qst-push" onClick={regenerate}>
            Write the report
          </button>
        </div>
      )}

      {rep && (
        <>
          <section className="qst-card qst-summary">
            <p className="qst-lead">{rep.summary}</p>
            <div className="qst-two">
              <div>
                <h4>Strengths</h4>
                <ul className="qst-tight">
                  {rep.strengths.map((s, i) => (
                    <li key={i}>{s}</li>
                  ))}
                </ul>
              </div>
              <div>
                <h4>To improve</h4>
                <ul className="qst-tight">
                  {rep.improvements.map((s, i) => (
                    <li key={i}>{s}</li>
                  ))}
                </ul>
              </div>
            </div>
          </section>

          <div className="qst-grid-2">
            <section className="qst-card">
              <h2>Scores</h2>
              <div className="qst-rubric">
                {rep.rubric.map((r) => (
                  <div key={r.criterion} className="qst-rubric-row">
                    <div className="qst-rubric-head">
                      <strong>{r.criterion}</strong>
                      <span className="num">{r.score}/5</span>
                    </div>
                    <div className="qst-meter" role="meter" aria-valuemin={1} aria-valuemax={5} aria-valuenow={r.score} aria-label={r.criterion}>
                      {[1, 2, 3, 4, 5].map((n) => (
                        <span key={n} className={n <= r.score ? "on" : ""} />
                      ))}
                    </div>
                    <p className="qst-small">{r.comment}</p>
                    {r.evidence && <blockquote className="qst-quote">“{r.evidence}”</blockquote>}
                  </div>
                ))}
              </div>
            </section>
            <section className="qst-card">
              <h2>Delivery</h2>
              <Delivery d={rep.delivery} />
              <h4>Next time</h4>
              <ul className="qst-tight">
                {rep.next_steps.map((s, i) => (
                  <li key={i}>{s}</li>
                ))}
              </ul>
            </section>
          </div>

          {rep.timing && rep.timing.length > 0 && (
            <section className="qst-card">
              <h2>Time used</h2>
              <p className="qst-muted qst-small">From the start of each answer to your last word, against the limit.</p>
              <table className="qst-table qst-bars" aria-label="Time used per answer">
                <tbody>
                  {rep.timing.map((t) => (
                    <tr key={t.turn}>
                      <td>{t.question}</td>
                      <td className="qst-bar-cell">
                        <span className="qst-bar" style={{ width: `${(100 * t.used_seconds) / t.limit_seconds}%` }} />
                      </td>
                      <td className="num qst-nowrap">
                        {clock(t.used_seconds * 1000)} of {clock(t.limit_seconds * 1000)}
                        {t.ran_out ? " · ran out" : ""}
                        {t.answered ? "" : " · no answer"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}

          {rep.items.length > 0 && (
            <section>
              <div className="qst-row qst-label-row">
                <h2 className="qst-section-h">{answersReport ? "Your answers" : "Key moments"}</h2>
                {answersReport && (
                  <button className="qst-small qst-push" onClick={() => shell.go("covr", sessionId)} title="Add your answers to Covr's memory, for cover letters">
                    {sentCount ? `Sent ${sentCount} to Covr · review` : `Send to Covr${keep ? ` (${keep} worth keeping)` : ""}`}
                  </button>
                )}
              </div>
              {rep.items.map((it, i) => (
                <ItemCard key={i} n={i + 1} item={it} byIdx={byIdx} />
              ))}
            </section>
          )}

          {segments.length > 0 && (
            <section className="qst-card">
              <h2>Topics</h2>
              <p className="qst-muted qst-small">The session by topic, ready to keep in MyHub Notes.</p>
              <div className="qst-topics">
                {segments.map((s) => (
                  <div key={s.id} className="qst-topic">
                    <strong>{s.title}</strong>
                    <p className="qst-small">{s.summary}</p>
                    <ul className="qst-tight qst-small">
                      {s.key_points.map((k, i) => (
                        <li key={i}>{k}</li>
                      ))}
                    </ul>
                    <div className="qst-chips">
                      {s.tags.map((t) => (
                        <span key={t} className="qst-badge">
                          {t}
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
              <NotesPanel sessionId={sessionId} segments={segments} exports={d.notes_exports} defaultTopic={session.space_name || "Practice"} onSaved={() => (load(), shell.changed())} />
            </section>
          )}
        </>
      )}

      <AskPanel
        sessionId={sessionId}
        questions={d.questions}
        jobs={d.jobs}
        onChange={() => (load(), shell.changed())}
        onQuote={(turn) => {
          focusTurn(turn);
          shell.go("transcript", sessionId);
        }}
      />

      <section className="qst-card">
        <div className="qst-row qst-label-row">
          <h2>Transcript</h2>
          <span className="qst-row">
            <button className="qst-link" onClick={() => setShowTranscript(!showTranscript)}>
              {showTranscript ? "Hide" : `Show here (${turns.length} turns)`}
            </button>
            <button className="qst-small" onClick={() => shell.go("transcript", sessionId)}>
              Full transcript
            </button>
          </span>
        </div>
        {showTranscript && <Transcript turns={turns} />}
      </section>

      <div className="qst-row qst-mt">
        {unasked !== 0 && <button onClick={reopen}>{unasked === null ? "Carry on talking" : `Answer the remaining ${unasked === 1 ? "question" : `${unasked} questions`}`}</button>}
        {session.role_id ? (
          <button onClick={() => shell.go("interviews", session.role_id ?? undefined)}>Back to this interview's prep</button>
        ) : (
          space && <button onClick={() => shell.go("setup", space.id)}>New session in {space.name}</button>
        )}
        {rep && (
          <button className="qst-quiet" onClick={regenerate} disabled={!!job}>
            {job ? <Spinner /> : null} Rewrite report
          </button>
        )}
        <button className="qst-quiet qst-danger-text qst-push" onClick={remove}>
          Delete session
        </button>
      </div>
    </div>
  );
}

function ItemCard({ n, item, byIdx }: { n: number; item: ReportItem; byIdx: Map<number, Turn> }) {
  const [open, setOpen] = useState(false);
  const said = item.turns.map((i) => byIdx.get(i)).filter((t): t is Turn => !!t && t.speaker === "you" && !!t.text);
  return (
    <article className="qst-card qst-item">
      <header className="qst-item-head">
        <span className="qst-item-n">{n}</span>
        <h3>{item.prompt}</h3>
        {item.reusable && (
          <span className="qst-badge qst-badge-good" title="Says something durable about you: a candidate for Covr's memory">
            Worth keeping
          </span>
        )}
      </header>
      <p className="qst-muted">{item.you_said}</p>
      <div className="qst-two">
        {item.worked && (
          <div className="qst-fb qst-fb-good">
            <h4>What worked</h4>
            <p>{item.worked}</p>
          </div>
        )}
        {item.improve && (
          <div className="qst-fb qst-fb-improve">
            <h4>Improve</h4>
            <p>{item.improve}</p>
          </div>
        )}
      </div>
      {item.stronger_answer && (
        <div className="qst-stronger">
          <h4>A stronger answer, from what you said</h4>
          <p>{item.stronger_answer}</p>
          <p className="qst-muted qst-small">Anything in [brackets] is a detail you didn't give: fill it in with the real one.</p>
        </div>
      )}
      {said.length > 0 && (
        <button className="qst-link qst-small" onClick={() => setOpen(!open)}>
          {open ? "Hide" : "Show"} your exact words
        </button>
      )}
      {open && (
        <div className="qst-exact">
          {said.map((t) => (
            <p key={t.id}>{t.text}</p>
          ))}
        </div>
      )}
    </article>
  );
}

function Delivery({ d }: { d: DeliveryStats }) {
  if (!d.answers) return <p className="qst-muted">No answers to measure.</p>;
  const max = Math.max(...(d.per_answer ?? []).map((a) => a.words), 1);
  return (
    <>
      <dl className="qst-stats">
        <div>
          <dt>Answers</dt>
          <dd>{d.answers}</dd>
        </div>
        <div>
          <dt>Average length</dt>
          <dd>{d.avg_words} words</dd>
        </div>
        <div>
          <dt>Pace</dt>
          <dd>{d.wpm ? `${d.wpm} wpm` : "—"}</dd>
        </div>
        <div>
          <dt>Thinking time</dt>
          <dd>{d.avg_lead_seconds != null ? `${d.avg_lead_seconds} s` : "—"}</dd>
        </div>
        <div>
          <dt>Filler words</dt>
          <dd>{d.fillers ? `${d.fillers} (${d.fillers_per_100}/100)` : "0"}</dd>
        </div>
      </dl>
      {!d.wpm && <p className="qst-muted qst-small">Pace and thinking time are measured from spoken answers; these were typed.</p>}
      {d.avg_lead_seconds != null && <p className="qst-muted qst-small">Thinking time: the average pause before you started speaking, from when the microphone opened.</p>}
      {d.per_answer && d.per_answer.length > 1 && (
        <table className="qst-table qst-bars" aria-label="Words per answer">
          <tbody>
            {d.per_answer.map((a, i) => (
              <tr key={a.turn}>
                <td className="qst-muted qst-nowrap">Answer {i + 1}</td>
                <td className="qst-bar-cell">
                  <span className="qst-bar" style={{ width: `${(100 * a.words) / max}%` }} />
                </td>
                <td className="num">
                  {a.words} words{a.seconds ? ` · ${a.seconds}s` : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function Transcript({ turns }: { turns: Turn[] }) {
  return (
    <div className="qst-transcript qst-transcript-static">
      {turns.map((t) =>
        t.speaker === "you" && t.kind !== "speech" ? (
          <div key={t.id} className="qst-turn-note qst-muted qst-small">
            {t.kind === "hint" ? "You asked for a hint" : t.kind === "skip" ? "You skipped the question" : ""}
          </div>
        ) : t.text ? (
          <div key={t.id} className={`qst-bubble ${t.speaker === "you" ? "mine" : "theirs"}`}>
            <p>{t.text}</p>
          </div>
        ) : null,
      )}
    </div>
  );
}

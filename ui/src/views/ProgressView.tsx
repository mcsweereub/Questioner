import { useEffect, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import { LineChart, type Pt } from "../chart";
import type { Progress, ProgressPoint } from "../types";
import { ErrorNote, MODE_NAMES, PageHead, dateTime, slot } from "../ui";

const shortDate = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });

const DELIVERY: { key: keyof ProgressPoint["delivery"]; name: string; unit: string; note: string }[] = [
  { key: "avg_words", name: "Words per answer", unit: " words", note: "Average answer length." },
  { key: "wpm", name: "Speaking pace", unit: " wpm", note: "Spoken answers only." },
  { key: "fillers_per_100", name: "Filler words", unit: " per 100", note: "um, uh, like, you know…" },
  { key: "avg_lead_seconds", name: "Thinking time", unit: " s", note: "Pause before you start answering." },
];

function niceTicks(max: number): number[] {
  const step = max <= 5 ? 1 : max <= 10 ? 2 : max <= 50 ? 10 : max <= 100 ? 20 : max <= 200 ? 50 : 100;
  const out = [];
  for (let t = 0; ; t += step) {
    out.push(t);
    if (t >= max) break; // the top tick always reaches the highest value
  }
  return out;
}

export function ProgressView({ shell, spaceId }: { shell: Shell; spaceId: number | null }) {
  const api = useApi();
  const [space, setSpace] = useState<number | null>(spaceId);
  const [p, setP] = useState<Progress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [table, setTable] = useState(false);

  useEffect(() => {
    api.progress(space ?? undefined).then(setP, (e) => setError(String(e.message ?? e)));
  }, [api, space, shell.version]);

  const sp = shell.spaces.find((s) => s.id === space);
  const open = (id: number) => shell.go("session", id);
  const pts = p?.points ?? [];
  const series = (get: (q: ProgressPoint) => number | null | undefined): Pt[] =>
    pts.map((q) => ({ id: q.id, y: get(q) ?? null, label: shortDate(q.started_at), title: space ? q.title : `${q.title} · ${q.space_name}` }));
  const s = p?.summary;

  return (
    <div className="qst-progress-page" style={{ ["--sp" as string]: sp ? slot(sp.color) : "var(--qst-accent)" }}>
      <PageHead title="Progress" sub="How your practice is going, from your reports: scores and measured delivery over time.">
        <label className="qst-inline">
          Space
          <select value={space ?? ""} onChange={(e) => setSpace(e.target.value ? Number(e.target.value) : null)}>
            <option value="">All spaces</option>
            {shell.spaces.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        </label>
      </PageHead>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {p && pts.length === 0 && (
        <section className="qst-card">
          <p>No reported sessions {sp ? `in ${sp.name} ` : ""}yet. Progress fills in after each report.</p>
          {sp && (
            <button className="qst-primary" onClick={() => shell.go("setup", sp.id)}>
              Start a session in {sp.name}
            </button>
          )}
        </section>
      )}

      {p && s && pts.length > 0 && (
        <>
          <dl className="qst-tiles">
            <div className="qst-tile">
              <dt>Sessions</dt>
              <dd>{s.sessions}</dd>
            </div>
            <div className="qst-tile">
              <dt>Answers</dt>
              <dd>{s.answers}</dd>
            </div>
            <div className="qst-tile">
              <dt>Time practising</dt>
              <dd>{s.minutes < 60 ? `${s.minutes} min` : `${Math.floor(s.minutes / 60)} h ${s.minutes % 60} min`}</dd>
            </div>
            <div className="qst-tile">
              <dt>Average score</dt>
              <dd>
                {s.avg_score ?? "—"}
                <span className="qst-tile-of">/10</span>
              </dd>
              {s.early_avg != null && s.recent_avg != null && (
                <span className="qst-small qst-muted">
                  {s.early_avg} → {s.recent_avg} (first {s.window} vs latest {s.window})
                </span>
              )}
            </div>
          </dl>

          <section className="qst-card">
            <div className="qst-row qst-label-row">
              <h2>Overall score</h2>
              <button className="qst-link" onClick={() => setTable(!table)}>
                {table ? "Show charts" : "Show as a table"}
              </button>
            </div>
            {table ? (
              <ProgressTable p={p} space={space} onOpen={open} />
            ) : (
              <>
                <LineChart label="Overall score per session, out of 10" points={series((q) => q.score)} min={0} max={10} ticks={[0, 2, 4, 6, 8, 10]} unit="/10" onPick={open} />
                <p className="qst-muted qst-small">Out of 10, per reported session. Click a point to open its report.</p>
              </>
            )}
          </section>

          {!table && space != null && p.criteria.length > 0 && (
            <section>
              <h2 className="qst-section-h">Rubric</h2>
              <div className="qst-multiples">
                {p.criteria.map((c) => (
                  <div key={c} className="qst-card qst-multiple">
                    <h3>{c}</h3>
                    <LineChart label={`${c} score per session, out of 5`} points={series((q) => q.rubric[c])} min={0} max={5} ticks={[0, 1, 2, 3, 4, 5]} unit="/5" height={140} onPick={open} />
                  </div>
                ))}
              </div>
            </section>
          )}
          {!table && space == null && <p className="qst-muted qst-small">Pick a space to see its rubric scores over time: each space has its own rubric.</p>}

          {!table && (
            <section>
              <h2 className="qst-section-h">Delivery</h2>
              <div className="qst-multiples">
                {DELIVERY.map((d) => {
                  const vals = pts.map((q) => q.delivery[d.key]).filter((v): v is number => v != null);
                  const top = Math.max(...vals, 1);
                  const ticks = niceTicks(top);
                  return (
                    <div key={d.key} className="qst-card qst-multiple">
                      <h3>{d.name}</h3>
                      {vals.length ? (
                        <LineChart label={`${d.name} per session`} points={series((q) => q.delivery[d.key])} min={0} max={ticks[ticks.length - 1]} ticks={ticks} unit={d.unit} height={140} onPick={open} />
                      ) : (
                        <p className="qst-muted qst-small qst-chart-empty">No data yet: measured from spoken answers.</p>
                      )}
                      <p className="qst-muted qst-small">{d.note}</p>
                    </div>
                  );
                })}
              </div>
            </section>
          )}

          {p.latest && (p.latest.improvements.length > 0 || p.latest.next_steps.length > 0) && (
            <section className="qst-card">
              <h2>From your latest report</h2>
              <p className="qst-muted qst-small">
                <button className="qst-link" onClick={() => open(p.latest!.id)}>
                  {p.latest.title}
                </button>{" "}
                · {dateTime(p.latest.started_at)}
              </p>
              <div className="qst-two">
                <div>
                  <h4>To improve</h4>
                  <ul className="qst-tight">
                    {p.latest.improvements.map((x, i) => (
                      <li key={i}>{x}</li>
                    ))}
                  </ul>
                </div>
                <div>
                  <h4>Next time</h4>
                  <ul className="qst-tight">
                    {p.latest.next_steps.map((x, i) => (
                      <li key={i}>{x}</li>
                    ))}
                  </ul>
                </div>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}

function ProgressTable({ p, space, onOpen }: { p: Progress; space: number | null; onOpen: (id: number) => void }) {
  const crit = space != null ? p.criteria : [];
  return (
    <div className="qst-table-wrap">
      <table className="qst-table">
        <thead>
          <tr>
            <th>Session</th>
            <th>Date</th>
            <th className="num">Score</th>
            {crit.map((c) => (
              <th key={c} className="num">
                {c}
              </th>
            ))}
            <th className="num">Words/answer</th>
            <th className="num">Pace</th>
            <th className="num">Fillers/100</th>
            <th className="num">Thinking</th>
          </tr>
        </thead>
        <tbody>
          {[...p.points].reverse().map((q) => (
            <tr key={q.id}>
              <td>
                <button className="qst-link" onClick={() => onOpen(q.id)}>
                  {q.title}
                </button>
                <div className="qst-muted qst-small">
                  {q.space_name} · {MODE_NAMES[q.mode]}
                </div>
              </td>
              <td className="qst-nowrap">{dateTime(q.started_at)}</td>
              <td className="num">{q.score ?? "—"}</td>
              {crit.map((c) => (
                <td key={c} className="num">
                  {q.rubric[c] ?? "—"}
                </td>
              ))}
              <td className="num">{q.delivery.avg_words ?? "—"}</td>
              <td className="num">{q.delivery.wpm ?? "—"}</td>
              <td className="num">{q.delivery.fillers_per_100 ?? "—"}</td>
              <td className="num">{q.delivery.avg_lead_seconds != null ? `${q.delivery.avg_lead_seconds} s` : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

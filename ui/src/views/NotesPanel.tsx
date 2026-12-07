import { useEffect, useState } from "react";
import { useApi } from "../api";
import type { NotesExport, NotesStatus, Segment } from "../types";
import { ErrorNote, Spinner } from "../ui";

/** Save to Notes: each topic of the session (or the whole session) goes to a MyHub note as a new section. */
export function NotesPanel({ sessionId, segments, exports, defaultTopic, onSaved }: { sessionId: number; segments: Segment[]; exports: NotesExport[]; defaultTopic: string; onSaved: () => void }) {
  const api = useApi();
  const [st, setSt] = useState<NotesStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [whole, setWhole] = useState(false);
  const [wholeTopic, setWholeTopic] = useState(defaultTopic);
  const [rows, setRows] = useState<Record<number, { on: boolean; topic: string }>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const savedSeg = new Map(exports.filter((e) => e.segment_idx != null).map((e) => [e.segment_idx!, e.topic]));
  const savedWhole = exports.filter((e) => e.segment_idx == null);

  useEffect(() => {
    if (open && !st) api.notes().then(setSt, (e) => setError(String(e.message ?? e)));
  }, [api, open, st]);
  useEffect(() => {
    setRows((r) => {
      const next = { ...r };
      for (const s of segments) next[s.idx] ??= { on: !savedSeg.has(s.idx), topic: defaultTopic };
      return next;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [segments, defaultTopic]);

  const items = whole
    ? wholeTopic.trim()
      ? [{ segment_idx: null, topic: wholeTopic.trim() }]
      : []
    : segments.filter((s) => rows[s.idx]?.on && rows[s.idx].topic.trim()).map((s) => ({ segment_idx: s.idx, topic: rows[s.idx].topic.trim() }));

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.saveNotes(sessionId, items);
      setRows((r) => Object.fromEntries(Object.entries(r).map(([k, v]) => [k, { ...v, on: false }])));
      onSaved();
    } catch (e) {
      setError(String((e as Error).message ?? e));
    } finally {
      setBusy(false);
    }
  };

  const saved = exports.length > 0 && (
    <p className="qst-small qst-muted">
      Saved to Notes: {[...new Set(exports.map((e) => e.topic))].join(", ")}.
    </p>
  );
  if (!open)
    return (
      <div className="qst-row qst-mt">
        <button className="qst-small" onClick={() => setOpen(true)}>
          Save to Notes
        </button>
        {saved}
      </div>
    );
  return (
    <div className="qst-notes-panel qst-mt">
      <ErrorNote error={error} onClose={() => setError(null)} />
      {st && !st.available ? (
        <p className="qst-muted">{st.reason}</p>
      ) : (
        <>
          <datalist id="qst-note-topics">
            {(st?.topics ?? []).map((t) => (
              <option key={t} value={t} />
            ))}
          </datalist>
          <div className="qst-row qst-wrap">
            <label className="qst-check">
              <input type="radio" checked={!whole} onChange={() => setWhole(false)} />
              Each topic as its own section
            </label>
            <label className="qst-check">
              <input type="radio" checked={whole} onChange={() => setWhole(true)} />
              The whole session as one section
            </label>
          </div>
          <p className="qst-muted qst-small">Each section is added to the note you name (a topic note in MyHub Notes; it's created if it doesn't exist).</p>
          {whole ? (
            <label>
              Note
              <input value={wholeTopic} list="qst-note-topics" maxLength={120} onChange={(e) => setWholeTopic(e.target.value)} />
              {savedWhole.length > 0 && <span className="qst-small qst-muted">Already saved to {savedWhole.map((e) => e.topic).join(", ")}.</span>}
            </label>
          ) : (
            <ul className="qst-plain-list">
              {segments.map((s) => (
                <li key={s.idx} className="qst-row qst-note-row">
                  <label className="qst-check qst-grow">
                    <input type="checkbox" checked={!!rows[s.idx]?.on} onChange={(e) => setRows((r) => ({ ...r, [s.idx]: { ...r[s.idx], on: e.target.checked } }))} />
                    <span>
                      {s.title}
                      {savedSeg.has(s.idx) && <span className="qst-small qst-muted"> · saved to {savedSeg.get(s.idx)}</span>}
                    </span>
                  </label>
                  <span className="qst-muted qst-small">to</span>
                  <input
                    className="qst-note-topic"
                    value={rows[s.idx]?.topic ?? ""}
                    list="qst-note-topics"
                    maxLength={120}
                    aria-label={`Note for ${s.title}`}
                    onChange={(e) => setRows((r) => ({ ...r, [s.idx]: { ...r[s.idx], topic: e.target.value } }))}
                  />
                </li>
              ))}
            </ul>
          )}
          <div className="qst-row qst-mt">
            <button className="qst-primary qst-small" disabled={busy || !items.length || !st} onClick={save}>
              {busy ? <Spinner /> : null} Save {items.length > 1 ? `${items.length} sections` : "to Notes"}
            </button>
            <button className="qst-quiet qst-small" onClick={() => setOpen(false)}>
              Close
            </button>
            {saved}
          </div>
        </>
      )}
    </div>
  );
}

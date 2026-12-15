import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import { takeFocus } from "../focus";
import type { Job, SessionDetail, Turn } from "../types";
import { ErrorNote, JobPanel, MODE_NAMES, PageHead, dateTime, slot } from "../ui";
import { AskPanel } from "./AskPanel";

/** "m:ss" from the session's start. */
function offset(start: string, at: string): string {
  const s = Math.round((Date.parse(at) - Date.parse(start)) / 1000);
  if (!Number.isFinite(s) || s < 0) return "";
  return s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

const wordCount = (t: string) => (t.match(/[\p{L}\p{N}']+/gu) ?? []).length;

/** The text with every search term highlighted. */
function Marked({ text, terms }: { text: string; terms: string[] }) {
  if (!terms.length) return <>{text}</>;
  const rx = new RegExp(`(${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
  return (
    <>
      {text.split(rx).map((part, i) =>
        i % 2 ? (
          <mark key={i} className="qst-hit">
            {part}
          </mark>
        ) : (
          <Fragment key={i}>{part}</Fragment>
        ),
      )}
    </>
  );
}

/** The text with Claude's fixes marked (hover shows what the speech model heard) and search terms highlighted. */
function FixedText({ t, terms }: { t: Turn; terms: string[] }) {
  const fixes = t.fixes ?? [];
  if (!fixes.length) return <Marked text={t.text} terms={terms} />;
  const parts: { text: string; fix?: { heard: string; why: string } }[] = [];
  let rest = t.text;
  for (const f of fixes) {
    const i = rest.indexOf(f.meant);
    if (i < 0) continue;
    parts.push({ text: rest.slice(0, i) }, { text: f.meant, fix: f });
    rest = rest.slice(i + f.meant.length);
  }
  parts.push({ text: rest });
  return (
    <>
      {parts.map((p, i) =>
        p.fix ? (
          <span key={i} className="qst-fixed" title={`Speech recognition heard “${p.fix.heard}”${p.fix.why ? ` (${p.fix.why})` : ""}`}>
            <Marked text={p.text} terms={terms} />
          </span>
        ) : (
          <Marked key={i} text={p.text} terms={terms} />
        ),
      )}
    </>
  );
}

let audioCtx: AudioContext | null = null;
let playing: AudioBufferSourceNode | null = null;

export function TranscriptView({ shell, sessionId }: { shell: Shell; sessionId: number }) {
  const api = useApi();
  const [d, setD] = useState<SessionDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [find, setFind] = useState("");
  const [flash, setFlash] = useState<number | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [playingId, setPlayingId] = useState<number | null>(null);
  const [addedWords, setAddedWords] = useState<string[]>([]);
  const focus = useRef<number | null>(takeFocus());

  const load = useCallback(() => api.session(sessionId).then(setD, (e) => setError(String(e.message ?? e))), [api, sessionId]);
  useEffect(() => {
    load();
  }, [load, shell.version]);

  const show = useCallback((idx: number) => {
    const el = document.getElementById(`qst-turn-${idx}`);
    if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    setFlash(idx);
    window.setTimeout(() => setFlash((f) => (f === idx ? null : f)), 2200);
  }, []);
  useEffect(() => {
    if (d && focus.current != null) {
      const t = focus.current;
      focus.current = null;
      window.setTimeout(() => show(t), 60);
    }
  }, [d, show]);

  if (!d) return error ? <ErrorNote error={error} /> : null;
  const { session, turns, space } = d;
  const terms = find.toLowerCase().split(/\s+/).filter((t) => t.length > 1);
  const hits = terms.length ? turns.filter((t) => terms.some((x) => t.text.toLowerCase().includes(x))) : [];
  const yours = turns.filter((t) => t.speaker === "you" && t.kind === "speech" && t.text);
  const totalWords = yours.reduce((n, t) => n + wordCount(t.text), 0);
  const name = shell.status?.settings.name || "You";

  const save = async () => {
    setError(null);
    try {
      setSaved((await api.saveTranscript(sessionId)).path);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const runJob = async (p: Promise<{ job: Job }>) => {
    setError(null);
    try {
      setJob((await p).job);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const undo = async (turnId: number, n: number) => {
    try {
      await api.undoFix(turnId, n);
      load();
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const addWord = async (word: string) => {
    try {
      const s = (await api.settings()).settings;
      const have = s.my_words.split(/[,\n;]+/).map((w) => w.trim().toLowerCase());
      if (!have.includes(word.toLowerCase())) await api.saveSettings({ my_words: (s.my_words.trim() ? s.my_words.trim() + "\n" : "") + word });
      setAddedWords((a) => [...a, word]);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const play = async (turnId: number) => {
    try {
      playing?.stop();
      if (playingId === turnId) {
        setPlayingId(null);
        return;
      }
      audioCtx ??= new AudioContext();
      if (audioCtx.state === "suspended") await audioCtx.resume();
      const buf = await audioCtx.decodeAudioData(await api.turnAudio(turnId));
      const src = audioCtx.createBufferSource();
      src.buffer = buf;
      src.connect(audioCtx.destination);
      src.onended = () => setPlayingId((p) => (p === turnId ? null : p));
      playing = src;
      setPlayingId(turnId);
      src.start();
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const audioTurns = new Set(d.audio_turns ?? []);
  const fixCount = yours.reduce((n, t) => n + (t.fixes?.length ?? 0), 0);

  const copy = async () => {
    const text = turns
      .filter((t) => t.text)
      .map((t) => `${t.speaker === "claude" ? "Claude" : name}: ${t.text}`)
      .join("\n\n");
    try {
      await navigator.clipboard.writeText(`${session.title}\n\n${text}\n`);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setError("Couldn't copy here: use Save as a file instead.");
    }
  };

  return (
    <div className="qst-transcript-page" style={{ ["--sp" as string]: slot(space?.color) }}>
      <PageHead
        title={session.title}
        sub={
          <>
            Transcript · {session.space_name} · {MODE_NAMES[session.mode]} · {dateTime(session.started_at)}
            {session.setup.context ? ` · ${session.setup.context}` : ""}
          </>
        }
      >
        <button className="qst-quiet" onClick={() => shell.go("session", sessionId)}>
          {session.status === "live" ? "Back to the call" : "Report"}
        </button>
      </PageHead>
      <ErrorNote error={error} onClose={() => setError(null)} />

      <div className="qst-transcript-layout">
        <div>
          <section className="qst-card">
            <div className="qst-row qst-wrap qst-transcript-tools">
              <input type="search" className="qst-grow" value={find} placeholder="Find in this transcript…" aria-label="Find in this transcript" onChange={(e) => setFind(e.target.value)} />
              {terms.length > 0 && (
                <span className="qst-muted qst-small">
                  {hits.length} {hits.length === 1 ? "turn" : "turns"}
                  {hits.length > 0 && (
                    <>
                      {" · "}
                      {hits.slice(0, 8).map((h) => (
                        <button key={h.id} className="qst-link qst-small" onClick={() => show(h.idx)}>
                          T{h.idx}{" "}
                        </button>
                      ))}
                    </>
                  )}
                </span>
              )}
              <span className="qst-push" />
              <button className="qst-small" onClick={save}>
                Save as a file
              </button>
              <button className="qst-small qst-quiet" onClick={copy}>
                {copied ? "Copied" : "Copy text"}
              </button>
            </div>
            {saved && (
              <div className="qst-banner qst-banner-good qst-mt">
                <span>Saved to {saved}</span>
                <button className="qst-small qst-push" onClick={() => api.openPath(saved).catch((e) => setError(String(e.message ?? e)))}>
                  Open
                </button>
                <button className="qst-small" onClick={() => api.openPath(saved, true).catch((e) => setError(String(e.message ?? e)))}>
                  Show in folder
                </button>
              </div>
            )}
            <p className="qst-muted qst-small qst-mt">
              {turns.length} turns · {yours.length} {yours.length === 1 ? "answer" : "answers"} from you, {totalWords} words. Times are from the start of the session.
              {fixCount > 0 && ` ${fixCount} mis-heard ${fixCount === 1 ? "word was" : "words were"} fixed by Claude (underlined; hover to see what was heard).`}
            </p>
            {session.status !== "live" && yours.some((t) => t.spoken) && (
              <div className="qst-row qst-wrap qst-mt">
                <button className="qst-small" disabled={!!job} onClick={() => runJob(api.fixTranscript(sessionId))}>
                  Fix mis-heard words
                </button>
                {audioTurns.size > 0 && (
                  <button className="qst-small" disabled={!!job} onClick={() => runJob(api.recheckTranscript(sessionId))}>
                    Listen to my answers again
                  </button>
                )}
                <span className="qst-muted qst-small">
                  {audioTurns.size > 0 ? "Recordings are kept for this session, on this PC." : "No recordings are kept for this session: fixes work from the text."}
                </span>
              </div>
            )}
            {job && (
              <div className="qst-mt">
                <JobPanel
                  job={job}
                  hint={job.kind === "recheck" ? "The big speech model takes a while on this PC; the transcript updates when it's done." : undefined}
                  onEnd={(j) => {
                    setJob(null);
                    if (j.state === "done") load();
                    else if (j.error) setError(j.error);
                  }}
                />
              </div>
            )}
          </section>

          <div className="qst-transcript-full">
            {turns.map((t) => (
              <TurnRow
                key={t.id}
                t={t}
                start={session.started_at}
                name={name}
                terms={terms}
                flash={flash === t.idx}
                hasAudio={audioTurns.has(t.id)}
                playing={playingId === t.id}
                onPlay={() => play(t.id)}
                onUndo={(n) => undo(t.id, n)}
                onAddWord={addWord}
                added={addedWords}
              />
            ))}
            {turns.length === 0 && <p className="qst-muted">Nothing was said in this session.</p>}
          </div>
        </div>

        <aside className="qst-transcript-side">
          <AskPanel sessionId={sessionId} questions={d.questions} jobs={d.jobs} onChange={() => (load(), shell.changed())} onQuote={show} />
        </aside>
      </div>
    </div>
  );
}

type RowProps = {
  t: Turn;
  start: string;
  name: string;
  terms: string[];
  flash: boolean;
  hasAudio?: boolean;
  playing?: boolean;
  onPlay?: () => void;
  onUndo?: (n: number) => void;
  onAddWord?: (w: string) => void;
  added?: string[];
};

function TurnRow({ t, start, name, terms, flash, hasAudio, playing, onPlay, onUndo, onAddWord, added = [] }: RowProps) {
  const at = offset(start, t.created_at);
  if (t.speaker === "you" && t.kind !== "speech")
    return (
      <div id={`qst-turn-${t.idx}`} className="qst-turn-note qst-muted qst-small">
        {at && <span className="num">{at} · </span>}
        {t.kind === "hint" ? "You asked for a hint" : t.kind === "skip" ? "You skipped the question" : ""}
      </div>
    );
  if (!t.text) return null;
  const mine = t.speaker === "you";
  return (
    <div id={`qst-turn-${t.idx}`} className={`qst-tturn ${mine ? "mine" : "theirs"} ${flash ? "flash" : ""}`}>
      <div className="qst-tturn-head qst-small">
        <strong>{mine ? name : "Claude"}</strong>
        <span className="qst-muted num">T{t.idx}</span>
        {at && <span className="qst-muted num">{at}</span>}
        {mine && (
          <span className="qst-muted">
            {wordCount(t.text)} words
            {t.audio_ms ? ` · ${Math.round(t.audio_ms / 1000)} s` : ""}
            {t.lead_ms != null ? ` · ${(t.lead_ms / 1000).toFixed(1)} s to start` : ""}
            {t.spoken ? "" : " · typed"}
            {t.edited ? " · corrected" : ""}
            {t.heard_by ? ` · heard by ${t.heard_by}` : ""}
          </span>
        )}
        {hasAudio && (
          <button className="qst-link qst-small qst-push" onClick={onPlay} aria-label={playing ? "Stop playing" : "Play this answer"}>
            {playing ? "■ Stop" : "▶ Play"}
          </button>
        )}
      </div>
      <p>{mine ? <FixedText t={t} terms={terms} /> : <Marked text={t.text} terms={terms} />}</p>
      {mine && (t.fixes?.length ?? 0) > 0 && (
        <ul className="qst-fix-list qst-small">
          {t.fixes!.map((f, n) => (
            <li key={n}>
              <span className="qst-muted">heard</span> “{f.heard}” <span className="qst-muted">→</span> “{f.meant}”
              {f.why && <span className="qst-muted"> · {f.why}</span>}
              <button className="qst-link qst-small" onClick={() => onUndo?.(n)}>
                Undo
              </button>
              {added.includes(f.meant) ? (
                <span className="qst-muted"> · in My words</span>
              ) : (
                <button className="qst-link qst-small" title="Speech recognition will expect this from now on" onClick={() => onAddWord?.(f.meant)}>
                  Add to My words
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

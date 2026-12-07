import { useCallback, useEffect, useRef, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import { Speaker } from "../speech";
import type { Session, Space, Turn, TurnEvent } from "../types";
import { AutoText, ErrorNote, MODE_NAMES, Spinner, slot } from "../ui";

type Phase = "loading" | "thinking" | "streaming" | "you";

function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function CallView({ shell, sessionId, onEnded }: { shell: Shell; sessionId: number; onEnded: () => void }) {
  const api = useApi();
  const [session, setSession] = useState<Session | null>(null);
  const [space, setSpace] = useState<Space | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [stream, setStream] = useState("");
  const [phase, setPhase] = useState<Phase>("loading");
  const [speaking, setSpeaking] = useState(false);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [closed, setClosed] = useState(false); // Claude wrapped the session up
  const [ending, setEnding] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const settings = shell.status?.settings;
  const [voiceOn, setVoiceOn] = useState(settings?.speak_replies ?? true);
  const speaker = useRef(new Speaker());
  const input = useRef<HTMLTextAreaElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const started = useRef(false);

  useEffect(() => {
    const sp = speaker.current;
    sp.voice = settings?.voice ?? "";
    sp.rate = settings?.speech_rate ?? 1;
    sp.enabled = voiceOn;
    sp.onStart = () => setSpeaking(true);
    sp.onIdle = () => setSpeaking(false);
  }, [settings?.voice, settings?.speech_rate, voiceOn]);

  useEffect(() => {
    const sp = speaker.current;
    return () => sp.cancel();
  }, []);

  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [turns.length, stream]);

  const run = useCallback(
    async (body: { kind?: string; text?: string; spoken?: boolean; audio_ms?: number }) => {
      speaker.current.cancel();
      setError(null);
      setPhase("thinking");
      setStream("");
      const onEvent = (e: TurnEvent) => {
        if (e.type === "user") setTurns((t) => [...t, e.turn]);
        else if (e.type === "delta") {
          setPhase("streaming");
          setStream((s) => s + e.text);
          speaker.current.feed(e.text);
        } else if (e.type === "done") {
          speaker.current.flush();
          setTurns((t) => [...t, e.turn]);
          setStream("");
          if (e.ended) setClosed(true);
          setPhase("you");
        } else if (e.type === "error") {
          speaker.current.flush();
          if (e.turn) setTurns((t) => [...t, e.turn!]);
          setStream("");
          setError(e.message);
          setPhase("you");
        }
      };
      try {
        await api.turn(sessionId, body, onEvent);
      } catch (e) {
        setError(String((e as Error).message ?? e));
        setStream("");
      }
      setPhase("you");
      window.setTimeout(() => input.current?.focus(), 0);
    },
    [api, sessionId],
  );

  // Load the session; open it if nothing has been said yet.
  useEffect(() => {
    let alive = true;
    const load = () =>
      api.session(sessionId).then((d) => {
        if (!alive) return;
        setSession(d.session);
        setSpace(d.space);
        setTurns(d.turns);
        if (d.busy) {
          setPhase("thinking"); // a turn is still finishing (e.g. after a reload): check again shortly
          window.setTimeout(load, 1500);
          return;
        }
        if (d.turns.length === 0 && !started.current) {
          started.current = true;
          run({ kind: "start" });
        } else setPhase("you");
      }, (e) => alive && setError(String(e.message ?? e)));
    load();
    return () => {
      alive = false;
    };
  }, [api, sessionId, run]);

  const send = () => {
    const text = draft.trim();
    if (!text || phase === "thinking" || phase === "streaming") return;
    setDraft("");
    run({ text });
  };

  const end = async (report: boolean) => {
    setEnding(true);
    speaker.current.cancel();
    try {
      await api.endSession(sessionId, report);
      shell.changed();
      onEnded();
    } catch (e) {
      setError(String((e as Error).message ?? e));
      setEnding(false);
    }
  };

  const saveEdit = async () => {
    if (!editing) return;
    try {
      const r = await api.correctTurn(editing.id, editing.text);
      setTurns((ts) => ts.map((t) => (t.id === r.turn.id ? r.turn : t)));
      setEditing(null);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };

  if (!session) return error ? <ErrorNote error={error} /> : null;
  const busy = phase === "thinking" || phase === "streaming" || phase === "loading";
  const answered = turns.some((t) => t.speaker === "you" && t.kind === "speech");
  const lastClaude = [...turns].reverse().find((t) => t.speaker === "claude" && t.text);
  const lastFailed = turns.length > 0 && turns[turns.length - 1].speaker === "claude" && !!turns[turns.length - 1].error;
  const status = phase === "thinking" ? "Claude is thinking…" : phase === "streaming" || speaking ? "Claude is speaking" : phase === "loading" ? "Connecting…" : "Your turn";

  return (
    <div className="qst-call" style={{ ["--sp" as string]: slot(space?.color) }}>
      <header className="qst-call-head">
        <div>
          <h1>{session.space_name}</h1>
          <p className="qst-muted">
            {MODE_NAMES[session.mode]}
            {session.setup.context ? ` · ${session.setup.context}` : ""}
          </p>
        </div>
        <div className="qst-call-state" aria-live="polite">
          <span className={`qst-pulse ${busy || speaking ? "on" : ""}`} aria-hidden="true" />
          <span>{status}</span>
          <span className="qst-muted num">{clock(now - new Date(session.started_at).getTime())}</span>
        </div>
      </header>

      <div className="qst-transcript" aria-label="Transcript">
        {turns.map((t) => {
          if (t.speaker === "you" && (t.kind === "hint" || t.kind === "skip")) {
            return (
              <div key={t.id} className="qst-turn-note qst-muted qst-small">
                {t.kind === "hint" ? "You asked for a hint" : "You skipped the question"}
              </div>
            );
          }
          if (t.speaker === "claude" && !t.text && t.error) {
            return (
              <div key={t.id} className="qst-turn-note qst-error-text">
                Claude's reply didn't come through: {t.error}
              </div>
            );
          }
          const mine = t.speaker === "you";
          return (
            <div key={t.id} className={`qst-bubble ${mine ? "mine" : "theirs"}`}>
              {editing?.id === t.id ? (
                <div className="qst-bubble-edit">
                  <AutoText minRows={2} value={editing.text} onChange={(e) => setEditing({ id: t.id, text: e.target.value })} autoFocus />
                  <div className="qst-row">
                    <button className="qst-small" onClick={saveEdit} disabled={!editing.text.trim()}>
                      Save
                    </button>
                    <button className="qst-small qst-quiet" onClick={() => setEditing(null)}>
                      Cancel
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <p>{t.text}</p>
                  {t.error && <p className="qst-error-text">Cut off: {t.error}</p>}
                  {mine && (
                    <button className="qst-bubble-act qst-link" onClick={() => setEditing({ id: t.id, text: t.text })} title="Correct what was transcribed">
                      {t.edited ? "edited · " : ""}correct
                    </button>
                  )}
                </>
              )}
            </div>
          );
        })}
        {(phase === "thinking" || stream) && (
          <div className="qst-bubble theirs live">
            {stream ? <p>{stream}</p> : <p className="qst-typing" aria-label="Claude is thinking"><span /><span /><span /></p>}
          </div>
        )}
        <div ref={bottom} />
      </div>

      <ErrorNote error={error} onClose={() => setError(null)} />
      {lastFailed && !busy && (
        <div className="qst-banner">
          <span>The last reply failed.</span>
          <button className="qst-small qst-push" onClick={() => run({ kind: "retry" })}>
            Try again
          </button>
        </div>
      )}
      {closed && !busy && (
        <div className="qst-banner qst-banner-info">
          <span>Claude has wrapped up the session.</span>
          <button className="qst-primary qst-small qst-push" onClick={() => end(true)} disabled={ending}>
            End and get my report
          </button>
        </div>
      )}

      <div className="qst-composer">
        <AutoText
          textRef={input}
          minRows={2}
          value={draft}
          placeholder={busy ? "Wait for Claude to finish…" : "Type your answer. Enter sends, Shift+Enter for a new line."}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send();
            } else if (e.key === "Escape") speaker.current.cancel();
          }}
          aria-label="Your answer"
          autoFocus
        />
        <div className="qst-composer-bar">
          <button className="qst-primary" onClick={send} disabled={busy || !draft.trim()}>
            Send
          </button>
          <button onClick={() => run({ kind: "hint" })} disabled={busy} title="A nudge without the answer">
            Hint
          </button>
          <button onClick={() => run({ kind: "skip" })} disabled={busy}>
            Skip
          </button>
          {lastClaude && speaker.current.available && (
            <button className="qst-quiet" onClick={() => (speaking ? speaker.current.cancel() : speaker.current.say(lastClaude.text))} title="Esc stops speech">
              {speaking ? "Stop speaking" : "Repeat"}
            </button>
          )}
          <label className="qst-check qst-small">
            <input
              type="checkbox"
              checked={voiceOn}
              onChange={(e) => {
                setVoiceOn(e.target.checked);
                if (!e.target.checked) speaker.current.cancel();
              }}
            />
            Read aloud
          </label>
          <span className="qst-push" />
          {!closed && answered && (
            <button className="qst-quiet" onClick={() => run({ kind: "wrap" })} disabled={busy} title="Ask Claude to close the session naturally">
              Wrap up
            </button>
          )}
          <button
            onClick={() => (answered ? end(true) : window.confirm("You haven't answered anything yet. End without a report?") && end(false))}
            disabled={ending || phase === "thinking" || phase === "streaming"}
          >
            {ending ? <Spinner /> : null} End session
          </button>
        </div>
      </div>
    </div>
  );
}

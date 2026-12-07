import { useCallback, useEffect, useRef, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import { useRecorder } from "../recorder";
import { Speaker } from "../speech";
import type { Session, Space, Turn, TurnEvent, VoiceInfo } from "../types";
import { AutoText, ErrorNote, MODE_NAMES, Spinner, slot } from "../ui";

type Phase = "loading" | "thinking" | "streaming" | "you";
type TurnBody = { kind?: string; text?: string; spoken?: boolean; audio_ms?: number; lead_ms?: number | null; recording_id?: string };

/** After Claude stops speaking, wait this long before opening the microphone (the speaker's tail). */
const LISTEN_DELAY_MS = 350;

function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

const typing = (el: EventTarget | null) => el instanceof HTMLElement && (el.isContentEditable || ["TEXTAREA", "INPUT", "SELECT"].includes(el.tagName));

export function CallView({ shell, sessionId, onEnded }: { shell: Shell; sessionId: number; onEnded: () => void }) {
  const api = useApi();
  const settings = shell.status?.settings;
  const [session, setSession] = useState<Session | null>(null);
  const [space, setSpace] = useState<Space | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [stream, setStream] = useState("");
  const [phase, setPhase] = useState<Phase>("loading");
  const [speaking, setSpeaking] = useState(false);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [closed, setClosed] = useState(false); // Claude wrapped the session up
  const [ending, setEnding] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const [voiceOn, setVoiceOn] = useState(settings?.speak_replies ?? true);
  const [vinfo, setVinfo] = useState<VoiceInfo | null>(null);
  const [armed, setArmed] = useState(false); // hands-free: listen once Claude has finished speaking
  const speaker = useRef(new Speaker());
  const input = useRef<HTMLTextAreaElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const started = useRef(false);
  const finishRef = useRef<() => void>(() => undefined);
  const mic = useRecorder(api, sessionId, () => finishRef.current());

  const micWanted = (settings?.voice_input ?? true) && !!vinfo?.available;
  const handsFree = micWanted && (settings?.hands_free ?? true);

  // -- speech out ----------------------------------------------------------------------------
  useEffect(() => {
    const sp = speaker.current;
    sp.voice = settings?.voice ?? "";
    sp.rate = settings?.speech_rate ?? 1;
    sp.enabled = voiceOn;
    sp.engine = settings?.tts_engine ?? "browser";
    sp.piperVoice = settings?.piper_voice ?? "";
    sp.synth = api.ttsSpeak;
    sp.prime();
    sp.onStart = () => setSpeaking(true);
    sp.onIdle = () => setSpeaking(false);
  }, [api, settings?.voice, settings?.speech_rate, settings?.tts_engine, settings?.piper_voice, voiceOn]);
  // Piper: load the voice now, so the first sentence doesn't wait for it.
  useEffect(() => {
    if (settings?.tts_engine === "piper" && settings.piper_voice) api.ttsPrepare(settings.piper_voice).catch(() => undefined);
  }, [api, settings?.tts_engine, settings?.piper_voice]);
  useEffect(() => {
    const sp = speaker.current;
    return () => sp.cancel();
  }, []);

  // -- speech in: check the microphone and warm the model ------------------------------------
  useEffect(() => {
    if (!(settings?.voice_input ?? true)) return;
    let alive = true;
    let timer = 0;
    const check = () =>
      api.voice().then((v) => {
        if (!alive) return;
        setVinfo(v);
        if (v.available && v.model_status === "loading") timer = window.setTimeout(check, 1500);
      }, () => undefined);
    api.voicePrepare().then(check, check);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [api, settings?.voice_input]);

  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [turns.length, stream, mic.rec?.text]);

  // -- a turn --------------------------------------------------------------------------------
  const run = useCallback(
    async (body: TurnBody) => {
      speaker.current.cancel();
      setError(null);
      setNote(null);
      setPhase("thinking");
      setStream("");
      let replied = false;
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
          replied = !e.ended;
        } else if (e.type === "error") {
          speaker.current.flush();
          if (e.turn) setTurns((t) => [...t, e.turn!]);
          setStream("");
          setError(e.message);
        }
      };
      try {
        await api.turn(sessionId, body, onEvent);
      } catch (e) {
        setError(String((e as Error).message ?? e));
        setStream("");
      }
      setPhase("you");
      setArmed(replied);
      if (!replied || !handsFree) window.setTimeout(() => input.current?.focus(), 0);
    },
    [api, sessionId, handsFree],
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

  // Spoken answers are re-checked with the accurate model in the background: pick up the new text.
  useEffect(() => {
    if (!session) return;
    api.session(sessionId).then((d) => {
      const fresh = new Map(d.turns.map((t) => [t.id, t]));
      setTurns((ts) => ts.map((t) => (t.speaker === "you" && fresh.get(t.id) && fresh.get(t.id)!.text !== t.text && editing?.id !== t.id ? fresh.get(t.id)! : t)));
    }, () => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shell.version]);

  // -- listening -----------------------------------------------------------------------------
  const listen = useCallback(() => {
    speaker.current.cancel();
    setNote(null);
    setArmed(false);
    mic.start();
  }, [mic]);

  const finish = useCallback(async () => {
    const r = await mic.stop();
    if (!r) return;
    if (!r.text) {
      setNote(r.error ? `Speech recognition failed: ${r.error}` : "I didn't catch anything. Press Space and try again, or type your answer.");
      return;
    }
    run({ text: r.text, spoken: true, audio_ms: r.audio_ms, lead_ms: r.lead_ms, recording_id: r.id });
  }, [mic, run]);
  finishRef.current = finish;

  // Hands-free: once Claude has finished speaking, start listening.
  const busy = phase === "thinking" || phase === "streaming" || phase === "loading";
  useEffect(() => {
    if (!handsFree || !armed || busy || speaking || closed || mic.phase !== "idle" || editing) return;
    const t = window.setTimeout(listen, LISTEN_DELAY_MS);
    return () => window.clearTimeout(t);
  }, [handsFree, armed, busy, speaking, closed, mic.phase, editing, listen]);

  // Space: answer / done / interrupt. Esc: stop listening or speaking.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (typing(e.target) || e.repeat || e.ctrlKey || e.altKey || e.metaKey) return;
      if (e.code === "Space" && micWanted) {
        e.preventDefault();
        if (mic.phase === "listening") finish();
        else if (mic.phase === "idle" && !busy) listen();
        else if (busy && speaking) speaker.current.cancel(); // the reply keeps streaming, silently
      } else if (e.key === "Escape") {
        if (mic.phase === "listening") {
          mic.cancel();
          setArmed(false);
        } else speaker.current.cancel();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [micWanted, mic, busy, speaking, finish, listen]);

  const send = () => {
    const text = draft.trim();
    if (!text || busy) return;
    if (mic.phase !== "idle") mic.cancel();
    setDraft("");
    run({ text });
  };
  const control = (kind: string) => {
    if (mic.phase !== "idle") mic.cancel();
    run({ kind });
  };

  const end = async (report: boolean) => {
    setEnding(true);
    speaker.current.cancel();
    mic.cancel();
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
  const answered = turns.some((t) => t.speaker === "you" && t.kind === "speech");
  const lastClaude = [...turns].reverse().find((t) => t.speaker === "claude" && t.text);
  const lastFailed = turns.length > 0 && turns[turns.length - 1].speaker === "claude" && !!turns[turns.length - 1].error;
  const listening = mic.phase === "listening" || mic.phase === "starting";
  const rec = mic.rec;
  const status =
    mic.phase === "finishing"
      ? "Finishing your answer…"
      : listening
        ? rec?.speaking
          ? "Listening"
          : "Listening… go ahead"
        : phase === "thinking"
          ? "Claude is thinking…"
          : phase === "streaming" || speaking
            ? "Claude is speaking"
            : phase === "loading"
              ? "Connecting…"
              : "Your turn";
  const left = rec && rec.has_speech ? Math.ceil((rec.auto_end_ms - rec.silence_ms) / 1000) : null;
  const modelNote =
    vinfo?.model_status === "loading"
      ? "Preparing speech recognition… (the first time, this downloads the model)"
      : vinfo?.model_status === "error"
        ? vinfo.model_error
        : null;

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
          <span className={`qst-pulse ${busy || speaking || listening ? "on" : ""} ${listening ? "mine" : ""}`} aria-hidden="true" />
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
                    <button className="qst-bubble-act qst-link" onClick={() => setEditing({ id: t.id, text: t.text })} title="Fix words the speech recognition got wrong">
                      {t.spoken ? "spoken · " : ""}
                      {t.edited ? "edited · " : ""}fix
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
        {(listening || mic.phase === "finishing") && (
          <div className="qst-bubble mine live" aria-live="polite">
            {rec?.text ? <p>{rec.text}</p> : null}
            {(rec?.pending ?? 0) > 0 || mic.phase === "finishing" || !rec?.text ? (
              <p className="qst-typing" aria-label="Transcribing"><span /><span /><span /></p>
            ) : null}
          </div>
        )}
        <div ref={bottom} />
      </div>

      <ErrorNote error={error ?? mic.error} onClose={() => (setError(null), mic.setError(null))} />
      {note && (
        <div className="qst-banner">
          <span>{note}</span>
        </div>
      )}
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
        {micWanted && (
          <div className="qst-mic-row">
            <button
              className={`qst-mic ${listening ? "on" : ""}`}
              style={{ ["--lvl" as string]: String(rec?.level ?? 0) }}
              onClick={() => (mic.phase === "listening" ? finish() : mic.phase === "idle" ? listen() : undefined)}
              disabled={busy || mic.phase === "starting" || mic.phase === "finishing" || closed}
              aria-label={listening ? "Done answering" : "Answer by speaking"}
            >
              {mic.phase === "finishing" ? <Spinner /> : listening ? <StopIcon /> : <MicIcon />}
            </button>
            <div className="qst-mic-text">
              {listening ? (
                <>
                  <strong>{rec?.has_speech ? "Press Space when you're done" : "Listening: start whenever you're ready"}</strong>
                  <span className="qst-muted qst-small">
                    {left !== null && left <= 10 && !rec?.speaking ? `Ending your turn in ${Math.max(0, left)} s… keep talking to carry on.` : `Or stay quiet for ${settings?.auto_end_seconds ?? 15} s. Esc cancels.`}
                  </span>
                </>
              ) : mic.phase === "finishing" ? (
                <strong>Finishing your answer…</strong>
              ) : busy ? (
                <span className="qst-muted">{speaking ? "Press Space to interrupt and answer" : "Wait for Claude…"}</span>
              ) : (
                <>
                  <strong>Press Space to answer</strong>
                  <span className="qst-muted qst-small">{handsFree ? "Listening starts by itself after Claude speaks." : "Or click the microphone."}</span>
                </>
              )}
              {modelNote && <span className="qst-muted qst-small">{modelNote}</span>}
            </div>
          </div>
        )}
        {!micWanted && vinfo && !vinfo.available && (settings?.voice_input ?? true) && <p className="qst-muted qst-small">Voice isn't available: {vinfo.reason} You can type instead.</p>}
        <AutoText
          textRef={input}
          minRows={micWanted ? 1 : 2}
          value={draft}
          placeholder={micWanted ? "…or type your answer (Enter sends)" : busy ? "Wait for Claude to finish…" : "Type your answer. Enter sends, Shift+Enter for a new line."}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send();
            } else if (e.key === "Escape") {
              speaker.current.cancel();
              (e.target as HTMLTextAreaElement).blur();
            }
          }}
          aria-label="Your answer"
          autoFocus={!micWanted}
        />
        <div className="qst-composer-bar">
          {draft.trim() && (
            <button className="qst-primary" onClick={send} disabled={busy}>
              Send
            </button>
          )}
          <button onClick={() => control("hint")} disabled={busy} title="A nudge without the answer">
            Hint
          </button>
          <button onClick={() => control("skip")} disabled={busy}>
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
            <button className="qst-quiet" onClick={() => control("wrap")} disabled={busy} title="Ask Claude to close the session naturally">
              Wrap up
            </button>
          )}
          <button
            onClick={() => (answered ? end(true) : window.confirm("You haven't answered anything yet. End without a report?") && end(false))}
            disabled={ending || phase === "thinking" || phase === "streaming" || mic.phase === "finishing"}
          >
            {ending ? <Spinner /> : null} End session
          </button>
        </div>
      </div>
    </div>
  );
}

function MicIcon() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
    </svg>
  );
}

function StopIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
      <rect x="5" y="5" width="14" height="14" rx="3" fill="currentColor" />
    </svg>
  );
}

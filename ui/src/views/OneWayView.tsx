// One-way (recorded) interview practice: the question on screen, time to prepare, then a timed spoken
// answer. Nothing replies and Claude isn't called until the report. No transcript while you speak.
import { useEffect, useRef, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import { useRecorder } from "../recorder";
import type { Session, Space, Turn, VoiceInfo } from "../types";
import { AutoText, ErrorNote, Spinner, clock, slot } from "../ui";

type Stage = "tips" | "prep" | "answer" | "finishing" | "nothing" | "review" | "saving" | "failed" | "micfail";
type Take = { text: string; spoken?: boolean; audio_ms?: number; lead_ms?: number | null; used_ms?: number; recording_id?: string };

/** If the microphone stops sending audio, the wall clock still ends the answer this long after the limit. */
const CLOCK_GRACE_MS = 4000;

export function OneWayView({ shell, sessionId, onEnded }: { shell: Shell; sessionId: number; onEnded: () => void }) {
  const api = useApi();
  const settings = shell.status?.settings;
  const [session, setSession] = useState<Session | null>(null);
  const [space, setSpace] = useState<Space | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [vinfo, setVinfo] = useState<VoiceInfo | null>(null);
  const [stage, setStage] = useState<Stage>("tips");
  const [now, setNow] = useState(Date.now());
  const [since, setSince] = useState(0); // when this preparation or answer started
  const [draft, setDraft] = useState("");
  const [take, setTake] = useState<Take | null>(null); // recorded, not yet stored
  const [problem, setProblem] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [ending, setEnding] = useState(false);
  const finishing = useRef(false);
  const closing = useRef(false); // the session is being ended: no timer may open the microphone or save
  const finishRef = useRef<() => void>(() => undefined);
  const mic = useRecorder(api, sessionId, () => finishRef.current());

  const cfg = session?.setup.one_way;
  const index = turns.filter((t) => t.kind === "question").length;
  const total = cfg?.questions.length ?? 0;
  const done = !!cfg && index >= total;
  const voiceWanted = settings?.voice_input ?? true;
  const checkingMic = voiceWanted && vinfo === null;
  const typed = !voiceWanted || (!!vinfo && !vinfo.available);
  const prepMs = (cfg?.prep_seconds ?? 30) * 1000;
  const limitMs = (cfg?.answer_seconds ?? 120) * 1000;

  useEffect(() => {
    api.session(sessionId).then(
      (d) => {
        setSession(d.session);
        setSpace(d.space);
        setTurns(d.turns);
      },
      (e) => setError(String(e.message ?? e)),
    );
  }, [api, sessionId]);

  // Check the microphone and warm the speech model while you read the tips.
  useEffect(() => {
    if (!voiceWanted) return;
    let alive = true;
    const check = () =>
      api.voice().then(
        (v) => alive && setVinfo(v),
        (e) => alive && setVinfo({ available: false, reason: String(e.message ?? e) } as VoiceInfo),
      );
    api.voicePrepare().then(check, check);
    return () => {
      alive = false;
    };
  }, [api, voiceWanted]);

  const startPrep = () => {
    setTake(null);
    setDraft("");
    setProblem("");
    setSince(Date.now());
    setNow(Date.now());
    setStage("prep");
  };

  const startAnswer = async () => {
    if (closing.current) return;
    finishing.current = false;
    setSince(Date.now());
    setNow(Date.now());
    setStage("answer");
    if (!typed && !(await mic.start())) setStage("micfail");
  };

  const submit = async (t: Take) => {
    setTake(t);
    setStage("saving");
    try {
      const r = await api.answerOneWay(sessionId, { question: index, ...t });
      setTurns((ts) => [...ts, ...r.turns]);
      setError(null);
      if (index + 1 < total) startPrep(); // straight on: no acknowledgement, no feedback
    } catch (e) {
      // It may have been stored even so (the reply got lost): if it was, carry on.
      const stored = await api.session(sessionId).then((d) => d.turns, () => null);
      if (stored && stored.filter((x) => x.kind === "question").length > index) {
        setTurns(stored);
        startPrep();
        return;
      }
      setError(String((e as Error).message ?? e));
      setStage("failed");
    }
  };

  const finish = async () => {
    if (closing.current || finishing.current || stage !== "answer" || !cfg) return;
    finishing.current = true;
    if (typed) {
      const t: Take = { text: draft.trim(), used_ms: Math.min(limitMs, Date.now() - since) };
      if (cfg.rerecord) {
        setTake(t);
        setStage("review");
      } else await submit(t);
      return;
    }
    setStage("finishing");
    const r = await mic.stop();
    if (!r) {
      setStage("micfail");
      return;
    }
    const t: Take = { text: r.text, spoken: true, audio_ms: r.audio_ms, lead_ms: r.lead_ms, recording_id: r.id };
    setTake(t);
    if (!r.text) {
      // Nothing heard doesn't use up your attempt: it's more likely the microphone than you.
      setProblem(r.error ? `Speech recognition failed: ${r.error}` : "Nothing was heard. Check your microphone.");
      setStage("nothing");
    } else if (cfg.rerecord) setStage("review");
    else await submit(t);
  };
  finishRef.current = finish;

  // The clocks.
  useEffect(() => {
    if (stage !== "prep" && stage !== "answer") return;
    const t = window.setInterval(() => setNow(Date.now()), 200);
    return () => window.clearInterval(t);
  }, [stage]);
  useEffect(() => {
    if (stage === "prep" && now - since >= prepMs) startAnswer();
    else if (stage === "answer" && now - since >= limitMs + (typed ? 0 : CLOCK_GRACE_MS) && (typed || mic.phase === "listening")) finish();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [now]);

  // Space: finish early. (There's no Esc: an answer isn't thrown away by a key press.)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target;
      if (e.code !== "Space" || e.repeat || e.ctrlKey || e.altKey || e.metaKey || (el instanceof HTMLElement && ["TEXTAREA", "INPUT", "SELECT"].includes(el.tagName))) return;
      if (stage !== "answer" || typed || mic.phase !== "listening") return;
      e.preventDefault();
      finishRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [stage, typed, mic.phase]);

  const answered = turns.some((t) => t.speaker === "you" && t.text);
  const end = async () => {
    const midway = stage === "answer" || stage === "review" || stage === "failed";
    if (!done && midway && !window.confirm("End now? The answer you're working on is lost.")) return;
    if (!answered && !window.confirm("You haven't answered anything yet. End without a report?")) return;
    closing.current = true;
    setEnding(true);
    mic.cancel();
    try {
      await api.endSession(sessionId, answered);
      shell.changed();
      onEnded();
    } catch (e) {
      setError(String((e as Error).message ?? e));
      setEnding(false);
      closing.current = false;
      if (stage === "prep" || stage === "answer") startPrep(); // the recording was thrown away
    }
  };

  if (!session || !cfg) return error ? <ErrorNote error={error} /> : null;

  const elapsed = typed ? now - since : (mic.rec?.elapsed_ms ?? 0);
  const left = stage === "prep" ? prepMs - (now - since) : limitMs - elapsed;
  const usedSeconds = take ? Math.round((take.used_ms ?? (take.audio_ms ? (take.lead_ms ?? 0) + take.audio_ms : 0)) / 1000) : 0;

  return (
    <div className="qst-call qst-oneway" style={{ ["--sp" as string]: slot(space?.color) }}>
      <header className="qst-call-head">
        <div>
          <h1>{session.title}</h1>
          <p className="qst-muted">
            One-way interview · {cfg.answer_seconds >= 60 ? clock(limitMs) + " min" : `${cfg.answer_seconds} s`} per answer
          </p>
        </div>
        <div className="qst-call-state">
          <span className="qst-muted num">{done ? `${total} of ${total}` : `Question ${index + 1} of ${total}`}</span>
          <button className="qst-small" onClick={end} disabled={ending || stage === "saving" || stage === "finishing"}>
            {ending ? <Spinner /> : null} End session
          </button>
        </div>
      </header>

      <ErrorNote error={error ?? mic.error} onClose={() => (setError(null), mic.setError(null))} />

      {done ? (
        <section className="qst-card">
          <h2>That was the last question</h2>
          <button className="qst-primary qst-big" onClick={end} disabled={ending}>
            {ending ? <Spinner /> : null} {answered ? "Get my report" : "End session"}
          </button>
        </section>
      ) : stage === "tips" ? (
        <section className="qst-card">
          <h2>Before you start</h2>
          <ul className="qst-tight">
            <li>Plan in the preparation time: pick one real example.</li>
            <li>Nobody will ask a follow-up, so say the situation, what you did and the result without being asked.</li>
            <li>Use the time to give a full answer, without padding it.</li>
          </ul>
          <p className="qst-muted qst-small">
            {cfg.prep_seconds} s to prepare, then {typed ? "the answer clock starts" : "recording starts by itself"} and stops at {clock(limitMs)}. {cfg.rerecord ? "You can record an answer again before using it." : "One attempt at each answer."} Audio only: nothing is filmed. Real interviews differ, so read your invitation.
          </p>
          {typed && voiceWanted && <p className="qst-muted qst-small">Voice isn't available ({vinfo?.reason}), so you'll type your answers.</p>}
          <button className="qst-primary qst-big" onClick={startPrep} disabled={checkingMic}>
            {checkingMic ? <Spinner /> : null} {index ? "Carry on" : "Start"}
          </button>
        </section>
      ) : (
        <section className="qst-card">
          <p className="qst-oneway-q">{cfg.questions[index]}</p>
          {(stage === "prep" || stage === "answer") && (
            <div className={`qst-oneway-clock ${stage === "answer" && left <= 10_000 ? "low" : ""}`}>
              <strong className="num">{clock(Math.ceil(Math.max(0, left) / 1000) * 1000)}</strong>
              <span className="qst-muted" aria-live="polite">
                {stage === "prep" ? "to prepare" : typed ? "left to type your answer" : mic.phase === "listening" ? "Recording" : "Opening the microphone…"}
              </span>
            </div>
          )}
          {stage === "prep" && (
            <button className="qst-primary" onClick={startAnswer}>
              Start answering now
            </button>
          )}
          {stage === "answer" && !typed && (
            <>
              <div className="qst-oneway-level" aria-hidden="true">
                <span style={{ width: `${Math.round(100 * (mic.rec?.level ?? 0))}%` }} />
              </div>
              <button className="qst-primary" onClick={finish} disabled={mic.phase !== "listening"}>
                Done (Space)
              </button>
            </>
          )}
          {stage === "answer" && typed && (
            <>
              <AutoText minRows={5} value={draft} autoFocus aria-label="Your answer" onChange={(e) => setDraft(e.target.value)} />
              <button className="qst-primary" onClick={finish}>
                Done
              </button>
            </>
          )}
          {(stage === "finishing" || stage === "saving") && (
            <p className="qst-row qst-muted">
              <Spinner /> Saving your answer…
            </p>
          )}
          {stage === "review" && take && (
            <>
              <p className="qst-muted qst-small">
                You used {clock(usedSeconds * 1000)} of {clock(limitMs)}.
              </p>
              <p>{take.text || <span className="qst-muted">No words.</span>}</p>
              <div className="qst-row qst-wrap">
                <button className="qst-primary" onClick={() => submit(take)}>
                  Use this answer
                </button>
                <button onClick={startPrep}>Record again</button>
              </div>
            </>
          )}
          {(stage === "nothing" || stage === "micfail") && (
            <>
              <p>{stage === "nothing" ? problem : "The recording didn't work."}</p>
              <div className="qst-row qst-wrap">
                <button className="qst-primary" onClick={startPrep}>
                  Try this question again
                </button>
                <button onClick={() => submit(take ?? { text: "" })}>Move on without an answer</button>
              </div>
            </>
          )}
          {stage === "failed" && take && (
            <button className="qst-primary" onClick={() => submit(take)}>
              Try saving again
            </button>
          )}
        </section>
      )}
    </div>
  );
}

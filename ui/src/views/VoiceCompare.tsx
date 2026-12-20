import { useEffect, useRef, useState } from "react";
import { useApi } from "../api";
import type { LocalEngine, TtsInfo } from "../types";

// Blind voice comparison: "winner stays on". Two hidden voices (A and B, in random order) read the same
// sentence; the one you prefer stays and meets the next challenger. Names are shown only at the end, so
// the pick is by ear, not by label. Nothing is saved until you press "Use this voice".

type Cand = { engine: LocalEngine; voice: string; label: string };
type Round = { a: Cand; b: Cand; text: string; winner: "a" | "b" };

const SENTENCES = [
  "Hi, thanks for coming in today. Could you start by telling me a little about yourself?",
  "That's interesting. What would you do differently if you ran that project again?",
  "Tell me about a time you disagreed with a colleague, and how you resolved it.",
  "Good. Now, the budget was around four and a half million pounds: how did you keep track of it?",
  "Right, let's move on. Why do you want to work here, rather than somewhere else?",
  "Hmm, I'm not sure I followed that. Could you walk me through it again, step by step?",
  "Thanks, that's a really clear answer. One last question: what questions do you have for me?",
  "Imagine the system goes down at three in the morning. Who do you call first, and why?",
];

const key = (c: Cand) => `${c.engine}:${c.voice}`;

function shuffle<T>(xs: T[]): T[] {
  const a = [...xs];
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

/** Which voices start ticked: the natural British voices, plus the older voice you use now (to hear
 *  old against new). Other Piper voices are a 63 MB download each, so they're opt-in. */
function defaults(info: TtsInfo, piperVoice: string): Set<string> {
  const keep = new Set(["Maeve", "Tilly", "Bryony", "Imogen", "Edwin", "Hugh", "Spencer", "Reuben"]);
  const out = new Set<string>();
  for (const e of info.engines) {
    for (const v of e.voices) {
      if (e.id === "phonon" && keep.has(v.id)) out.add(`phonon:${v.id}`);
      if (e.id === "piper" && v.id === piperVoice) out.add(`piper:${v.id}`);
    }
  }
  return out;
}

export function VoiceCompare({ info, rate, piperVoice, onPick }: { info: TtsInfo; rate: number; piperVoice: string; onPick: (c: Cand) => void }) {
  const api = useApi();
  const all: Cand[] = info.engines.filter((e) => e.available).flatMap((e) => e.voices.map((v) => ({ engine: e.id, voice: v.id, label: `${e.label} · ${v.label}` })));
  const [chosen, setChosen] = useState<Set<string>>(() => defaults(info, piperVoice));
  const [queue, setQueue] = useState<Cand[] | null>(null); // challengers still to come
  const [pair, setPair] = useState<{ a: Cand; b: Cand; text: string } | null>(null);
  const [clips, setClips] = useState<{ a: ArrayBuffer; b: ArrayBuffer } | null>(null);
  const [heard, setHeard] = useState({ a: false, b: false });
  const [rounds, setRounds] = useState<Round[]>([]);
  const [winner, setWinner] = useState<Cand | null>(null);
  const [error, setError] = useState<string | null>(null);
  const ctx = useRef<AudioContext | null>(null);
  const playing = useRef<AudioBufferSourceNode | null>(null);
  const job = useRef(0);

  useEffect(() => () => {
    playing.current?.stop();
    void ctx.current?.close();
  }, []);

  const toggle = (k: string) => {
    const n = new Set(chosen);
    if (n.has(k)) n.delete(k);
    else n.add(k);
    setChosen(n);
  };

  // Make both samples before either can be played, so neither voice gives itself away by being slower.
  const load = async (a: Cand, b: Cand, text: string) => {
    const my = ++job.current;
    setPair({ a, b, text });
    setClips(null);
    setHeard({ a: false, b: false });
    setError(null);
    try {
      const ca = await api.ttsSpeak(a.engine, text, a.voice, rate);
      const cb = await api.ttsSpeak(b.engine, text, b.voice, rate);
      if (my === job.current) setClips({ a: ca, b: cb });
    } catch (e) {
      if (my === job.current) setError(`Couldn't make a sample: ${String((e as Error).message ?? e)}`);
    }
  };

  const start = () => {
    const pool = shuffle(all.filter((c) => chosen.has(key(c))));
    if (pool.length < 2) return;
    setRounds([]);
    setWinner(null);
    const [first, second, ...rest] = pool;
    setQueue(rest);
    const flip = Math.random() < 0.5;
    void load(flip ? second : first, flip ? first : second, SENTENCES[0]);
  };

  const play = async (which: "a" | "b") => {
    if (!clips) return;
    playing.current?.stop();
    ctx.current ??= new AudioContext();
    const c = ctx.current;
    if (c.state === "suspended") await c.resume();
    const buf = await c.decodeAudioData(clips[which].slice(0));
    const src = c.createBufferSource();
    src.buffer = buf;
    src.connect(c.destination);
    src.start();
    playing.current = src;
    setHeard((h) => ({ ...h, [which]: true }));
  };

  const choose = (w: "a" | "b") => {
    if (!pair || !queue) return;
    playing.current?.stop();
    const done = [...rounds, { ...pair, winner: w }];
    setRounds(done);
    const champ = pair[w];
    if (!queue.length) {
      setWinner(champ);
      setPair(null);
      setClips(null);
      setQueue(null);
      return;
    }
    const [next, ...rest] = queue;
    setQueue(rest);
    const flip = Math.random() < 0.5;
    void load(flip ? next : champ, flip ? champ : next, SENTENCES[done.length % SENTENCES.length]);
  };

  const reset = () => {
    job.current++;
    playing.current?.stop();
    setQueue(null);
    setPair(null);
    setClips(null);
    setRounds([]);
    setWinner(null);
  };

  const total = all.filter((c) => chosen.has(key(c))).length - 1;

  return (
    <div className="qst-mt">
      {!pair && !winner && (
        <>
          <p className="qst-muted qst-small">
            Pick the voices to try. You'll hear two at a time, named only A and B, reading the same sentence; the one you prefer stays on for the next round. Names are shown at the end. Voices not yet on this PC are downloaded first (Phonon voices are tiny once its 65 MB model is here; each Piper voice is about 63 MB).
          </p>
          {info.engines
            .filter((e) => e.available)
            .map((e) => (
              <div key={e.id} className="qst-mt">
                <div className="qst-small qst-muted">{e.label}</div>
                <div className="qst-chips">
                  {e.voices.map((v) => {
                    const k = `${e.id}:${v.id}`;
                    return (
                      <button key={k} className={`qst-chip ${chosen.has(k) ? "on" : ""}`} aria-pressed={chosen.has(k)} onClick={() => toggle(k)}>
                        {v.label.split(" · ")[0]}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          <button className="qst-small qst-mt" onClick={start} disabled={total < 1}>
            Start blind comparison ({Math.max(0, total)} round{total === 1 ? "" : "s"})
          </button>
        </>
      )}

      {pair && (
        <div className="qst-mt">
          <p className="qst-small qst-muted">
            Round {rounds.length + 1} of {rounds.length + 1 + (queue?.length ?? 0)} · speed {rate.toFixed(2)}×
          </p>
          <p>“{pair.text}”</p>
          {!clips && !error && <p className="qst-muted qst-small">Making both samples…</p>}
          {error && <p className="qst-danger-text qst-small">{error}</p>}
          <div className="qst-row qst-mt">
            <button className="qst-small" disabled={!clips} onClick={() => void play("a")}>
              ▶ Play A
            </button>
            <button className="qst-small" disabled={!clips} onClick={() => void play("b")}>
              ▶ Play B
            </button>
          </div>
          <div className="qst-row qst-mt">
            <button className="qst-small" disabled={!heard.a || !heard.b} onClick={() => choose("a")}>
              A sounds better
            </button>
            <button className="qst-small" disabled={!heard.a || !heard.b} onClick={() => choose("b")}>
              B sounds better
            </button>
            <button className="qst-small qst-push" onClick={reset}>
              Stop
            </button>
          </div>
          {(!heard.a || !heard.b) && clips && <p className="qst-muted qst-small">Play both, then choose.</p>}
        </div>
      )}

      {winner && (
        <div className="qst-mt">
          <p>
            You preferred <strong>{winner.label}</strong>.
          </p>
          <ol className="qst-small qst-muted">
            {rounds.map((r, i) => (
              <li key={i}>
                A: {r.a.label} vs B: {r.b.label}: you chose {r.winner.toUpperCase()}
              </li>
            ))}
          </ol>
          <div className="qst-row">
            <button className="qst-small qst-primary" onClick={() => onPick(winner)}>
              Use this voice
            </button>
            <button className="qst-small" onClick={reset}>
              Compare again
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

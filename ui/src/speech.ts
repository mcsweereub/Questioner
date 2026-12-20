// Claude's turns read aloud. Engines:
// - phonon / piper: voices synthesised on this PC by the backend (tts.py). Each sentence is requested as
//   soon as it's complete; its audio streams back as raw PCM and is played with the Web Audio API piece
//   by piece as it arrives (no media URL, so the hub's CSP is untouched), so Claude starts talking a few
//   milliseconds after the first sentence ends. Sentences play in order; one the engine can't make is
//   spoken by the browser instead, so speech never just stops.
// - browser: speech synthesis (Windows voices; no permission needed, so it works inside MyHub's module
//   browser too).
// Text arrives in streamed pieces: each complete sentence is spoken as soon as it ends, so speech
// starts before the reply is finished.

const SENTENCE_END = /[.!?…](?=["'”’)\]]*\s)|[\n]/;

export function voices(): SpeechSynthesisVoice[] {
  if (typeof speechSynthesis === "undefined") return [];
  return speechSynthesis.getVoices();
}

/** Voices load asynchronously; call back once they're available. */
export function onVoices(cb: (v: SpeechSynthesisVoice[]) => void): () => void {
  if (typeof speechSynthesis === "undefined") return () => undefined;
  const fire = () => cb(speechSynthesis.getVoices());
  fire();
  speechSynthesis.addEventListener("voiceschanged", fire);
  return () => speechSynthesis.removeEventListener("voiceschanged", fire);
}

/** Online voices (Edge's "… Online (Natural)") send the text to Microsoft's speech service. */
export const isOnline = (v: SpeechSynthesisVoice) => !v.localService || /online/i.test(v.name);

/** The chosen voice, else a local English voice (never an online one unless chosen by name). */
export function pickVoice(name: string, lang = "en-GB"): SpeechSynthesisVoice | undefined {
  const all = voices();
  if (name) {
    const v = all.find((x) => x.name === name);
    if (v) return v;
  }
  const en = all.filter((v) => v.lang.toLowerCase().startsWith("en") && !isOnline(v));
  return en.find((v) => v.lang === lang && v.default) ?? en.find((v) => v.lang === lang) ?? en.find((v) => v.default) ?? en[0];
}

export type LocalEngine = "phonon" | "piper";

/** The chosen voice of the chosen local engine ("" for the browser's). */
export function localVoice(s: { tts_engine: string; phonon_voice: string; piper_voice: string }): string {
  return s.tts_engine === "phonon" ? s.phonon_voice : s.tts_engine === "piper" ? s.piper_voice : "";
}
export type PcmResponse = { sampleRate: number; body: ReadableStream<Uint8Array> };
export type StreamSynth = (engine: LocalEngine, text: string, voice: string, rate: number, signal?: AbortSignal) => Promise<PcmResponse>;

/** Reads a streamed 16-bit PCM response as soon as it starts (whether or not it's playing yet), so
 *  the server is never held up; the player takes whatever has arrived. */
export class PcmFeed {
  sampleRate = 24000;
  failed = false;
  private chunks: Float32Array<ArrayBuffer>[] = [];
  private done = false;
  private wake?: () => void;
  private odd: number | null = null;

  constructor(res: Promise<PcmResponse>) {
    void this.run(res);
  }

  private async run(res: Promise<PcmResponse>): Promise<void> {
    try {
      const r = await res;
      this.sampleRate = r.sampleRate;
      const reader = r.body.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value?.length) this.push(value);
      }
    } catch {
      this.failed = true;
    } finally {
      this.done = true;
      this.wake?.();
    }
  }

  private push(bytes: Uint8Array): void {
    let b = bytes;
    if (this.odd !== null) {
      const joined = new Uint8Array(b.length + 1);
      joined[0] = this.odd;
      joined.set(b, 1);
      b = joined;
      this.odd = null;
    }
    if (b.length % 2) {
      this.odd = b[b.length - 1];
      b = b.subarray(0, b.length - 1);
    }
    const view = new DataView(b.buffer, b.byteOffset, b.byteLength);
    const out = new Float32Array(b.length / 2);
    for (let i = 0; i < out.length; i++) out[i] = view.getInt16(i * 2, true) / 32768;
    this.chunks.push(out);
    this.wake?.();
  }

  /** Everything that has arrived (waiting for some), or null once it's all been taken. */
  async next(): Promise<Float32Array<ArrayBuffer> | null> {
    while (!this.chunks.length && !this.done) await new Promise<void>((r) => (this.wake = r));
    this.wake = undefined;
    if (!this.chunks.length) return null;
    const all = this.chunks;
    this.chunks = [];
    if (all.length === 1) return all[0];
    const out = new Float32Array(all.reduce((n, c) => n + c.length, 0));
    let at = 0;
    for (const c of all) {
      out.set(c, at);
      at += c.length;
    }
    return out;
  }
}

export class Speaker {
  private buf = "";
  private pending = 0;
  private watchdog = 0;
  private gen = 0;
  private chain: Promise<void> = Promise.resolve();
  private ctx?: AudioContext;
  private sources = new Set<AudioBufferSourceNode>();
  private primed = false;
  enabled = true;
  voice = "";
  rate = 1;
  engine: "browser" | LocalEngine = "browser";
  localVoice = "";
  stream?: StreamSynth;
  private abort = new AbortController();
  onIdle?: () => void;
  onStart?: () => void;

  get available(): boolean {
    return this.usingLocal ? true : typeof speechSynthesis !== "undefined";
  }

  private get usingLocal(): boolean {
    return this.engine !== "browser" && !!this.stream && !!this.localVoice && typeof AudioContext !== "undefined";
  }

  /** Browsers start audio only after a click or key press: unlock the audio context on the next one. */
  prime(): void {
    if (this.primed || typeof window === "undefined") return;
    this.primed = true;
    const unlock = () => {
      if (!this.usingLocal) return;
      this.ctx ??= new AudioContext();
      if (this.ctx.state === "suspended") this.ctx.resume().catch(() => undefined);
    };
    window.addEventListener("pointerdown", unlock, true);
    window.addEventListener("keydown", unlock, true);
  }

  get speaking(): boolean {
    return this.pending > 0;
  }

  /** Feed streamed text; speaks each sentence once it's complete. */
  feed(piece: string): void {
    this.buf += piece;
    for (;;) {
      const m = SENTENCE_END.exec(this.buf);
      if (!m) break;
      const end = m.index + m[0].length;
      this.say(this.buf.slice(0, end));
      this.buf = this.buf.slice(end);
    }
  }

  /** Speak whatever is left (the reply ended). */
  flush(): void {
    const rest = this.buf;
    this.buf = "";
    this.say(rest);
  }

  /** Stop talking now and forget anything queued. */
  cancel(): void {
    this.buf = "";
    this.gen += 1;
    this.chain = Promise.resolve();
    this.abort.abort();
    this.abort = new AbortController();
    for (const src of this.sources) {
      try {
        src.stop();
      } catch {
        /* already stopped */
      }
    }
    this.sources.clear();
    if (typeof speechSynthesis !== "undefined") speechSynthesis.cancel();
    this.pending = 0;
    this.onIdle?.();
  }

  say(text: string): void {
    const t = text.replace(/\s+/g, " ").trim();
    if (!t || !this.enabled || !this.available) return;
    if (this.usingLocal) return this.sayLocal(t);
    const u = new SpeechSynthesisUtterance(t);
    const v = pickVoice(this.voice);
    if (v) {
      u.voice = v;
      u.lang = v.lang;
    }
    u.rate = this.rate;
    const done = () => {
      this.pending = Math.max(0, this.pending - 1);
      if (this.pending === 0) this.onIdle?.();
    };
    u.onend = done;
    u.onerror = done;
    if (this.pending === 0) this.onStart?.();
    this.pending += 1;
    speechSynthesis.speak(u);
    this.watch();
  }

  private sayLocal(t: string): void {
    const gen = this.gen;
    if (this.pending === 0) this.onStart?.();
    this.pending += 1;
    const engine = this.engine as LocalEngine;
    const feed = new PcmFeed(this.stream!(engine, t, this.localVoice, this.rate, this.abort.signal)); // requested now, played in order
    this.chain = this.chain
      .then(async () => {
        if (gen !== this.gen) return;
        const played = await this.play(feed, gen);
        if (!played && gen === this.gen) await this.browserSay(t);
      })
      .catch(() => undefined)
      .finally(() => {
        if (gen !== this.gen) return;
        this.pending = Math.max(0, this.pending - 1);
        if (this.pending === 0) this.onIdle?.();
      });
  }

  /** Play a sentence's audio piece by piece as it arrives, back to back; false if nothing could play
   *  (the context stays locked, or the engine failed before any audio). */
  private async play(feed: PcmFeed, gen: number): Promise<boolean> {
    try {
      this.ctx ??= new AudioContext();
      const ctx = this.ctx;
      if (ctx.state === "suspended") await Promise.race([ctx.resume(), new Promise((r) => window.setTimeout(r, 800))]);
      if (ctx.state !== "running") return false;
      let at = 0;
      let any = false;
      for (;;) {
        const pcm = await feed.next();
        if (gen !== this.gen) return true;
        if (!pcm) break;
        const buf = ctx.createBuffer(1, pcm.length, feed.sampleRate);
        buf.copyToChannel(pcm, 0);
        const src = ctx.createBufferSource();
        src.buffer = buf;
        src.connect(ctx.destination);
        this.sources.add(src);
        src.onended = () => this.sources.delete(src);
        at = Math.max(at, ctx.currentTime + 0.03);
        src.start(at);
        at += buf.duration;
        any = true;
      }
      if (!any) return false;
      const left = at - ctx.currentTime;
      if (left > 0) await new Promise((r) => window.setTimeout(r, left * 1000 + 20));
      return true;
    } catch {
      return false;
    }
  }

  /** One sentence with the browser's voice, as a promise (the fallback when the local engine can't). */
  private browserSay(t: string): Promise<void> {
    if (typeof speechSynthesis === "undefined") return Promise.resolve();
    return new Promise((resolve) => {
      const u = new SpeechSynthesisUtterance(t);
      const v = pickVoice(this.voice);
      if (v) {
        u.voice = v;
        u.lang = v.lang;
      }
      u.rate = this.rate;
      u.onend = () => resolve();
      u.onerror = () => resolve();
      window.setTimeout(resolve, 2000 + t.length * 90);
      speechSynthesis.speak(u);
    });
  }

  /** Some engines drop `end` events: if the synthesiser has gone quiet, count the queue as done
   *  (hands-free listening waits for this, so it must never hang). */
  private watch(): void {
    if (this.watchdog) return;
    let quiet = 0;
    this.watchdog = window.setInterval(() => {
      quiet = speechSynthesis.speaking || speechSynthesis.pending ? 0 : quiet + 1;
      if (this.pending === 0 || quiet >= 3) {
        window.clearInterval(this.watchdog);
        this.watchdog = 0;
        if (this.pending > 0) {
          this.pending = 0;
          this.onIdle?.();
        }
      }
    }, 250);
  }
}

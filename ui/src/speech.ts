// Claude's turns read aloud. Two engines:
// - browser: speech synthesis (Windows voices; no permission needed, so it works inside MyHub's module
//   browser too);
// - piper: natural local voices synthesised by the backend (tts.py), one sentence per request, played
//   with the Web Audio API (no media URL, so the hub's CSP is untouched). Each sentence's audio is
//   requested as soon as the sentence is complete and played in order; a sentence Piper can't make is
//   spoken by the browser instead, so speech never just stops.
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

export type Synth = (text: string, voice: string, rate: number) => Promise<ArrayBuffer>;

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
  engine: "browser" | "piper" = "browser";
  piperVoice = "";
  synth?: Synth;
  onIdle?: () => void;
  onStart?: () => void;

  get available(): boolean {
    return this.usingPiper ? true : typeof speechSynthesis !== "undefined";
  }

  private get usingPiper(): boolean {
    return this.engine === "piper" && !!this.synth && !!this.piperVoice && typeof AudioContext !== "undefined";
  }

  /** Browsers start audio only after a click or key press: unlock the audio context on the next one. */
  prime(): void {
    if (this.primed || typeof window === "undefined") return;
    this.primed = true;
    const unlock = () => {
      if (!this.usingPiper) return;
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
    if (this.usingPiper) return this.sayPiper(t);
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

  private sayPiper(t: string): void {
    const gen = this.gen;
    if (this.pending === 0) this.onStart?.();
    this.pending += 1;
    const audio = this.synth!(t, this.piperVoice, this.rate).catch(() => null); // requested now, played in order
    this.chain = this.chain
      .then(async () => {
        if (gen !== this.gen) return;
        const data = await audio;
        if (gen !== this.gen) return;
        const played = data ? await this.play(data, gen) : false;
        if (!played && gen === this.gen) await this.browserSay(t);
      })
      .catch(() => undefined)
      .finally(() => {
        if (gen !== this.gen) return;
        this.pending = Math.max(0, this.pending - 1);
        if (this.pending === 0) this.onIdle?.();
      });
  }

  /** Play one WAV; false if audio can't play (the context stays locked, or decoding fails). */
  private async play(data: ArrayBuffer, gen: number): Promise<boolean> {
    try {
      this.ctx ??= new AudioContext();
      const ctx = this.ctx;
      if (ctx.state === "suspended") await Promise.race([ctx.resume(), new Promise((r) => window.setTimeout(r, 800))]);
      if (ctx.state !== "running") return false;
      const buf = await ctx.decodeAudioData(data);
      if (gen !== this.gen) return true;
      await new Promise<void>((resolve) => {
        const src = ctx.createBufferSource();
        src.buffer = buf;
        src.connect(ctx.destination);
        this.sources.add(src);
        const end = () => {
          this.sources.delete(src);
          resolve();
        };
        src.onended = end;
        window.setTimeout(end, buf.duration * 1000 + 1500); // never hang the queue
        src.start();
      });
      return true;
    } catch {
      return false;
    }
  }

  /** One sentence with the browser's voice, as a promise (the fallback when Piper can't). */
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

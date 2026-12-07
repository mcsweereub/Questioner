// Claude's turns read aloud with the browser's speech synthesis (Windows voices; no permission
// needed, so it works inside MyHub's module browser too). Text arrives in streamed pieces: each
// complete sentence is spoken as soon as it ends, so speech starts before the reply is finished.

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

export class Speaker {
  private buf = "";
  private pending = 0;
  private watchdog = 0;
  enabled = true;
  voice = "";
  rate = 1;
  onIdle?: () => void;
  onStart?: () => void;

  get available(): boolean {
    return typeof speechSynthesis !== "undefined";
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
    if (!this.available) return;
    this.pending = 0;
    speechSynthesis.cancel();
    this.onIdle?.();
  }

  say(text: string): void {
    const t = text.replace(/\s+/g, " ").trim();
    if (!t || !this.enabled || !this.available) return;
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

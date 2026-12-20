import { useEffect, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import { Speaker, isOnline, localVoice, onVoices, pickVoice } from "../speech";
import type { CovrStatus, LocalEngine, Settings, SystemInfo, TtsInfo, VoiceInfo } from "../types";
import { AutoText, ErrorNote, PageHead } from "../ui";
import { VoiceCompare } from "./VoiceCompare";

export function SettingsView({ shell }: { shell: Shell }) {
  const api = useApi();
  const [s, setS] = useState<Settings | null>(shell.status?.settings ?? null);
  const [sys, setSys] = useState<SystemInfo | null>(null);
  const [vinfo, setVinfo] = useState<VoiceInfo | null>(null);
  const [voiceList, setVoiceList] = useState<SpeechSynthesisVoice[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [covr, setCovr] = useState<CovrStatus | null>(null);
  const [inf, setInf] = useState<CovrStatus | null>(null);
  const [ttsInfo, setTtsInfo] = useState<TtsInfo | null>(null);

  useEffect(() => {
    api.system().then(setSys, (e) => setError(String(e.message ?? e)));
    api.voice().then(setVinfo, () => undefined);
    api.covr().then(setCovr, () => undefined);
    api.informant().then(setInf, () => undefined);
    api.tts().then(setTtsInfo, () => undefined);
    return onVoices(setVoiceList);
  }, [api]);

  // While a local voice downloads or loads, keep its status fresh.
  const ttsBusy = ttsInfo?.engines.some((e) => e.voices.some((v) => v.status === "downloading" || v.status === "loading"));
  useEffect(() => {
    if (!ttsBusy) return;
    const t = window.setInterval(() => api.tts().then(setTtsInfo, () => undefined), 1000);
    return () => window.clearInterval(t);
  }, [api, ttsBusy]);
  const [comparing, setComparing] = useState(false);
  if (!s) return null;
  const set = (patch: Partial<Settings>) => setS({ ...s, ...patch });
  const save = async () => {
    setError(null);
    try {
      const r = await api.saveSettings(s);
      setS(r.settings);
      api.covr().then(setCovr, () => undefined);
      api.informant().then(setInf, () => undefined);
      setSaved(true);
      window.setTimeout(() => setSaved(false), 2000);
      shell.changed();
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const test = () => {
    const sp = new Speaker();
    sp.voice = s.voice;
    sp.rate = s.speech_rate;
    sp.engine = s.tts_engine;
    sp.localVoice = localVoice(s);
    sp.stream = api.ttsStream;
    sp.say("Hi, thanks for coming in today. Could you start by telling me a little about yourself?");
  };
  const english = voiceList.filter((v) => v.lang.toLowerCase().startsWith("en"));
  const auto = pickVoice("");

  return (
    <div>
      <PageHead title="Settings" />
      <ErrorNote error={error} onClose={() => setError(null)} />
      <section className="qst-card">
        <h2>You</h2>
        <div className="qst-form-grid">
          <label>
            Your name (optional: Claude uses it now and then)
            <input value={s.name} maxLength={80} onChange={(e) => set({ name: e.target.value })} />
          </label>
          <label>
            Spelling
            <select value={s.spelling} onChange={(e) => set({ spelling: e.target.value as Settings["spelling"] })}>
              <option value="british">British</option>
              <option value="american">American</option>
            </select>
          </label>
        </div>
      </section>

      <section className="qst-card">
        <h2>Claude</h2>
        <p className="qst-muted qst-small">
          Questioner runs your own Claude Code (your Claude plan, no API key), with every tool switched off. Conversation turns use a fast model so replies start quickly; reports use the best one.
          {shell.status?.hub_model ? ` MyHub has set ${shell.status.hub_model} for this module: it applies to reports.` : ""}
        </p>
        <div className="qst-form-grid">
          <label>
            Conversation model
            <select value={s.turn_model} onChange={(e) => set({ turn_model: e.target.value })}>
              <option value="">Default ({sys?.default_turn_model.replace("claude-", "") ?? "…"})</option>
              {sys?.models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Report model
            <select value={s.report_model} onChange={(e) => set({ report_model: e.target.value })}>
              <option value="">Default ({sys?.default_report_model.replace("claude-", "") ?? "…"})</option>
              {sys?.models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <p className="qst-small qst-mt">{sys ? (sys.claude_cli ? <>Claude Code: <code>{sys.claude_cli}</code></> : <span className="qst-danger-text">Claude Code wasn't found. Install it, or set CLAUDE_CLI to the path of claude.exe.</span>) : null}</p>
      </section>

      <section className="qst-card">
        <h2>Speaking your answers</h2>
        {vinfo && !vinfo.available ? (
          <p className="qst-danger-text">Voice isn't available: {vinfo.reason}</p>
        ) : (
          <>
            <p className="qst-muted qst-small">
              Your microphone is recorded by Questioner itself and transcribed on this PC with Whisper: audio never leaves the machine and isn't kept. Only the text goes to Claude.
            </p>
            <label className="qst-check">
              <input type="checkbox" checked={s.voice_input} onChange={(e) => set({ voice_input: e.target.checked })} />
              Answer by speaking
            </label>
            <label className="qst-check">
              <input type="checkbox" checked={s.hands_free} disabled={!s.voice_input} onChange={(e) => set({ hands_free: e.target.checked })} />
              Hands-free: start listening as soon as Claude has finished speaking
            </label>
            <div className="qst-form-grid qst-mt">
              <label>
                Microphone
                <select value={s.input_device} onChange={(e) => set({ input_device: e.target.value })}>
                  <option value="">System default{vinfo?.devices.find((d) => d.default) ? ` (${vinfo.devices.find((d) => d.default)!.name})` : ""}</option>
                  {vinfo?.devices.map((d) => (
                    <option key={d.index} value={d.name}>
                      {d.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Speech recognition during the call
                <select value={s.stt_model} onChange={(e) => set({ stt_model: e.target.value as Settings["stt_model"] })}>
                  {vinfo?.models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                End my turn after {s.auto_end_seconds} s of silence
                <input type="range" min={5} max={60} step={1} value={s.auto_end_seconds} onChange={(e) => set({ auto_end_seconds: Number(e.target.value) })} />
              </label>
            </div>
            <label className="qst-check qst-mt">
              <input type="checkbox" checked={s.polish} disabled={!s.voice_input} onChange={(e) => set({ polish: e.target.checked })} />
              Re-check each spoken answer with a bigger model in the background, so the transcript and report are right
            </label>
            {s.polish && (
              <label className="qst-mt">
                Re-check with
                <select value={s.recheck_model} onChange={(e) => set({ recheck_model: e.target.value as Settings["recheck_model"] })}>
                  {(vinfo?.recheck_models ?? []).map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <p className="qst-muted qst-small qst-mt">
              Phrases are transcribed while you talk, so with Fast your words are ready the moment you press Space. The re-check listens to each whole answer again with a much bigger model while Claude is talking, and the report waits for it. large-v3-turbo copes far better with accents. Models are downloaded once to {vinfo?.models_dir ?? "…"}.
              {vinfo?.model_status === "error" ? ` ${vinfo.model_error}` : ""}
              {vinfo?.polish_status === "error" && vinfo.polish_error ? ` Re-check: ${vinfo.polish_error}` : ""}
            </p>
            <label className="qst-mt">
              My words: names and terms you use that speech recognition gets wrong (one per line or separated by commas)
              <AutoText minRows={3} value={s.my_words} maxLength={3000} placeholder={"FNZ\nInfoTrack\nProgram.cs, builder.Services\ncaptive dependency"} onChange={(e) => set({ my_words: e.target.value })} />
            </label>
            <label className="qst-check qst-mt">
              <input type="checkbox" checked={s.fix_transcript} onChange={(e) => set({ fix_transcript: e.target.checked })} />
              Before the report, let Claude fix words that were clearly mis-heard (it never changes your grammar, fillers or what you said; every fix is shown and can be undone)
            </label>
            <label className="qst-check qst-mt">
              <input type="checkbox" checked={s.keep_audio} onChange={(e) => set({ keep_audio: e.target.checked })} />
              Keep recordings of my answers after the report (on this PC only), to play them back and re-check them later
            </label>
            <p className="qst-muted qst-small">Otherwise each answer's recording is kept only until the report is written (at most {14} days), then deleted.</p>
          </>
        )}
      </section>

      <section className="qst-card">
        <h2>Claude's voice</h2>
        <label className="qst-check">
          <input type="checkbox" checked={s.speak_replies} onChange={(e) => set({ speak_replies: e.target.checked })} />
          Read Claude's replies aloud
        </label>
        <div className="qst-seg qst-mt" role="radiogroup" aria-label="Voice engine">
          {(["phonon", "piper"] as LocalEngine[]).map((id) => {
            const e = ttsInfo?.engines.find((x) => x.id === id);
            return (
              <button key={id} className={s.tts_engine === id ? "on" : ""} aria-pressed={s.tts_engine === id} onClick={() => set({ tts_engine: id })} disabled={e ? !e.available : false} title={e?.reason || undefined}>
                {id === "phonon" ? "Natural voices (Phonon)" : "Older voices (Piper)"}
              </button>
            );
          })}
          <button className={s.tts_engine === "browser" ? "on" : ""} aria-pressed={s.tts_engine === "browser"} onClick={() => set({ tts_engine: "browser" })}>
            Windows voices
          </button>
        </div>
        {(() => {
          if (s.tts_engine === "browser" || !ttsInfo) return null;
          const engine = ttsInfo.engines.find((x) => x.id === s.tts_engine);
          if (!engine) return null;
          const field = s.tts_engine === "phonon" ? "phonon_voice" : "piper_voice";
          const v = engine.voices.find((x) => x.id === s[field]);
          const size = s.tts_engine === "phonon" ? "the 65 MB voice model, once for every voice" : "about 63 MB";
          return (
            <div className="qst-mt">
              <label>
                {s.tts_engine === "phonon" ? "Phonon voice" : "Piper voice"}
                <select value={s[field]} onChange={(e) => set({ [field]: e.target.value })}>
                  {engine.voices.map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.label}
                      {x.status === "missing" ? " · not downloaded" : x.status === "downloading" ? " · downloading…" : x.status === "error" ? " · failed" : ""}
                    </option>
                  ))}
                </select>
              </label>
              {v && (
                <p className="qst-small qst-mt">
                  {v.status === "missing" && (
                    <button className="qst-small" onClick={() => api.ttsPrepare(engine.id, v.id).then(() => api.tts().then(setTtsInfo), (e) => setError(String(e.message ?? e)))}>
                      Download this voice ({size})
                    </button>
                  )}
                  {(v.status === "downloading" || v.status === "loading") && <span className="qst-muted">{v.status === "downloading" ? "Downloading…" : "Loading…"}</span>}
                  {(v.status === "ready" || v.status === "loaded") && <span className="qst-muted">Downloaded. It speaks on this PC: nothing is sent anywhere.</span>}
                  {v.status === "error" && <span className="qst-danger-text">{v.error}</span>}
                </p>
              )}
            </div>
          );
        })()}
        <div className="qst-form-grid qst-mt">
          <label>
            {s.tts_engine !== "browser" ? "Windows voice (used if the local voice can't speak)" : "Voice"}
            <select value={s.voice} onChange={(e) => set({ voice: e.target.value })}>
              <option value="">Automatic{auto ? ` (${auto.name})` : ""}</option>
              {english.map((v) => (
                <option key={v.name} value={v.name}>
                  {v.name} · {v.lang}
                  {isOnline(v) ? " · online" : ""}
                </option>
              ))}
            </select>
          </label>
          <label>
            Speed: {s.speech_rate.toFixed(2)}×
            <input type="range" min={0.7} max={1.4} step={0.05} value={s.speech_rate} onChange={(e) => set({ speech_rate: Number(e.target.value) })} />
          </label>
        </div>
        <div className="qst-row qst-mt">
          <button className="qst-small" onClick={test}>
            Test voice
          </button>
          {ttsInfo && (
            <button className="qst-small" aria-expanded={comparing} onClick={() => setComparing(!comparing)}>
              {comparing ? "Close comparison" : "Compare voices blind…"}
            </button>
          )}
        </div>
        {comparing && ttsInfo && (
          <VoiceCompare
            info={ttsInfo}
            rate={s.speech_rate}
            piperVoice={s.piper_voice}
            onPick={(c) => {
              const patch: Partial<Settings> = c.engine === "phonon" ? { tts_engine: "phonon", phonon_voice: c.voice } : { tts_engine: "piper", piper_voice: c.voice };
              set(patch);
              setComparing(false);
              api.saveSettings(patch).then((r) => {
                setS(r.settings);
                shell.changed();
                setSaved(true);
                window.setTimeout(() => setSaved(false), 2000);
              }, (e) => setError(String(e.message ?? e)));
              api.tts().then(setTtsInfo, () => undefined);
            }}
          />
        )}
        <p className="qst-muted qst-small qst-mt">
          Natural voices (Phonon, by Gradium) and the older Piper voices are neural voices that run on this PC: they're downloaded once to {ttsInfo?.engines[0]?.folder ?? "the models folder"} and nothing you or Claude say is sent anywhere. Windows voices: Automatic uses one installed on this PC. Voices marked "online" send what Claude says to Microsoft's speech service; pick one only if you're happy with that.
        </p>
      </section>

      <section className="qst-card">
        <h2>Transcripts</h2>
        <p className="qst-muted qst-small">Every session's transcript is kept in Questioner (Past sessions → a session → Full transcript). "Save as a file" writes a Markdown copy here; files are never overwritten.</p>
        <label>
          Folder (empty = Documents\Questioner transcripts)
          <input value={s.transcript_dir} maxLength={400} onChange={(e) => set({ transcript_dir: e.target.value })} />
        </label>
      </section>

      <section className="qst-card">
        <h2>Covr</h2>
        <p className="qst-muted qst-small">
          Covr writes your cover letters. Questioner can start a mock interview from one of its applications, and send the answers you choose to its memory. It only talks to Covr through Covr's own command line.
        </p>
        <label>
          Covr's folder (empty = next to Questioner)
          <input value={s.covr_dir} maxLength={400} placeholder={covr?.dir} onChange={(e) => set({ covr_dir: e.target.value })} />
        </label>
        {covr && <p className={`qst-small qst-mt ${covr.available ? "qst-muted" : "qst-danger-text"}`}>{covr.available ? `Found Covr at ${covr.dir}.` : covr.reason}</p>}
      </section>

      <section className="qst-card">
        <h2>The Informant</h2>
        <p className="qst-muted qst-small">
          The Informant researches UK companies (Companies House, their website, news). When you set up a session, a company it has researched can become material, so Claude can ask about the company. Questioner only uses The Informant's own command line.
        </p>
        <label>
          The Informant's folder (empty = next to Questioner)
          <input value={s.informant_dir} maxLength={400} placeholder={inf?.dir} onChange={(e) => set({ informant_dir: e.target.value })} />
        </label>
        {inf && <p className={`qst-small qst-mt ${inf.available ? "qst-muted" : "qst-danger-text"}`}>{inf.available ? `Found The Informant at ${inf.dir}.` : inf.reason}</p>}
      </section>

      <div className="qst-row qst-sticky-save">
        <button className="qst-primary" onClick={save}>
          Save settings
        </button>
        {saved && <span className="qst-muted">Saved</span>}
        {sys && <span className="qst-muted qst-small qst-push">Data: {sys.data_dir}</span>}
      </div>
    </div>
  );
}

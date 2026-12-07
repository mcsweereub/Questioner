import { useEffect, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import { Speaker, isOnline, onVoices, pickVoice } from "../speech";
import type { Settings, SystemInfo } from "../types";
import { ErrorNote, PageHead } from "../ui";

export function SettingsView({ shell }: { shell: Shell }) {
  const api = useApi();
  const [s, setS] = useState<Settings | null>(shell.status?.settings ?? null);
  const [sys, setSys] = useState<SystemInfo | null>(null);
  const [voiceList, setVoiceList] = useState<SpeechSynthesisVoice[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api.system().then(setSys, (e) => setError(String(e.message ?? e)));
    return onVoices(setVoiceList);
  }, [api]);

  if (!s) return null;
  const set = (patch: Partial<Settings>) => setS({ ...s, ...patch });
  const save = async () => {
    setError(null);
    try {
      const r = await api.saveSettings(s);
      setS(r.settings);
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
        <h2>Voice</h2>
        <label className="qst-check">
          <input type="checkbox" checked={s.speak_replies} onChange={(e) => set({ speak_replies: e.target.checked })} />
          Read Claude's replies aloud
        </label>
        <div className="qst-form-grid qst-mt">
          <label>
            Voice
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
        <button className="qst-small qst-mt" onClick={test}>
          Test voice
        </button>
        <p className="qst-muted qst-small qst-mt">
          Automatic uses a voice installed on this PC. Voices marked "online" sound more natural but send what Claude says to Microsoft's speech service; pick one only if you're happy with that.
        </p>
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

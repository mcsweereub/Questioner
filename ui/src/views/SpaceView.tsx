import { useEffect, useState } from "react";
import type { Shell } from "../App";
import { useApi, type SpaceInput } from "../api";
import type { ModeKey, Resource, RubricItem, Space } from "../types";
import { AutoText, ErrorNote, FileButton, LinesInput, PageHead, slot } from "../ui";

/** The editable parts of a space, shared by the editor and "New space". */
export function SpaceForm({ value, onChange, models, interview = false }: { value: SpaceInput; onChange: (v: SpaceInput) => void; models: { id: string; label: string }[]; interview?: boolean }) {
  const set = (patch: SpaceInput) => onChange({ ...value, ...patch });
  const modes = value.modes ?? [];
  const rubric = value.rubric ?? [];
  const toggleMode = (m: ModeKey) => set({ modes: modes.includes(m) ? modes.filter((x) => x !== m) : [...modes, m] });
  const setRubric = (i: number, patch: Partial<RubricItem>) => set({ rubric: rubric.map((r, j) => (j === i ? { ...r, ...patch } : r)) });
  const MODES: { key: ModeKey; name: string }[] = [
    { key: "interview", name: "Interview" },
    { key: "discussion", name: "Discussion" },
    { key: "teach", name: "Teach me" },
    { key: "quiz", name: "Quiz me" },
    { key: "pitch", name: "Pitch" },
    { key: "think_aloud", name: "Think aloud" },
    // One-way practice needs a company and role, so only Interview prep offers it.
    ...(interview ? [{ key: "one_way" as const, name: "One-way interview" }] : []),
  ];
  return (
    <>
      <section className="qst-card">
        <div className="qst-form-grid">
          <label>
            Name
            <input value={value.name ?? ""} maxLength={60} onChange={(e) => set({ name: e.target.value })} />
          </label>
          <div>
            <span className="qst-label-text">Colour</span>
            <div className="qst-swatches" role="radiogroup" aria-label="Colour">
              {[0, 1, 2, 3, 4, 5, 6, 7].map((n) => (
                <button key={n} className={`qst-swatch ${value.color === n ? "on" : ""}`} style={{ background: slot(n) }} aria-label={`Colour ${n + 1}`} aria-pressed={value.color === n} onClick={() => set({ color: n })} />
              ))}
            </div>
          </div>
        </div>
        <label className="qst-mt">
          Description
          <input value={value.description ?? ""} maxLength={400} onChange={(e) => set({ description: e.target.value })} />
        </label>
        <label className="qst-mt">
          Who Claude is here
          <AutoText minRows={3} value={value.persona ?? ""} maxLength={2000} onChange={(e) => set({ persona: e.target.value })} />
        </label>
        <label className="qst-mt">
          Setup question (shown above the free-text box when you start)
          <input value={value.context_label ?? ""} maxLength={200} placeholder="What do you want to focus on? (optional)" onChange={(e) => set({ context_label: e.target.value })} />
        </label>
      </section>

      <section className="qst-card">
        <h2>Modes</h2>
        <div className="qst-chips">
          {MODES.map((m) => (
            <label key={m.key} className="qst-check">
              <input type="checkbox" checked={modes.includes(m.key)} onChange={() => toggleMode(m.key)} />
              {m.name}
              {value.default_mode === m.key ? <span className="qst-badge">default</span> : modes.includes(m.key) ? (
                <button className="qst-link qst-small" onClick={(e) => (e.preventDefault(), set({ default_mode: m.key }))}>
                  make default
                </button>
              ) : null}
            </label>
          ))}
        </div>
      </section>

      <div className="qst-grid-2">
        <section className="qst-card">
          <h2>Rubric</h2>
          <p className="qst-muted qst-small">What reports score you on, 1 to 5 each.</p>
          {rubric.map((r, i) => (
            <div key={i} className="qst-rubric-edit">
              <input value={r.name} maxLength={60} placeholder="Criterion" onChange={(e) => setRubric(i, { name: e.target.value })} />
              <input className="qst-grow" value={r.description} maxLength={300} placeholder="What good looks like" onChange={(e) => setRubric(i, { description: e.target.value })} />
              <button className="qst-quiet qst-small" aria-label={`Remove ${r.name}`} onClick={() => set({ rubric: rubric.filter((_, j) => j !== i) })}>
                ✕
              </button>
            </div>
          ))}
          {rubric.length < 8 && (
            <button className="qst-small qst-mt" onClick={() => set({ rubric: [...rubric, { name: "", description: "" }] })}>
              + Criterion
            </button>
          )}
        </section>
        <section className="qst-card">
          <h2>Focus areas</h2>
          <p className="qst-muted qst-small">Suggested topics, one per line. You pick from these when you start.</p>
          <LinesInput value={value.focus_areas ?? []} onChange={(v) => set({ focus_areas: v })} rows={6} />
        </section>
      </div>

      <section className="qst-card">
        <h2>Models</h2>
        <div className="qst-form-grid">
          <label>
            Conversation (speed matters)
            <select value={value.turn_model ?? ""} onChange={(e) => set({ turn_model: e.target.value })}>
              <option value="">Settings' default</option>
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Report (quality matters)
            <select value={value.report_model ?? ""} onChange={(e) => set({ report_model: e.target.value })}>
              <option value="">Settings' default</option>
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
        </div>
      </section>
    </>
  );
}

export function SpaceView({ shell, spaceId }: { shell: Shell; spaceId: number }) {
  const api = useApi();
  const [space, setSpace] = useState<Space | null>(null);
  const [form, setForm] = useState<SpaceInput | null>(null);
  const [resources, setResources] = useState<Resource[]>([]);
  const [models, setModels] = useState<{ id: string; label: string }[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [paste, setPaste] = useState<string | null>(null);
  const [openRes, setOpenRes] = useState<number | null>(null);

  useEffect(() => {
    api.system().then((s) => setModels(s.models), () => undefined);
  }, [api]);
  useEffect(() => {
    api.space(spaceId).then(
      (r) => {
        setSpace(r.space);
        setResources(r.resources);
        setForm((f) => f ?? r.space);
      },
      (e) => setError(String(e.message ?? e)),
    );
  }, [api, spaceId, shell.version]);

  if (!space || !form) return error ? <ErrorNote error={error} /> : null;
  const FIELDS = ["name", "description", "persona", "modes", "default_mode", "rubric", "focus_areas", "context_label", "memory", "turn_model", "report_model", "color"] as const;
  const dirty = FIELDS.some((k) => JSON.stringify(form[k] ?? null) !== JSON.stringify(space[k] ?? null));

  const guard = async <T,>(p: Promise<T>): Promise<T | undefined> => {
    setError(null);
    try {
      return await p;
    } catch (e) {
      setError(String((e as Error).message ?? e));
      return undefined;
    }
  };
  const save = async () => {
    const { name, description, persona, modes, default_mode, rubric, focus_areas, context_label, memory, turn_model, report_model, color } = form;
    const r = await guard(api.updateSpace(spaceId, { name, description, persona, modes, default_mode, rubric: rubric?.filter((x) => x.name.trim()), focus_areas, context_label, memory, turn_model, report_model, color }));
    if (r) {
      setSpace(r.space);
      setForm(r.space);
      setSaved(true);
      window.setTimeout(() => setSaved(false), 2000);
      shell.changed();
    }
  };
  const reset = async () => {
    if (!window.confirm(`Put ${space.name} back to its original persona, modes, rubric and focus areas? Memory, resources and sessions are kept.`)) return;
    const r = await guard(api.resetSpace(spaceId));
    if (r) {
      setForm(r.space);
      shell.changed();
    }
  };
  const hide = async () => {
    const r = await guard(api.updateSpace(spaceId, { archived: !space.archived }));
    if (r) {
      setSpace(r.space);
      shell.changed();
    }
  };
  const copy = async () => {
    const r = await guard(api.copySpace(spaceId));
    if (r) {
      shell.changed();
      shell.go("space", r.space.id);
    }
  };
  const remove = async () => {
    if (!window.confirm(`Delete ${space.name} and its resources? Past sessions are kept.`)) return;
    if (await guard(api.deleteSpace(spaceId))) {
      shell.changed();
      shell.go("home");
    }
  };
  const addRes = async (p: Promise<{ resource: Resource }>) => {
    const r = await guard(p);
    if (r) {
      setResources((rs) => [...rs, r.resource]);
      setPaste(null);
    }
  };
  const patchRes = async (id: number, patch: { title?: string; text?: string; use_by_default?: boolean }) => {
    const r = await guard(api.updateResource(id, patch));
    if (r) setResources((rs) => rs.map((x) => (x.id === id ? r.resource : x)));
  };
  const deleteRes = async (id: number) => {
    if (!window.confirm("Delete this resource?")) return;
    if (await guard(api.deleteResource(id))) setResources((rs) => rs.filter((x) => x.id !== id));
  };

  return (
    <div>
      <PageHead title={space.name} sub={space.builtin ? "A built-in space: change anything; Reset puts the original back." : "Your own space."}>
        <button className="qst-primary" onClick={() => shell.go("setup", spaceId)}>
          Start a session
        </button>
      </PageHead>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {space.archived && <div className="qst-banner">This space is hidden from the sidebar and home page.</div>}

      <SpaceForm value={form} onChange={setForm} models={models} interview={space.key === "interview"} />

      <section className="qst-card">
        <h2>What Claude remembers</h2>
        <p className="qst-muted qst-small">A running summary of your past sessions here, updated by each report. Claude reads it at the start of every session. Edit or clear it freely.</p>
        <AutoText minRows={3} value={form.memory ?? ""} maxLength={4000} placeholder="Nothing yet: it fills in after your first report." onChange={(e) => setForm({ ...form, memory: e.target.value })} />
      </section>

      <div className="qst-row qst-sticky-save">
        <button className="qst-primary" onClick={save} disabled={!form.name?.trim() || !form.modes?.length}>
          Save changes
        </button>
        {saved ? <span className="qst-muted">Saved</span> : dirty ? <span className="qst-muted">Unsaved changes</span> : null}
        <span className="qst-push" />
        {space.builtin && (
          <button className="qst-quiet" onClick={reset}>
            Reset to original
          </button>
        )}
        <button className="qst-quiet" onClick={copy} title="Your own copy, with these resources (memory and sessions stay here)">
          Make a copy
        </button>
        <button className="qst-quiet" onClick={hide}>
          {space.archived ? "Show again" : "Hide space"}
        </button>
        {!space.builtin && (
          <button className="qst-quiet qst-danger-text" onClick={remove}>
            Delete space
          </button>
        )}
      </div>

      <section className="qst-card qst-mt">
        <h2>Resources</h2>
        <p className="qst-muted qst-small">Text Claude can draw on in sessions here. Ticked ones are selected by default when you start.</p>
        <ul className="qst-res-list">
          {resources.map((r) => (
            <li key={r.id} className="qst-res">
              <div className="qst-row qst-res-head">
                <label className="qst-check">
                  <input type="checkbox" checked={r.use_by_default} onChange={(e) => patchRes(r.id, { use_by_default: e.target.checked })} aria-label="Use by default" />
                </label>
                <button className="qst-link-plain qst-grow" onClick={() => setOpenRes(openRes === r.id ? null : r.id)}>
                  <strong>{r.title}</strong> <span className="qst-muted qst-small">{r.filename ? `${r.filename} · ` : ""}{r.chars < 1000 ? `${r.chars} chars` : `${Math.round(r.chars / 1000)}k chars`}</span>
                </button>
                <button className="qst-quiet qst-small" onClick={() => deleteRes(r.id)}>
                  Delete
                </button>
              </div>
              {openRes === r.id && <ResourceEdit r={r} onSave={(patch) => patchRes(r.id, patch)} />}
            </li>
          ))}
        </ul>
        {paste === null ? (
          <div className="qst-row qst-mt">
            <button className="qst-small" onClick={() => setPaste("")}>
              Paste text
            </button>
            <FileButton className="qst-small" accept=".pdf,.docx,.txt,.md" onFile={(f) => addRes(api.uploadResource(spaceId, f))}>
              Upload .pdf / .docx / .txt / .md
            </FileButton>
          </div>
        ) : (
          <div className="qst-mt">
            <AutoText minRows={5} value={paste} autoFocus onChange={(e) => setPaste(e.target.value)} placeholder="The first line becomes the title." />
            <div className="qst-row qst-mt">
              <button className="qst-small" disabled={!paste.trim()} onClick={() => addRes(api.addResource(spaceId, paste))}>
                Add
              </button>
              <button className="qst-small qst-quiet" onClick={() => setPaste(null)}>
                Cancel
              </button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}

function ResourceEdit({ r, onSave }: { r: Resource; onSave: (patch: { title: string; text: string }) => void }) {
  const [title, setTitle] = useState(r.title);
  const [text, setText] = useState(r.text);
  return (
    <div className="qst-res-edit">
      <input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} aria-label="Title" />
      <AutoText minRows={6} value={text} onChange={(e) => setText(e.target.value)} aria-label="Text" />
      <button className="qst-small" disabled={!text.trim() || (title === r.title && text === r.text)} onClick={() => onSave({ title, text })}>
        Save
      </button>
    </div>
  );
}

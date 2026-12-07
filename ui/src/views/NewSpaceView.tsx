import { useEffect, useState } from "react";
import type { Shell } from "../App";
import { useApi, type SpaceInput } from "../api";
import type { Job, SpaceDraft } from "../types";
import { ErrorNote, JobPanel, PageHead } from "../ui";
import { SpaceForm } from "./SpaceView";

const BLANK: SpaceInput = {
  name: "",
  description: "",
  persona: "",
  modes: ["discussion", "teach"],
  default_mode: "discussion",
  rubric: [],
  focus_areas: [],
  context_label: "",
  turn_model: "",
  report_model: "",
  color: 2,
};

export function NewSpaceView({ shell }: { shell: Shell }) {
  const api = useApi();
  const [description, setDescription] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [form, setForm] = useState<SpaceInput | null>(null);
  const [models, setModels] = useState<{ id: string; label: string }[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.system().then((s) => setModels(s.models), () => undefined);
  }, [api]);

  const draft = async () => {
    setError(null);
    try {
      setJob((await api.draftSpace(description.trim())).job);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const onDrafted = (j: Job) => {
    setJob(null);
    const d = (j.result as { draft?: SpaceDraft } | null)?.draft;
    if (j.state === "done" && d) setForm({ ...BLANK, ...d, default_mode: d.modes[0], color: shell.spaces.length % 8 });
    else if (j.error) setError(j.error);
  };
  const create = async () => {
    if (!form) return;
    setError(null);
    try {
      const r = await api.addSpace({ ...form, rubric: form.rubric?.filter((x) => x.name.trim()) });
      shell.changed();
      shell.go("setup", r.space.id);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };

  return (
    <div>
      <PageHead title="New space" sub="A field to talk about or practise. Describe it and Claude drafts the details, or start blank." />
      <ErrorNote error={error} onClose={() => setError(null)} />
      {!form && (
        <section className="qst-card">
          <label>
            What's it about?
            <input
              value={description}
              maxLength={500}
              placeholder="e.g. Sourdough baking, from starter to scoring; or: product management interviews at fintechs"
              onChange={(e) => setDescription(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && description.trim().length > 2 && !job && draft()}
            />
          </label>
          <div className="qst-row qst-mt">
            <button className="qst-primary" onClick={draft} disabled={description.trim().length < 3 || !!job}>
              Draft with Claude
            </button>
            <button className="qst-quiet" onClick={() => setForm({ ...BLANK, name: description.trim().slice(0, 60) })}>
              Start blank
            </button>
          </div>
          {job && <JobPanel job={job} onEnd={onDrafted} hint="About 10–20 seconds." />}
        </section>
      )}
      {form && (
        <>
          <SpaceForm value={form} onChange={setForm} models={models} />
          <div className="qst-row qst-sticky-save">
            <button className="qst-primary" onClick={create} disabled={!form.name?.trim() || !form.modes?.length}>
              Create space
            </button>
            <button className="qst-quiet" onClick={() => setForm(null)}>
              Back
            </button>
          </div>
        </>
      )}
    </div>
  );
}

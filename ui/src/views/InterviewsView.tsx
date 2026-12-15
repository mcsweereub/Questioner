import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import type { Company, CovrApplication, Job, LibraryItem, ModeKey, PrepQuestion, Resource, RoleDetail, SessionRow, Space } from "../types";
import { AutoText, ErrorNote, FileButton, JobPanel, PageHead, Spinner, dateTime, slot, timeAgo } from "../ui";
import { CompanyPanel } from "./CompanyPanel";
import { SessionList } from "./HistoryView";

const LAST_ROLE = "questioner.role";
const CATEGORIES = ["Motivation", "Experience", "Behavioural", "Technical", "Company and role", "Curveball"];
const DIFFICULTY: { key: "gentle" | "realistic" | "tough"; label: string }[] = [
  { key: "gentle", label: "Gentle" },
  { key: "realistic", label: "Realistic" },
  { key: "tough", label: "Tough" },
];
/** Covr's applications, or none when Covr isn't there. */
async function covrApplications(api: ReturnType<typeof useApi>): Promise<CovrApplication[]> {
  try {
    return (await api.covr()).available ? (await api.covrApplications()).applications : [];
  } catch {
    return [];
  }
}
const errText = (e: unknown) => String((e as Error)?.message ?? e);
const chars = (n: number) => (n < 1000 ? `${n} chars` : `${Math.round(n / 1000)}k chars`);

/** Interview prep: a tab per company, a sub-tab per role there. Each role is a saved interview you come back
 *  to: its details and resources, the likely questions with your bullet answers, and its practice runs. */
export function InterviewsView({ shell, roleId }: { shell: Shell; roleId: number | null }) {
  const api = useApi();
  const [companies, setCompanies] = useState<Company[] | null>(null);
  const [unfiled, setUnfiled] = useState<SessionRow[]>([]);
  const [spaceId, setSpaceId] = useState<number | null>(null);
  const [adding, setAdding] = useState<{ company: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    () =>
      api.interviews().then(
        (r) => {
          setCompanies(r.companies);
          setUnfiled(r.unfiled);
          setSpaceId(r.space_id);
        },
        (e) => setError(errText(e)),
      ),
    [api],
  );
  useEffect(() => {
    load();
  }, [load, shell.version]);

  const roles = useMemo(() => (companies ?? []).flatMap((c) => c.roles.map((r) => ({ ...r, company: c.name }))), [companies]);
  const remembered = Number(localStorage.getItem(LAST_ROLE)) || null;
  const current = roles.find((r) => r.id === roleId) ?? roles.find((r) => r.id === remembered) ?? roles[0] ?? null;
  useEffect(() => {
    if (current) localStorage.setItem(LAST_ROLE, String(current.id));
  }, [current]);

  const space = shell.spaces.find((s) => s.id === spaceId) ?? null;
  if (!companies || !space) return error ? <ErrorNote error={error} /> : null;
  const company = companies.find((c) => c.id === current?.company_id) ?? null;
  const showNew = adding !== null || roles.length === 0;

  return (
    <div className="qst-interviews" style={{ ["--sp" as string]: slot(space.color) }}>
      <PageHead title="Interview prep" sub="Each company has a tab and each role there its own: details, resources, the likely questions with your answers, and every practice interview.">
        <button className="qst-quiet" onClick={() => shell.go("space", space.id)}>
          Edit space
        </button>
        <button className="qst-primary" onClick={() => setAdding({ company: "" })}>
          + New interview
        </button>
      </PageHead>
      <ErrorNote error={error} onClose={() => setError(null)} />

      {companies.length > 0 && (
        <div className="qst-tabs" role="tablist" aria-label="Companies">
          {companies.map((c) => (
            <button
              key={c.id}
              role="tab"
              aria-selected={!showNew && c.id === company?.id}
              className={!showNew && c.id === company?.id ? "on" : ""}
              onClick={() => {
                setAdding(null);
                const r = [...c.roles].sort((a, b) => b.active_at.localeCompare(a.active_at))[0];
                if (r) shell.go("interviews", r.id);
              }}
            >
              {c.name}
              <span className="qst-tab-n">{c.roles.reduce((n, r) => n + r.sessions, 0) || ""}</span>
            </button>
          ))}
        </div>
      )}

      {!showNew && company && current && (
        <div className="qst-subtabs" role="tablist" aria-label={`Roles at ${company.name}`}>
          {company.roles.map((r) => (
            <button key={r.id} role="tab" aria-selected={r.id === current.id} className={r.id === current.id ? "on" : ""} onClick={() => shell.go("interviews", r.id)}>
              {r.title}
            </button>
          ))}
          <button className="qst-subtab-add" onClick={() => setAdding({ company: company.name })}>
            + Another role at {company.name}
          </button>
        </div>
      )}

      {showNew ? (
        <NewInterview
          companies={companies}
          company={adding?.company ?? ""}
          canCancel={roles.length > 0}
          onCancel={() => setAdding(null)}
          onCreated={(id) => {
            setAdding(null);
            shell.changed();
            shell.go("interviews", id);
          }}
        />
      ) : (
        current && (
          <RolePanel
            key={current.id}
            shell={shell}
            space={space}
            roleId={current.id}
            onDeleted={() => {
              localStorage.removeItem(LAST_ROLE);
              shell.changed();
              shell.go("interviews");
            }}
          />
        )
      )}

      {unfiled.length > 0 && <Unfiled sessions={unfiled} companies={companies} shell={shell} onFiled={load} />}
    </div>
  );
}

// -- a new interview -------------------------------------------------------------------------------
function NewInterview({ companies, company: initialCompany, canCancel, onCancel, onCreated }: { companies: Company[]; company: string; canCancel: boolean; onCancel: () => void; onCreated: (roleId: number) => void }) {
  const api = useApi();
  const [company, setCompany] = useState(initialCompany);
  const [title, setTitle] = useState("");
  const [details, setDetails] = useState("");
  const [covrApps, setCovrApps] = useState<CovrApplication[]>([]);
  const [covrId, setCovrId] = useState<number | null>(null);
  const [general, setGeneral] = useState<LibraryItem[]>([]);
  const [copy, setCopy] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setCompany(initialCompany), [initialCompany]);
  useEffect(() => {
    covrApplications(api).then(setCovrApps);
    api.library("").then((r) => {
      const g = r.resources.filter((x) => x.general);
      setGeneral(g);
      setCopy(g.map((x) => x.id));
    }, () => undefined);
  }, [api]);

  const pickCovr = (id: number | null) => {
    setCovrId(id);
    const a = covrApps.find((x) => x.id === id);
    if (a) {
      setCompany(a.company);
      setTitle(a.role);
    }
  };
  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api.addRole({ company, title, details, copy_ids: copy, covr_application_id: covrId });
      onCreated(r.role.id);
    } catch (e) {
      setError(errText(e));
      setBusy(false);
    }
  };

  return (
    <section className="qst-card qst-new-interview">
      <h2>{initialCompany ? `Another role at ${initialCompany}` : "A new interview"}</h2>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {covrApps.length > 0 && !initialCompany && (
        <label>
          Start from a Covr application (its advert, company research and your CV come with it)
          <select value={covrId ?? ""} onChange={(e) => pickCovr(e.target.value ? Number(e.target.value) : null)}>
            <option value="">No, I'll fill it in</option>
            {covrApps.map((a) => (
              <option key={a.id} value={a.id}>
                {[a.role, a.company].filter(Boolean).join(" at ") || `Application ${a.id}`}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="qst-form-grid qst-mt">
        <label>
          Company
          <input value={company} list="qst-company-names" maxLength={120} placeholder="e.g. Monzo" disabled={covrId !== null} onChange={(e) => setCompany(e.target.value)} autoFocus={!initialCompany} />
          <datalist id="qst-company-names">
            {companies.map((c) => (
              <option key={c.id} value={c.name} />
            ))}
          </datalist>
        </label>
        <label>
          Role
          <input value={title} maxLength={150} placeholder="e.g. Backend Engineer" disabled={covrId !== null} onChange={(e) => setTitle(e.target.value)} autoFocus={!!initialCompany} />
        </label>
      </div>
      <label className="qst-mt">
        Interview details (optional): the stage, the format, who you'll meet, anything you know
        <AutoText minRows={3} value={details} maxLength={4000} placeholder="e.g. First round, 45 minutes on video with the hiring manager. Mostly about my experience and why them." onChange={(e) => setDetails(e.target.value)} />
      </label>
      {general.length > 0 && (
        <div className="qst-mt">
          <span className="qst-label-text">Bring your generally useful resources</span>
          <ul className="qst-plain-list">
            {general.map((g) => (
              <li key={g.id}>
                <label className="qst-check">
                  <input type="checkbox" checked={copy.includes(g.id)} onChange={() => setCopy((c) => (c.includes(g.id) ? c.filter((x) => x !== g.id) : [...c, g.id]))} />
                  <span className="qst-grow">{g.title}</span>
                  <span className="qst-muted qst-small">{chars(g.chars)}</span>
                </label>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="qst-row qst-mt">
        <button className="qst-primary" disabled={busy || (!covrId && (!company.trim() || !title.trim()))} onClick={create}>
          {busy ? <Spinner /> : null} Create
        </button>
        {canCancel && (
          <button className="qst-quiet" onClick={onCancel}>
            Cancel
          </button>
        )}
        <span className="qst-muted qst-small">Next: add the job advert and other material, then work out the likely questions.</span>
      </div>
    </section>
  );
}

// -- one role --------------------------------------------------------------------------------------
type Step = "details" | "prep" | "practise";

function RolePanel({ shell, space, roleId, onDeleted }: { shell: Shell; space: Space; roleId: number; onDeleted: () => void }) {
  const api = useApi();
  const [d, setD] = useState<RoleDetail | null>(null);
  const [step, setStep] = useState<Step | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<null | { title: string; company: string }>(null);

  const load = useCallback(() => api.role(roleId).then(setD, (e) => setError(errText(e))), [api, roleId]);
  useEffect(() => {
    load();
  }, [load, shell.version]);
  useEffect(() => {
    if (d && step === null) {
      const answered = d.questions.filter((q) => q.bullets.trim()).length;
      setStep(d.sessions.length ? "practise" : d.questions.length ? (answered < d.questions.length ? "prep" : "practise") : "details");
    }
  }, [d, step]);

  if (!d || !step) return error ? <ErrorNote error={error} /> : null;
  const { role } = d;
  const answered = d.questions.filter((q) => q.bullets.trim()).length;
  const refresh = () => {
    load();
    shell.changed();
  };

  const saveNames = async () => {
    if (!renaming) return;
    try {
      if (renaming.title.trim() && renaming.title.trim() !== role.title) await api.updateRole(roleId, { title: renaming.title.trim() });
      if (renaming.company.trim() && renaming.company.trim() !== role.company) await api.renameCompany(role.company_id, renaming.company.trim());
      setRenaming(null);
      refresh();
    } catch (e) {
      setError(errText(e));
    }
  };
  const remove = async () => {
    if (!window.confirm(`Delete ${role.title} at ${role.company}, with its resources and prepared answers? Its practice interviews are kept.`)) return;
    try {
      await api.deleteRole(roleId);
      onDeleted();
    } catch (e) {
      setError(errText(e));
    }
  };

  return (
    <div className="qst-role">
      <ErrorNote error={error} onClose={() => setError(null)} />
      <div className="qst-row qst-wrap qst-role-head">
        {renaming ? (
          <>
            <input className="qst-small-input" value={renaming.title} maxLength={150} aria-label="Role" onChange={(e) => setRenaming({ ...renaming, title: e.target.value })} />
            <span className="qst-muted">at</span>
            <input className="qst-small-input" value={renaming.company} maxLength={120} aria-label="Company" onChange={(e) => setRenaming({ ...renaming, company: e.target.value })} />
            <button className="qst-small" onClick={saveNames}>
              Save
            </button>
            <button className="qst-small qst-quiet" onClick={() => setRenaming(null)}>
              Cancel
            </button>
          </>
        ) : (
          <>
            <h2 className="qst-grow">
              {role.title} <span className="qst-muted">at {role.company}</span>
            </h2>
            <button className="qst-small qst-quiet" onClick={() => setRenaming({ title: role.title, company: role.company })}>
              Rename
            </button>
            <button className="qst-small qst-quiet" onClick={remove}>
              Delete
            </button>
          </>
        )}
      </div>

      <div className="qst-steps" role="tablist" aria-label="Steps">
        <button role="tab" aria-selected={step === "details"} className={step === "details" ? "on" : ""} onClick={() => setStep("details")}>
          <span className="qst-step-n">1</span> Details and resources <span className="qst-muted">{d.resources.length || ""}</span>
        </button>
        <button role="tab" aria-selected={step === "prep"} className={step === "prep" ? "on" : ""} onClick={() => setStep("prep")}>
          <span className="qst-step-n">2</span> Likely questions{" "}
          <span className="qst-muted">{d.questions.length ? `${answered}/${d.questions.length} answered` : ""}</span>
        </button>
        <button role="tab" aria-selected={step === "practise"} className={step === "practise" ? "on" : ""} onClick={() => setStep("practise")}>
          <span className="qst-step-n">3</span> Practise <span className="qst-muted">{d.sessions.length ? `${d.sessions.length} done` : ""}</span>
        </button>
      </div>

      {step === "details" && (
        <>
          <DetailsCard detail={d} onSaved={refresh} />
          <RoleResources space={space} detail={d} onChange={refresh} />
          <div className="qst-row">
            <span className="qst-push" />
            <button className="qst-primary" onClick={() => setStep("prep")}>
              Next: likely questions
            </button>
          </div>
        </>
      )}
      {step === "prep" && <PrepCard detail={d} onChange={refresh} onNext={() => setStep("practise")} />}
      {step === "practise" && <PractiseCard shell={shell} space={space} detail={d} />}
    </div>
  );
}

function DetailsCard({ detail, onSaved }: { detail: RoleDetail; onSaved: () => void }) {
  const api = useApi();
  const [text, setText] = useState(detail.role.details);
  const [state, setState] = useState<"" | "saving" | "saved">("");
  useEffect(() => setText(detail.role.details), [detail.role.details]);
  const save = async () => {
    if (text === detail.role.details) return;
    setState("saving");
    await api.updateRole(detail.role.id, { details: text }).catch(() => undefined);
    setState("saved");
    onSaved();
    window.setTimeout(() => setState(""), 1500);
  };
  return (
    <section className="qst-card">
      <label>
        Interview details: the stage, the format, who you'll meet, anything you know
        <AutoText minRows={2} value={text} maxLength={4000} placeholder="e.g. First round, 45 minutes on video with the hiring manager." onChange={(e) => setText(e.target.value)} onBlur={save} />
      </label>
      <p className="qst-muted qst-small">{state === "saving" ? "Saving…" : state === "saved" ? "Saved." : "Saved when you click away. Claude uses this for the likely questions and the practice interview."}</p>
    </section>
  );
}

// -- resources -------------------------------------------------------------------------------------
function RoleResources({ space, detail, onChange }: { space: Space; detail: RoleDetail; onChange: () => void }) {
  const api = useApi();
  const { role, resources } = detail;
  const [paste, setPaste] = useState<{ title: string; text: string } | null>(null);
  const [library, setLibrary] = useState(false);
  const [renaming, setRenaming] = useState<{ id: number; title: string } | null>(null);
  const [covrApps, setCovrApps] = useState<CovrApplication[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    covrApplications(api).then(setCovrApps);
  }, [api]);

  const act = async (p: Promise<unknown>) => {
    setError(null);
    setBusy(true);
    try {
      await p;
      onChange();
      return true;
    } catch (e) {
      setError(errText(e));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const update = (r: Resource, patch: { title?: string; use_by_default?: boolean; general?: boolean }) => act(api.updateResource(r.id, patch));

  return (
    <section className="qst-card">
      <h2>Resources for this interview</h2>
      <p className="qst-muted qst-small">The job advert, company research, your CV, notes. Claude uses the ticked ones for the likely questions and the practice interview. ★ marks a resource as generally useful, so it's easy to find for your next interview.</p>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {resources.length === 0 && <p className="qst-muted">None yet. Start with the job advert.</p>}
      <ul className="qst-plain-list qst-role-res">
        {resources.map((r) => (
          <li key={r.id}>
            <input type="checkbox" checked={r.use_by_default} title="Use for the likely questions and in practice" aria-label={`Use ${r.title}`} onChange={(e) => update(r, { use_by_default: e.target.checked })} />
            {renaming?.id === r.id ? (
              <input
                className="qst-grow qst-small-input"
                value={renaming.title}
                maxLength={200}
                autoFocus
                aria-label="Title"
                onChange={(e) => setRenaming({ id: r.id, title: e.target.value })}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && renaming.title.trim()) update(r, { title: renaming.title.trim() }).then(() => setRenaming(null));
                  if (e.key === "Escape") setRenaming(null);
                }}
                onBlur={() => (renaming.title.trim() && renaming.title.trim() !== r.title ? update(r, { title: renaming.title.trim() }) : Promise.resolve()).then(() => setRenaming(null))}
              />
            ) : (
              <button className="qst-link-plain qst-grow qst-res-title" title="Rename" onClick={() => setRenaming({ id: r.id, title: r.title })}>
                {r.title}
              </button>
            )}
            <span className="qst-muted qst-small">{chars(r.chars)}</span>
            <button className={`qst-star ${r.general ? "on" : ""}`} aria-pressed={!!r.general} title={r.general ? "Generally useful (click to unmark)" : "Mark as generally useful"} onClick={() => update(r, { general: !r.general })}>
              {r.general ? "★" : "☆"}
            </button>
            <button className="qst-link qst-small" onClick={() => window.confirm(`Remove “${r.title}” from this interview?`) && act(api.deleteResource(r.id))}>
              Remove
            </button>
          </li>
        ))}
      </ul>

      {paste ? (
        <div className="qst-mt">
          <input value={paste.title} maxLength={200} placeholder="Title (e.g. Job advert, Hiring manager's LinkedIn)" aria-label="Title" onChange={(e) => setPaste({ ...paste, title: e.target.value })} />
          <AutoText minRows={5} value={paste.text} autoFocus placeholder="Paste the job advert, notes…" onChange={(e) => setPaste({ ...paste, text: e.target.value })} />
          <div className="qst-row qst-mt">
            <button className="qst-small" disabled={busy || !paste.text.trim()} onClick={() => act(api.addRoleResource(role.id, paste.text, paste.title)).then((ok) => ok && setPaste(null))}>
              Add
            </button>
            <button className="qst-small qst-quiet" onClick={() => setPaste(null)}>
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <div className="qst-row qst-wrap qst-mt">
          <button className="qst-small" onClick={() => setPaste({ title: "", text: "" })}>
            Paste text
          </button>
          <FileButton className="qst-small" accept=".pdf,.docx,.txt,.md" onFile={(f) => act(api.uploadRoleResource(role.id, f))}>
            Upload file
          </FileButton>
          <button className={`qst-small ${library ? "on" : ""}`} aria-expanded={library} onClick={() => setLibrary(!library)}>
            From another interview…
          </button>
          {covrApps.length > 0 && (
            <select className="qst-small-select" value="" aria-label="Add from a Covr application" onChange={(e) => e.target.value && act(api.covrImport(space.id, Number(e.target.value), role.id))}>
              <option value="">From a Covr application…</option>
              {covrApps.map((a) => (
                <option key={a.id} value={a.id}>
                  {[a.role, a.company].filter(Boolean).join(" at ")}
                </option>
              ))}
            </select>
          )}
          {busy && <Spinner />}
        </div>
      )}
      {library && <LibraryPicker roleId={role.id} onAdded={onChange} />}
      <CompanyPanel spaceId={space.id} roleId={role.id} prominent={false} suggest={role.company} onAdded={() => onChange()} />
    </section>
  );
}

/** Search every Interview prep resource (generally useful first) and copy one into this interview. */
function LibraryPicker({ roleId, onAdded }: { roleId: number; onAdded: () => void }) {
  const api = useApi();
  const [q, setQ] = useState("");
  const [items, setItems] = useState<LibraryItem[] | null>(null);
  const [added, setAdded] = useState<number[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const t = window.setTimeout(() => api.library(q.trim(), roleId).then((r) => setItems(r.resources), (e) => setError(errText(e))), q ? 250 : 0);
    return () => window.clearTimeout(t);
  }, [api, q, roleId]);
  const add = async (id: number) => {
    try {
      await api.copyResource(roleId, id);
      setAdded((a) => [...a, id]);
      onAdded();
    } catch (e) {
      setError(errText(e));
    }
  };
  return (
    <div className="qst-library qst-mt">
      <input type="search" value={q} placeholder="Search by title, company, role or words inside…" aria-label="Search resources" autoFocus onChange={(e) => setQ(e.target.value)} />
      <ErrorNote error={error} onClose={() => setError(null)} />
      {items === null ? (
        <Spinner />
      ) : items.length === 0 ? (
        <p className="qst-muted qst-small">{q ? "Nothing matches." : "No resources in other interviews yet."}</p>
      ) : (
        <ul className="qst-plain-list qst-company-list">
          {items.map((r) => (
            <li key={r.id} title={r.preview}>
              <span>
                <strong>
                  {r.general ? "★ " : ""}
                  {r.title}
                </strong>
                <span className="qst-muted qst-small">
                  {r.company ? `${r.company} · ${r.role_title}` : "Not tied to an interview"} · {chars(r.chars)}
                </span>
              </span>
              {added.includes(r.id) ? (
                <span className="qst-small qst-good-text">Added ✓</span>
              ) : (
                <button className="qst-small" onClick={() => add(r.id)}>
                  Add
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// -- likely questions and your bullet answers --------------------------------------------------------
function PrepCard({ detail, onChange, onNext }: { detail: RoleDetail; onChange: () => void; onNext: () => void }) {
  const api = useApi();
  const { role, questions, notes } = detail;
  const [job, setJob] = useState<Job | null>(null);
  const [own, setOwn] = useState("");
  const [notesMsg, setNotesMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const answered = questions.filter((q) => q.bullets.trim()).length;
  const groups = useMemo(() => {
    const cats = [...CATEGORIES, ...new Set(questions.map((q) => q.category || "Your questions").filter((c) => !CATEGORIES.includes(c)))];
    return cats.map((c) => ({ c, qs: questions.filter((q) => (q.category || "Your questions") === c) })).filter((g) => g.qs.length);
  }, [questions]);

  const generate = async () => {
    setError(null);
    try {
      setJob((await api.generateQuestions(role.id)).job);
    } catch (e) {
      setError(errText(e));
    }
  };
  const addOwn = async () => {
    if (own.trim().length < 3) return;
    try {
      await api.addPrep(role.id, own.trim());
      setOwn("");
      onChange();
    } catch (e) {
      setError(errText(e));
    }
  };
  const toNotes = async () => {
    setError(null);
    try {
      const r = await api.roleNotes(role.id);
      setNotesMsg(!r.available ? r.reason : r.sent ? `Saved ${r.sent} ${r.sent === 1 ? "answer" : "answers"} to “${r.topic}” in Orpheus Notes.` : "Notes already has your latest answers.");
      onChange();
    } catch (e) {
      setError(errText(e));
    }
  };

  return (
    <section className="qst-card qst-prep">
      <div className="qst-row qst-wrap">
        <h2 className="qst-grow">Likely questions</h2>
        {questions.length > 0 && (
          <span className="qst-muted qst-small">
            {answered} of {questions.length} answered
          </span>
        )}
      </div>
      <p className="qst-muted qst-small">
        The questions this interview is most likely to ask, from the role, its details and resources. Under each, write a few bullet points: the facts, the story (situation, what you did, the result), the numbers. One point per line. When you practise, the interviewer asks some of these, and the report says whether you used your points.
      </p>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {job || detail.generating ? (
        job ? (
          <JobPanel
            job={job}
            hint="Claude reads the role and its material: this takes up to a minute."
            onEnd={(j) => {
              setJob(null);
              if (j.state === "done") onChange();
              else if (j.error) setError(j.error);
            }}
          />
        ) : (
          <p className="qst-row qst-muted">
            <Spinner /> Claude is working out the likely questions…
          </p>
        )
      ) : questions.length === 0 ? (
        <div className="qst-empty">
          {detail.resources.length === 0 && <p className="qst-muted qst-small">Tip: add the job advert first (step 1): the questions get much more specific.</p>}
          <button className="qst-primary" onClick={generate}>
            Work out the likely questions
          </button>
        </div>
      ) : null}

      {groups.map((g) => (
        <div key={g.c} className="qst-prep-group">
          <h4>{g.c}</h4>
          {g.qs.map((q) => (
            <PrepItem key={q.id} q={q} onChange={onChange} onError={setError} />
          ))}
        </div>
      ))}

      {questions.length > 0 && (
        <>
          <div className="qst-row qst-mt">
            <input className="qst-grow" value={own} maxLength={400} placeholder="Add a question of your own…" aria-label="Add a question" onChange={(e) => setOwn(e.target.value)} onKeyDown={(e) => e.key === "Enter" && addOwn()} />
            <button className="qst-small" disabled={own.trim().length < 3} onClick={addOwn}>
              Add
            </button>
            <button className="qst-small" disabled={!!job || detail.generating} onClick={generate}>
              Suggest more
            </button>
          </div>
          <div className="qst-banner qst-banner-info qst-mt">
            <span className="qst-grow">
              {notes.available
                ? notes.pending
                  ? `${notes.pending} ${notes.pending === 1 ? "answer isn't" : "answers aren't"} in Orpheus Notes yet. They're saved to “${notes.topic}” when you start practising, or now.`
                  : `Your answers are in Orpheus Notes: “${notes.topic}”.`
                : notes.reason}
            </span>
            {notes.available && notes.pending > 0 && (
              <button className="qst-small" onClick={toNotes}>
                Save to Notes
              </button>
            )}
          </div>
          {notesMsg && <p className="qst-small qst-muted">{notesMsg}</p>}
          <div className="qst-row qst-mt">
            <span className="qst-push" />
            <button className="qst-primary" onClick={onNext}>
              Next: practise
            </button>
          </div>
        </>
      )}
    </section>
  );
}

/** One question with your bullets. Saved when you pause typing or click away. Enter starts a new point. */
function PrepItem({ q, onChange, onError }: { q: PrepQuestion; onChange: () => void; onError: (e: string) => void }) {
  const api = useApi();
  const [text, setText] = useState(q.bullets);
  const [state, setState] = useState<"" | "saving" | "saved">("");
  const saved = useRef(q.bullets);
  const timer = useRef<number | undefined>(undefined);
  const box = useRef<HTMLTextAreaElement>(null);

  const save = useCallback(
    async (value: string) => {
      window.clearTimeout(timer.current);
      if (value === saved.current) return;
      setState("saving");
      try {
        await api.updatePrep(q.id, { bullets: value });
        saved.current = value;
        setState("saved");
        onChange();
      } catch (e) {
        onError(errText(e));
        setState("");
      }
    },
    [api, q.id, onChange, onError],
  );
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const edit = (value: string) => {
    setText(value);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => save(value), 1500);
  };
  const keys = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey) return;
    e.preventDefault();
    const el = e.currentTarget;
    const at = el.selectionStart;
    const next = text.slice(0, at) + "\n- " + text.slice(el.selectionEnd);
    edit(next);
    window.requestAnimationFrame(() => box.current?.setSelectionRange(at + 3, at + 3));
  };
  const remove = async () => {
    if (text.trim() && !window.confirm("Delete this question and your answer?")) return;
    try {
      await api.deletePrep(q.id);
      onChange();
    } catch (e) {
      onError(errText(e));
    }
  };
  const inNotes = q.notes_hash !== "";

  return (
    <div className={`qst-prep-q ${text.trim() ? "done" : ""}`}>
      <div className="qst-row">
        <strong className="qst-grow">{q.question}</strong>
        {q.mine && <span className="qst-badge">yours</span>}
        <button className="qst-link qst-small" aria-label="Delete question" title="Delete question" onClick={remove}>
          ×
        </button>
      </div>
      {q.why && <p className="qst-muted qst-small">{q.why}</p>}
      <AutoText
        textRef={box}
        minRows={2}
        value={text}
        maxLength={6000}
        placeholder="- your first point"
        aria-label={`Your answer to: ${q.question}`}
        onFocus={() => !text && edit("- ")}
        onChange={(e) => edit(e.target.value)}
        onKeyDown={keys}
        onBlur={() => save(text.trim() === "-" ? "" : text)}
      />
      <span className="qst-muted qst-small">
        {state === "saving" ? "Saving…" : state === "saved" ? "Saved." : ""}
        {inNotes && q.notes_at ? ` In Notes since ${timeAgo(q.notes_at)}.` : ""}
      </span>
    </div>
  );
}

// -- practise ----------------------------------------------------------------------------------------
function PractiseCard({ shell, space, detail }: { shell: Shell; space: Space; detail: RoleDetail }) {
  const api = useApi();
  const { role, resources, questions, sessions } = detail;
  const offered = (shell.catalogue?.modes ?? []).filter((m) => space.modes.includes(m.key));
  const [mode, setMode] = useState<ModeKey>(role.setup.mode && space.modes.includes(role.setup.mode) ? role.setup.mode : space.default_mode);
  const [length, setLength] = useState(role.setup.length ?? 6);
  const [difficulty, setDifficulty] = useState<"gentle" | "realistic" | "tough">(role.setup.difficulty ?? "realistic");
  const [focus, setFocus] = useState<string[]>(role.setup.focus ?? []);
  const [usePrep, setUsePrep] = useState(role.setup.use_prep ?? true);
  const [chosen, setChosen] = useState<number[]>(resources.filter((r) => r.use_by_default).map((r) => r.id));
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const counts = offered.find((m) => m.key === mode)?.counts ?? "questions";
  const answered = questions.filter((q) => q.bullets.trim()).length;
  const toggle = <T,>(list: T[], v: T) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  const start = async () => {
    setStarting(true);
    setError(null);
    try {
      const r = await api.startSession({ space_id: space.id, mode, focus, resource_ids: chosen, context: "", length, difficulty, feedback: "as_you_go", role_id: role.id, use_prep: usePrep });
      shell.changed();
      shell.go("session", r.session.id);
    } catch (e) {
      setError(errText(e));
      setStarting(false);
    }
  };

  return (
    <>
      <section className="qst-card">
        <h2>Practise this interview</h2>
        <ErrorNote error={error} onClose={() => setError(null)} />
        <div className="qst-modes" role="radiogroup" aria-label="Mode">
          {offered.map((m) => (
            <label key={m.key} className={`qst-mode ${mode === m.key ? "on" : ""}`}>
              <input type="radio" name="iv-mode" checked={mode === m.key} onChange={() => setMode(m.key)} />
              <span>
                <strong>{m.name}</strong>
                <span className="qst-muted qst-small">{m.blurb}</span>
              </span>
            </label>
          ))}
        </div>
        <div className="qst-form-grid qst-mt">
          <label>
            {counts === "minutes" ? `About ${length} minutes` : `About ${length} questions`}
            <input type="range" min={counts === "minutes" ? 5 : 2} max={counts === "minutes" ? 45 : 15} step={1} value={length} onChange={(e) => setLength(Number(e.target.value))} />
          </label>
          <div>
            <span className="qst-label-text">Difficulty</span>
            <div className="qst-seg" role="radiogroup" aria-label="Difficulty">
              {DIFFICULTY.map((x) => (
                <button key={x.key} className={difficulty === x.key ? "on" : ""} aria-pressed={difficulty === x.key} onClick={() => setDifficulty(x.key)}>
                  {x.label}
                </button>
              ))}
            </div>
          </div>
        </div>
        {space.focus_areas.length > 0 && (
          <>
            <h4>Focus areas</h4>
            <div className="qst-chips">
              {space.focus_areas.map((f) => (
                <button key={f} className={`qst-chip ${focus.includes(f) ? "on" : ""}`} aria-pressed={focus.includes(f)} onClick={() => setFocus(toggle(focus, f))}>
                  {focus.includes(f) ? "✓ " : ""}
                  {f}
                </button>
              ))}
            </div>
          </>
        )}
        <label className="qst-check qst-mt">
          <input type="checkbox" checked={usePrep && questions.length > 0} disabled={questions.length === 0} onChange={(e) => setUsePrep(e.target.checked)} />
          {questions.length ? `Ask some of my ${questions.length} prepared questions (${answered} answered)` : "No prepared questions yet (step 2)"}
        </label>
        {resources.length > 0 && (
          <>
            <h4>Resources Claude can draw on</h4>
            <ul className="qst-plain-list">
              {resources.map((r) => (
                <li key={r.id}>
                  <label className="qst-check">
                    <input type="checkbox" checked={chosen.includes(r.id)} onChange={() => setChosen(toggle(chosen, r.id))} />
                    <span className="qst-grow">{r.title}</span>
                  </label>
                </li>
              ))}
            </ul>
          </>
        )}
        <div className="qst-start">
          <button className="qst-primary qst-big" onClick={start} disabled={starting}>
            {starting ? <Spinner /> : null} Start practice interview
          </button>
          <p className="qst-muted qst-small">
            {detail.notes.available && detail.notes.pending ? "Your new answers are saved to Orpheus Notes as it starts. " : ""}
            {shell.status?.settings.voice_input ? "Claude speaks first. Answer out loud, then press Space." : "Claude speaks first. Type your answers and press Enter."}
          </p>
        </div>
      </section>

      <section className="qst-card">
        <h2>Practice interviews for this role</h2>
        {sessions.length === 0 ? <p className="qst-muted">None yet. They'll all be listed here, with their scores.</p> : <SessionList sessions={sessions} shell={shell} />}
      </section>
    </>
  );
}

// -- sessions from before interviews were filed by company ------------------------------------------
function Unfiled({ sessions, companies, shell, onFiled }: { sessions: SessionRow[]; companies: Company[]; shell: Shell; onFiled: () => void }) {
  const api = useApi();
  const roles = companies.flatMap((c) => c.roles.map((r) => ({ id: r.id, label: `${c.name} · ${r.title}` })));
  return (
    <section className="qst-card qst-mt">
      <h2>Practice interviews not filed under a company</h2>
      <p className="qst-muted qst-small">File each under its company and role, so it's listed with that interview.</p>
      <ul className="qst-plain-list qst-company-list">
        {sessions.map((s) => (
          <li key={s.id}>
            <button className="qst-link-plain" onClick={() => shell.go("session", s.id)}>
              <strong>{s.title}</strong>
              <span className="qst-muted qst-small">
                {" "}
                {dateTime(s.started_at)}
                {s.score != null ? ` · ${s.score}/10` : ""}
              </span>
            </button>
            {roles.length > 0 ? (
              <select
                className="qst-small-select"
                value=""
                aria-label={`File ${s.title}`}
                onChange={(e) =>
                  e.target.value &&
                  api.fileSession(s.id, Number(e.target.value)).then(
                    () => (onFiled(), shell.changed()),
                    () => undefined,
                  )
                }
              >
                <option value="">File under…</option>
                {roles.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.label}
                  </option>
                ))}
              </select>
            ) : (
              <span className="qst-muted qst-small">Create the interview first</span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

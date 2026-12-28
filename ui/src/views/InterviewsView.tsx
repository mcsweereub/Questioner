import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Shell } from "../App";
import { useApi } from "../api";
import type { Company, CovrApplication, CvSummary, Job, LibraryItem, ModeKey, PrepQuestion, Resource, RoleDetail, SessionRow, Space } from "../types";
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
type RoleOption = { id: number; label: string };
const CV_FILES = ".pdf,.docx,.txt,.md";
const PREP_TIMES = [10, 15, 30, 45, 60, 90, 120, 180];
const ANSWER_TIMES = [30, 45, 60, 90, 120, 180, 240, 300];
const duration = (s: number) => (s < 60 || s % 30 ? `${s} seconds` : `${s / 60} ${s === 60 ? "minute" : "minutes"}`);
const chars = (n: number) => (n < 1000 ? `${n} chars` : `${Math.round(n / 1000)}k chars`);

/** Interview prep: a tab per company, a sub-tab per role there. Each role is a saved interview you come back
 *  to: its details and resources, the likely questions with your bullet answers, and its practice runs. */
export function InterviewsView({ shell, roleId }: { shell: Shell; roleId: number | null }) {
  const api = useApi();
  const [companies, setCompanies] = useState<Company[] | null>(null);
  const [unfiled, setUnfiled] = useState<SessionRow[]>([]);
  const [spaceId, setSpaceId] = useState<number | null>(null);
  const [adding, setAdding] = useState<{ company: string; forSession?: SessionRow } | null>(null);
  const [cv, setCv] = useState<CvSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    () =>
      api.interviews().then(
        (r) => {
          setCompanies(r.companies);
          setUnfiled(r.unfiled);
          setSpaceId(r.space_id);
          setCv(r.cv);
        },
        (e) => setError(errText(e)),
      ),
    [api],
  );
  useEffect(() => {
    load();
  }, [load, shell.version]);

  const roles = useMemo(() => (companies ?? []).flatMap((c) => c.roles.map((r) => ({ ...r, company: c.name }))), [companies]);
  const roleOptions: RoleOption[] = useMemo(() => roles.map((r) => ({ id: r.id, label: `${r.company} · ${r.title}` })), [roles]);
  const newFor = (s: SessionRow) => {
    setAdding({ company: "", forSession: s });
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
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
          key={adding?.forSession?.id ?? adding?.company ?? ""}
          companies={companies}
          company={adding?.company ?? ""}
          forSession={adding?.forSession ?? null}
          cv={cv}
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
            roles={roleOptions}
            onNewFor={newFor}
            onDeleted={() => {
              localStorage.removeItem(LAST_ROLE);
              shell.changed();
              shell.go("interviews");
            }}
          />
        )
      )}

      {unfiled.length > 0 && <Unfiled sessions={unfiled} roles={roleOptions} shell={shell} onFiled={load} onNewFor={newFor} />}
    </div>
  );
}

// -- a new interview -------------------------------------------------------------------------------
function NewInterview({ companies, company: initialCompany, forSession, cv, canCancel, onCancel, onCreated }: { companies: Company[]; company: string; forSession: SessionRow | null; cv: CvSummary | null; canCancel: boolean; onCancel: () => void; onCreated: (roleId: number) => void }) {
  const api = useApi();
  const [company, setCompany] = useState(initialCompany);
  const [title, setTitle] = useState("");
  const [details, setDetails] = useState("");
  const [covrApps, setCovrApps] = useState<CovrApplication[]>([]);
  const [covrId, setCovrId] = useState<number | null>(null);
  const [general, setGeneral] = useState<LibraryItem[]>([]);
  const [copy, setCopy] = useState<number[]>([]);
  const [withCv, setWithCv] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setCompany(initialCompany), [initialCompany]);
  useEffect(() => {
    covrApplications(api).then(setCovrApps);
    // Offered, not ticked: they may be about another company.
    api.library("").then((r) => setGeneral(r.resources.filter((x) => x.general && x.kind !== "cv")), () => undefined);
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
      const r = await api.addRole({ company, title, details, copy_ids: copy, covr_application_id: covrId, with_cv: withCv, file_session_id: forSession?.id ?? null });
      onCreated(r.role.id);
    } catch (e) {
      setError(errText(e));
      setBusy(false);
    }
  };

  return (
    <section className="qst-card qst-new-interview">
      <h2>{forSession ? `A new interview for “${forSession.title}”` : initialCompany ? `Another role at ${initialCompany}` : "A new interview"}</h2>
      {forSession && <p className="qst-muted qst-small">That practice session is filed under it once it's created.</p>}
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
      <div className="qst-mt">
        <span className="qst-label-text">Your CV</span>
        {cv ? (
          <label className="qst-check">
            <input type="checkbox" checked={withCv} onChange={(e) => setWithCv(e.target.checked)} />
            <span className="qst-grow">
              Start with {cv.title} <span className="qst-muted qst-small">(your latest CV, {chars(cv.chars)})</span>
            </span>
          </label>
        ) : (
          <p className="qst-muted qst-small">You'll add it in the next step: Claude needs it to know your background.</p>
        )}
        {covrId !== null && <p className="qst-muted qst-small">The CV you sent with the Covr application is used for this interview.</p>}
      </div>
      {general.length > 0 && (
        <div className="qst-mt">
          <span className="qst-label-text">Bring any of your generally useful resources?</span>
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

function RolePanel({ shell, space, roleId, roles, onNewFor, onDeleted }: { shell: Shell; space: Space; roleId: number; roles: RoleOption[]; onNewFor: (s: SessionRow) => void; onDeleted: () => void }) {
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
          <span className="qst-step-n">1</span> Details, CV and resources <span className="qst-muted">{d.cv ? d.resources.length || "" : "no CV yet"}</span>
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
          <CvCard detail={d} onChange={refresh} />
          <RoleResources space={space} detail={d} onChange={refresh} />
          <div className="qst-row">
            <span className="qst-push" />
            <button className="qst-primary" onClick={() => setStep("prep")}>
              Next: likely questions
            </button>
          </div>
        </>
      )}
      {step === "prep" && <PrepCard detail={d} onChange={refresh} onNext={() => setStep("practise")} onDetails={() => setStep("details")} />}
      {step === "practise" && <PractiseCard shell={shell} space={space} detail={d} roles={roles} onNewFor={onNewFor} onMoved={refresh} />}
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

// -- your CV ---------------------------------------------------------------------------------------
/** This interview's CV: Claude reads it so the questions fit what you've really done. */
function CvCard({ detail, onChange }: { detail: RoleDetail; onChange: () => void }) {
  const api = useApi();
  const { role, cv, latest_cv: latest } = detail;
  const others = detail.resources.filter((r) => r.kind !== "cv");
  const [changing, setChanging] = useState(false);
  const [paste, setPaste] = useState<{ title: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const act = async (p: Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await p;
      setChanging(false);
      setPaste(null);
      onChange();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const open = !cv || changing;

  return (
    <section className="qst-card qst-cv">
      <div className="qst-row">
        <h2 className="qst-grow">Your CV</h2>
        {busy && <Spinner />}
      </div>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {cv ? (
        <div className="qst-row qst-wrap">
          <strong className="qst-grow">{cv.title}</strong>
          <span className="qst-muted qst-small">
            {chars(cv.chars)} · added {timeAgo(cv.updated_at)}
          </span>
          {!changing && (
            <>
              <button className="qst-small" onClick={() => setChanging(true)}>
                Replace
              </button>
              <button className="qst-link qst-small" onClick={() => window.confirm(`Remove “${cv.title}” from this interview?`) && act(api.deleteResource(cv.id))}>
                Remove
              </button>
            </>
          )}
        </div>
      ) : (
        <p className="qst-banner qst-banner-info">No CV for this interview yet. Without it Claude doesn't know your background, so it can't ask about what you've really done (and may ask about a move you've already made).</p>
      )}
      <p className="qst-muted qst-small">Claude reads it for the likely questions and in the practice interview. New interviews start with your latest CV.</p>
      {open && (
        <>
          <div className="qst-row qst-wrap qst-mt">
            {latest && !cv && (
              <button className="qst-primary qst-small" disabled={busy} title={`“${latest.title}”, ${chars(latest.chars)}`} onClick={() => act(api.copyResource(role.id, latest.id, "cv"))}>
                Use your latest CV
              </button>
            )}
            <FileButton className="qst-small" accept={CV_FILES} disabled={busy} onFile={(f) => act(api.uploadRoleResource(role.id, f, "", "cv"))}>
              Upload your CV
            </FileButton>
            <button className="qst-small" onClick={() => setPaste({ title: "CV", text: "" })}>
              Paste it
            </button>
            {others.length > 0 && (
              <select className="qst-small-select" value="" aria-label="Use one of this interview's resources as your CV" onChange={(e) => e.target.value && act(api.updateResource(Number(e.target.value), { kind: "cv" }))}>
                <option value="">It's one of the resources below…</option>
                {others.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.title}
                  </option>
                ))}
              </select>
            )}
            {changing && (
              <button className="qst-small qst-quiet" onClick={() => (setChanging(false), setPaste(null))}>
                Cancel
              </button>
            )}
          </div>
          {paste && (
            <div className="qst-mt">
              <input value={paste.title} maxLength={200} aria-label="Title" onChange={(e) => setPaste({ ...paste, title: e.target.value })} />
              <AutoText minRows={6} value={paste.text} autoFocus placeholder="Paste your CV…" onChange={(e) => setPaste({ ...paste, text: e.target.value })} />
              <div className="qst-row qst-mt">
                <button className="qst-small" disabled={busy || !paste.text.trim()} onClick={() => act(api.addRoleResource(role.id, paste.text, paste.title, "cv"))}>
                  Save CV
                </button>
                <button className="qst-small qst-quiet" onClick={() => setPaste(null)}>
                  Cancel
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}

// -- resources -------------------------------------------------------------------------------------
function RoleResources({ space, detail, onChange }: { space: Space; detail: RoleDetail; onChange: () => void }) {
  const api = useApi();
  const { role } = detail;
  const resources = detail.resources.filter((r) => r.kind !== "cv");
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
      <p className="qst-muted qst-small">The job advert, company research, notes from the recruiter. Claude uses the ticked ones for the likely questions and the practice interview. ★ marks a resource as generally useful, so it's easy to find for your next interview.</p>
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
                  {r.kind === "cv" ? "CV: " : ""}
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
function PrepCard({ detail, onChange, onNext, onDetails }: { detail: RoleDetail; onChange: () => void; onNext: () => void; onDetails: () => void }) {
  const api = useApi();
  const { role, questions, notes } = detail;
  const [job, setJob] = useState<Job | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [own, setOwn] = useState("");
  const [notesMsg, setNotesMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const answered = questions.filter((q) => q.bullets.trim()).length;
  const groups = useMemo(() => {
    const cats = [...CATEGORIES, ...new Set(questions.map((q) => q.category || "Your questions").filter((c) => !CATEGORIES.includes(c)))];
    return cats.map((c) => ({ c, qs: questions.filter((q) => (q.category || "Your questions") === c) })).filter((g) => g.qs.length);
  }, [questions]);

  const generate = async (answeredGo?: "keep" | "save" | "remove") => {
    setError(null);
    setChoosing(false);
    try {
      setJob((await api.generateQuestions(role.id, answeredGo ? { replace: true, answered: answeredGo } : undefined)).job);
    } catch (e) {
      setError(errText(e));
    }
  };
  /** Regenerate: unanswered suggestions are replaced; you choose what happens to answered ones. */
  const regenerate = () => (answered ? setChoosing(true) : generate("keep"));
  const removeAnswered = () => {
    const unsaved = notes.available ? notes.pending : answered;
    if (unsaved && !window.confirm(`${unsaved} of your answers ${unsaved === 1 ? "isn't" : "aren't"} in Orpheus Notes and will be lost. Remove them anyway?`)) return;
    generate("remove");
  };
  const useLatestCv = async () => {
    if (!detail.latest_cv) return;
    try {
      await api.copyResource(role.id, detail.latest_cv.id, "cv");
      onChange();
    } catch (e) {
      setError(errText(e));
    }
  };
  const busy = !!job || detail.generating;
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
          <>
            <span className="qst-muted qst-small">
              {answered} of {questions.length} answered
            </span>
            <button className="qst-small" disabled={busy || choosing} onClick={regenerate}>
              Regenerate
            </button>
          </>
        )}
      </div>
      <p className="qst-muted qst-small">
        The questions this interview is most likely to ask, from the role, its details, your CV and the resources. Under each, write a few bullet points: the facts, the story (situation, what you did, the result), the numbers. One point per line. When you practise, the interviewer asks some of these, and the report says whether you used your points.
      </p>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {detail.cv ? (
        <p className="qst-muted qst-small">
          Using your CV (“{detail.cv.title}”).{" "}
          <button className="qst-link qst-small" onClick={onDetails}>
            Change
          </button>
        </p>
      ) : (
        <div className="qst-banner qst-banner-error qst-mt">
          <span className="qst-grow">Claude doesn't have your CV, so it can't tell what you've already done: questions about your background will be generic, or wrong.</span>
          {detail.latest_cv && (
            <button className="qst-small" title={`“${detail.latest_cv.title}”`} onClick={useLatestCv}>
              Use your latest CV
            </button>
          )}
          <button className="qst-small" onClick={onDetails}>
            Add your CV
          </button>
        </div>
      )}
      {detail.stale && !busy && !choosing && (
        <div className="qst-banner qst-banner-info qst-mt">
          <span className="qst-grow">The details, CV or resources have changed since these questions were worked out.</span>
          <button className="qst-small" onClick={regenerate}>
            Regenerate
          </button>
        </div>
      )}
      {choosing && (
        <div className="qst-card qst-choice qst-mt" role="group" aria-label="Regenerate the likely questions">
          <strong>Regenerate the likely questions</strong>
          <p className="qst-small">
            Claude works them out again from the details, CV and resources as they are now. The questions you haven't answered are replaced; questions you added yourself stay. You've answered {answered}: what should happen to {answered === 1 ? "it" : "them"}?
          </p>
          <div className="qst-row qst-wrap">
            <button className="qst-primary qst-small" onClick={() => generate("keep")}>
              Keep {answered === 1 ? "it" : "them"}
            </button>
            <button className="qst-small" disabled={!notes.available} title={notes.available ? `Saved to “${notes.topic}” first` : notes.reason} onClick={() => generate("save")}>
              Save to Notes, then remove
            </button>
            <button className="qst-small" onClick={removeAnswered}>
              Remove {answered === 1 ? "it" : "them"}
            </button>
            <button className="qst-small qst-quiet" onClick={() => setChoosing(false)}>
              Cancel
            </button>
          </div>
          {!notes.available && <p className="qst-muted qst-small">{notes.reason}</p>}
        </div>
      )}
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
          <button className="qst-primary" onClick={() => generate()}>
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
            <button className="qst-small" disabled={busy} onClick={() => generate()}>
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
function PractiseCard({ shell, space, detail, roles, onNewFor, onMoved }: { shell: Shell; space: Space; detail: RoleDetail; roles: RoleOption[]; onNewFor: (s: SessionRow) => void; onMoved: () => void }) {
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
  const oneWay = mode === "one_way";
  const [prepSeconds, setPrepSeconds] = useState(role.setup.prep_seconds ?? 30);
  const [answerSeconds, setAnswerSeconds] = useState(role.setup.answer_seconds ?? 120);
  const [rerecord, setRerecord] = useState(role.setup.rerecord ?? false);
  const [job, setJob] = useState<Job | null>(null); // one-way with no questions yet: working them out
  const answered = questions.filter((q) => q.bullets.trim()).length;
  const toggle = <T,>(list: T[], v: T) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  const start = async () => {
    setStarting(true);
    setError(null);
    try {
      const timings = oneWay ? { prep_seconds: prepSeconds, answer_seconds: answerSeconds, rerecord } : {};
      const r = await api.startSession({ space_id: space.id, mode, focus, resource_ids: chosen, context: "", length, difficulty, feedback: "as_you_go", role_id: role.id, use_prep: usePrep, ...timings });
      shell.changed();
      shell.go("session", r.session.id);
    } catch (e) {
      setError(errText(e));
      setStarting(false);
    }
  };

  const workOutThenStart = async () => {
    setStarting(true);
    setError(null);
    try {
      setJob((await api.generateQuestions(role.id)).job);
    } catch (e) {
      setError(errText(e));
      setStarting(false);
    }
  };
  const needsQuestions = oneWay && questions.length === 0;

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
          {oneWay ? (
            <>
              <label>
                Time to prepare
                <select value={prepSeconds} onChange={(e) => setPrepSeconds(Number(e.target.value))}>
                  {[...new Set([...PREP_TIMES, prepSeconds])].sort((a, b) => a - b).map((s) => (
                    <option key={s} value={s}>
                      {duration(s)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Time to answer
                <select value={answerSeconds} onChange={(e) => setAnswerSeconds(Number(e.target.value))}>
                  {[...new Set([...ANSWER_TIMES, answerSeconds])].sort((a, b) => a - b).map((s) => (
                    <option key={s} value={s}>
                      {duration(s)}
                    </option>
                  ))}
                </select>
              </label>
            </>
          ) : (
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
          )}
        </div>
        {oneWay && (
          <label className="qst-check qst-mt">
            <input type="checkbox" checked={rerecord} onChange={(e) => setRerecord(e.target.checked)} />
            Allow me to record an answer again
          </label>
        )}
        {!oneWay && space.focus_areas.length > 0 && (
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
        {oneWay && (
          <p className="qst-muted qst-small qst-mt">
            {questions.length ? `Questions come from your ${questions.length} likely questions (step 2), ones you haven't practised this way first.` : "Claude will work out the likely questions first (about a minute)."}
          </p>
        )}
        {!oneWay && (
          <label className="qst-check qst-mt">
            <input type="checkbox" checked={usePrep && questions.length > 0} disabled={questions.length === 0} onChange={(e) => setUsePrep(e.target.checked)} />
            {questions.length ? `Ask some of my ${questions.length} prepared questions (${answered} answered)` : "No prepared questions yet (step 2)"}
          </label>
        )}
        {resources.length > 0 && (
          <>
            <h4>Resources Claude can draw on</h4>
            <ul className="qst-plain-list">
              {resources.map((r) => (
                <li key={r.id}>
                  <label className="qst-check">
                    <input type="checkbox" checked={chosen.includes(r.id)} onChange={() => setChosen(toggle(chosen, r.id))} />
                    <span className="qst-grow">
                      {r.kind === "cv" ? "Your CV: " : ""}
                      {r.title}
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          </>
        )}
        <div className="qst-start">
          <button className="qst-primary qst-big" onClick={needsQuestions ? workOutThenStart : start} disabled={starting || (needsQuestions && detail.generating)}>
            {starting ? <Spinner /> : null} {needsQuestions ? "Work out the questions and start" : oneWay ? "Start one-way practice" : "Start practice interview"}
          </button>
          {job && (
            <JobPanel
              job={job}
              onEnd={(j) => {
                setJob(null);
                if (j.state === "done") start();
                else {
                  setStarting(false);
                  setError(j.error ?? "The questions couldn't be worked out.");
                }
              }}
            />
          )}
          <p className="qst-muted qst-small">
            {detail.notes.available && detail.notes.pending ? "Your new answers are saved to Orpheus Notes as it starts. " : ""}
            {oneWay ? "No interviewer: each question appears on screen and you answer against the clock. Feedback comes in the report." : shell.status?.settings.voice_input ? "Claude speaks first. Answer out loud, then press Space." : "Claude speaks first. Type your answers and press Enter."}
          </p>
        </div>
      </section>

      <section className="qst-card">
        <h2>Practice interviews for this role</h2>
        {sessions.length === 0 ? <p className="qst-muted">None yet. They'll all be listed here, with their scores.</p> : <SessionList sessions={sessions} shell={shell} />}
        {sessions.length > 0 && (
          <details className="qst-mt qst-move">
            <summary className="qst-muted qst-small">Is one of these for a different interview?</summary>
            <ul className="qst-plain-list qst-company-list">
              {sessions.map((s) => (
                <li key={s.id}>
                  <span>
                    {s.title} <span className="qst-muted qst-small">{dateTime(s.started_at)}</span>
                  </span>
                  <FileUnder
                    session={s}
                    roles={roles}
                    prompt="Move to…"
                    allowNone
                    onNew={() => onNewFor(s)}
                    onPick={(roleId) =>
                      api.fileSession(s.id, roleId).then(
                        () => onMoved(),
                        () => undefined,
                      )
                    }
                  />
                </li>
              ))}
            </ul>
          </details>
        )}
      </section>
    </>
  );
}

// -- sessions from before interviews were filed by company ------------------------------------------
function Unfiled({ sessions, roles, shell, onFiled, onNewFor }: { sessions: SessionRow[]; roles: RoleOption[]; shell: Shell; onFiled: () => void; onNewFor: (s: SessionRow) => void }) {
  const api = useApi();
  return (
    <section className="qst-card qst-mt">
      <h2>Practice interviews not filed under a company</h2>
      <p className="qst-muted qst-small">File each under its company and role (or start a new interview for it), so it's listed with that interview.</p>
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
            <FileUnder
              session={s}
              roles={roles}
              onNew={() => onNewFor(s)}
              onPick={(roleId) =>
                api.fileSession(s.id, roleId).then(
                  () => (onFiled(), shell.changed()),
                  () => undefined,
                )
              }
              prompt="File under…"
            />
          </li>
        ))}
      </ul>
    </section>
  );
}

/** A select: one of your interviews, a new interview for this session, or (when moving) not filed. */
function FileUnder({ session, roles, prompt, onPick, onNew, allowNone }: { session: SessionRow; roles: RoleOption[]; prompt: string; onPick: (roleId: number | null) => void; onNew: () => void; allowNone?: boolean }) {
  return (
    <select
      className="qst-small-select"
      value=""
      aria-label={`${prompt} ${session.title}`}
      onChange={(e) => {
        const v = e.target.value;
        if (v === "new") onNew();
        else if (v === "none") onPick(null);
        else if (v) onPick(Number(v));
      }}
    >
      <option value="">{prompt}</option>
      {roles
        .filter((r) => r.id !== session.role_id)
        .map((r) => (
          <option key={r.id} value={r.id}>
            {r.label}
          </option>
        ))}
      <option value="new">+ A new interview for it…</option>
      {allowNone && <option value="none">Not filed under an interview</option>}
    </select>
  );
}

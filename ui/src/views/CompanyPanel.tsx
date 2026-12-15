import { useEffect, useMemo, useState } from "react";
import { useApi } from "../api";
import type { CompanyAdded, InformantCompany, InformantHit, Job, Resource } from "../types";
import { ErrorNote, JobPanel, Spinner } from "../ui";

const shown = (c: InformantCompany) => c.title || c.name || c.company_number;

/** Company research from The Informant: a saved profile (or a new research run) becomes a resource.
 *  Hidden when The Informant isn't found. Collapsed unless `prominent` (interviews). */
export function CompanyPanel({ spaceId, roleId = null, prominent, suggest, onAdded }: { spaceId: number; roleId?: number | null; prominent: boolean; suggest: string; onAdded: (r: Resource) => void }) {
  const api = useApi();
  const [available, setAvailable] = useState(false);
  const [open, setOpen] = useState(prominent);
  const [companies, setCompanies] = useState<InformantCompany[] | null>(null);
  const [filter, setFilter] = useState("");
  const [hits, setHits] = useState<InformantHit[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [added, setAdded] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.informant().then((s) => setAvailable(s.available), () => undefined);
  }, [api]);
  useEffect(() => setOpen((o) => o || prominent), [prominent]);
  useEffect(() => {
    if (suggest) setFilter(suggest);
  }, [suggest]);
  // Its CLI takes a while to start (~15 s), so the list loads only once the panel is open.
  useEffect(() => {
    if (!available || !open || companies) return;
    api.informantSaved().then(
      (r) => setCompanies(r.companies),
      (e) => setError(String(e.message ?? e)),
    );
  }, [api, available, open, companies]);

  const matches = useMemo(() => {
    const words = filter.toLowerCase().split(/\s+/).filter((w) => w && !["ltd", "limited", "plc"].includes(w));
    const list = companies ?? [];
    if (!words.length) return list.slice(0, 6);
    return list.filter((c) => words.some((w) => `${c.title ?? ""} ${c.name ?? ""} ${c.company_number}`.toLowerCase().includes(w))).slice(0, 6);
  }, [companies, filter]);

  if (!available) return null;

  const done = (r: CompanyAdded) => {
    onAdded(r.resource);
    setAdded((a) => (a.includes(r.company.name) ? a : [...a, r.company.name]));
  };

  const use = async (number: string) => {
    setBusy(number);
    setError(null);
    try {
      done(await api.informantUse(spaceId, number, roleId));
    } catch (e) {
      setError(String((e as Error).message ?? e));
    } finally {
      setBusy(null);
    }
  };

  const search = async () => {
    setSearching(true);
    setError(null);
    try {
      setHits((await api.informantSearch(filter.trim())).results);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    } finally {
      setSearching(false);
    }
  };

  const research = async (number: string) => {
    setError(null);
    try {
      setJob((await api.informantLookup(spaceId, number, "", roleId)).job);
      setHits(null);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };

  const ended = (j: Job) => {
    if (j.state === "done" && j.result) {
      done(j.result as unknown as CompanyAdded);
      setJob(null);
      api.informantSaved(true).then((r) => setCompanies(r.companies), () => undefined);
    }
  };

  if (!open) {
    return (
      <section className="qst-card qst-company">
        <div className="qst-row">
          <span className="qst-grow qst-muted qst-small">Talking about a company? Add its research from The Informant.</span>
          <button className="qst-small" onClick={() => setOpen(true)}>
            Company research
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className="qst-card qst-company">
      <h2>Company research</h2>
      <p className="qst-muted qst-small">From The Informant: what the company does, its products, history and recent news become material, so Claude can ask about the company.</p>
      <ErrorNote error={error} onClose={() => setError(null)} />
      <input
        value={filter}
        maxLength={120}
        placeholder="Company name or number…"
        aria-label="Find a company"
        onChange={(e) => {
          setFilter(e.target.value);
          setHits(null);
        }}
      />
      {companies === null && !error ? (
        <p className="qst-row qst-muted qst-small qst-mt">
          <Spinner /> Asking The Informant which companies it has researched…
        </p>
      ) : (
        <ul className="qst-plain-list qst-company-list">
          {matches.map((c) => (
            <li key={c.company_number} className="qst-row">
              <span className="qst-grow">
                <strong>{shown(c)}</strong>
                <span className="qst-muted qst-small">
                  {" "}
                  {c.company_number}
                  {c.generated_at ? ` · researched ${c.generated_at.slice(0, 10)}` : ""}
                </span>
              </span>
              {added.includes(shown(c)) ? (
                <span className="qst-small qst-good-text">Added ✓</span>
              ) : (
                <button className="qst-small" disabled={busy !== null} onClick={() => use(c.company_number)}>
                  {busy === c.company_number ? "Adding…" : "Add"}
                </button>
              )}
            </li>
          ))}
          {companies && matches.length === 0 && <li className="qst-muted qst-small">No researched company matches “{filter.trim()}”.</li>}
        </ul>
      )}

      {job ? (
        <div className="qst-mt">
          <JobPanel job={job} onEnd={ended} hint="Research takes a few minutes. You can carry on setting up meanwhile." />
          {(job.state === "queued" || job.state === "running") && (
            <button className="qst-small qst-quiet qst-mt" onClick={() => api.cancelJob(job.id).then(() => setJob(null), () => undefined)}>
              Stop research
            </button>
          )}
        </div>
      ) : (
        filter.trim().length >= 2 &&
        companies !== null && (
          <div className="qst-mt">
            {hits === null ? (
              <button className="qst-small qst-quiet" disabled={searching} onClick={search}>
                {searching ? "Searching Companies House…" : `Not there? Find “${filter.trim()}” on Companies House`}
              </button>
            ) : hits.length === 0 ? (
              <p className="qst-muted qst-small">Companies House has no match. The Informant covers UK companies only: for others, paste your own notes as a resource.</p>
            ) : (
              <>
                <p className="qst-muted qst-small">Research one now (a few minutes; it's saved in The Informant too):</p>
                <ul className="qst-plain-list qst-company-list">
                  {hits.slice(0, 6).map((h) => (
                    <li key={h.company_number} className="qst-row">
                      <span className="qst-grow">
                        <strong>{h.title}</strong>
                        <span className="qst-muted qst-small">
                          {" "}
                          {h.company_number}
                          {h.status ? ` · ${h.status}` : ""}
                          {h.address ? ` · ${h.address}` : ""}
                        </span>
                      </span>
                      <button className="qst-small" onClick={() => research(h.company_number)}>
                        Research
                      </button>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
        )
      )}
    </section>
  );
}

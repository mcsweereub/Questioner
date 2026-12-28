import { useEffect, useRef, useState, type ReactNode } from "react";
import { useApi } from "./api";
import type { Job, ModeKey } from "./types";

export function PageHead({ title, sub, children }: { title: ReactNode; sub?: ReactNode; children?: ReactNode }) {
  return (
    <header className="qst-page-head">
      <div>
        <h1>{title}</h1>
        {sub && <p className="qst-muted">{sub}</p>}
      </div>
      {children && <div className="qst-row">{children}</div>}
    </header>
  );
}

export function ErrorNote({ error, onClose }: { error?: string | null; onClose?: () => void }) {
  if (!error) return null;
  return (
    <div className="qst-banner qst-banner-error" role="alert">
      <span>{error}</span>
      {onClose && (
        <button className="qst-link qst-push" onClick={onClose}>
          Dismiss
        </button>
      )}
    </div>
  );
}

export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  const d = Math.round(s / 86400);
  return d < 14 ? `${d} day${d === 1 ? "" : "s"} ago` : new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  return new Date(iso).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export const MODE_NAMES: Record<ModeKey, string> = {
  interview: "Interview",
  one_way: "One-way interview",
  discussion: "Discussion",
  teach: "Teach me",
  quiz: "Quiz me",
  pitch: "Pitch",
  think_aloud: "Think aloud",
};

/** Milliseconds as m:ss. */
export function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** A space's colour (palette slot 0..7) as a CSS variable. */
export const slot = (n: number | null | undefined) => `var(--qst-p${Math.max(0, Math.min(7, n ?? 0))})`;

/** A button that opens a file picker. */
export function FileButton({ accept, onFile, children, className, disabled }: { accept: string; onFile: (f: File) => void; children: ReactNode; className?: string; disabled?: boolean }) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <>
      <button type="button" className={className} disabled={disabled} onClick={() => ref.current?.click()}>
        {children}
      </button>
      <input
        ref={ref}
        type="file"
        accept={accept}
        hidden
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
          e.target.value = "";
        }}
      />
    </>
  );
}

export function Spinner() {
  return <span className="qst-spinner" aria-hidden="true" />;
}

/** Follows one job until it ends: its latest message and its error. */
export function JobPanel({ job, onEnd, hint }: { job: Job; onEnd?: (j: Job) => void; hint?: string }) {
  const api = useApi();
  const [j, setJ] = useState<Job>(job);
  const ended = useRef(false);
  useEffect(() => {
    setJ(job);
    ended.current = false;
  }, [job]);
  useEffect(() => {
    if (j.state !== "queued" && j.state !== "running") {
      if (!ended.current) {
        ended.current = true;
        onEnd?.(j);
      }
      return;
    }
    const t = window.setInterval(() => {
      api.job(j.id).then(
        (r) => setJ(r.job),
        () => undefined,
      );
    }, 1200);
    return () => window.clearInterval(t);
  }, [api, j, onEnd]);
  const running = j.state === "queued" || j.state === "running";
  if (!running && j.state === "done") return null;
  return (
    <div className={`qst-job ${running ? "" : "qst-job-" + j.state}`} role="status" aria-live="polite">
      <div className="qst-row qst-job-head">
        {running && <Spinner />}
        <strong>{j.label}</strong>
        <span className="qst-muted">{j.state === "queued" ? "waiting…" : running ? "working…" : j.state}</span>
      </div>
      {j.messages.length > 0 && running && <div className="qst-job-msg">{j.messages[j.messages.length - 1]}</div>}
      {j.error && <div className="qst-error-text">{j.error}</div>}
      {running && hint && <div className="qst-muted qst-small">{hint}</div>}
    </div>
  );
}

/** A text area that grows with its content. */
export function AutoText(props: React.TextareaHTMLAttributes<HTMLTextAreaElement> & { minRows?: number; textRef?: React.RefObject<HTMLTextAreaElement | null> }) {
  const { minRows = 3, textRef, ...rest } = props;
  const own = useRef<HTMLTextAreaElement>(null);
  const ref = textRef ?? own;
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight + 2, 900)}px`;
  }, [props.value]);
  return <textarea ref={ref} rows={minRows} {...rest} />;
}

/** A list of short strings edited as one per line. */
export function LinesInput({ value, onChange, placeholder, rows = 4 }: { value: string[]; onChange: (v: string[]) => void; placeholder?: string; rows?: number }) {
  const [text, setText] = useState(value.join("\n"));
  const last = useRef(value.join("\n"));
  useEffect(() => {
    const joined = value.join("\n");
    if (joined !== last.current) {
      setText(joined);
      last.current = joined;
    }
  }, [value]);
  return (
    <AutoText
      minRows={rows}
      value={text}
      placeholder={placeholder}
      onChange={(e) => {
        setText(e.target.value);
        const v = e.target.value.split("\n").map((s) => s.trim()).filter(Boolean);
        last.current = v.join("\n");
        onChange(v);
      }}
    />
  );
}

export function Score({ value, max = 10 }: { value: number; max?: number }) {
  return (
    <span className="qst-score" aria-label={`${value} out of ${max}`}>
      <strong>{value}</strong>
      <span>/{max}</span>
    </span>
  );
}

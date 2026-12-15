import { useEffect, useRef, useState } from "react";
import { useApi } from "../api";
import type { Job, SessionQuestion } from "../types";
import { AutoText, ErrorNote, JobPanel, Spinner } from "../ui";

const SUGGESTIONS = [
  "Which of my answers was weakest, and why?",
  "Did I answer the questions that were actually asked?",
  "Where did I ramble or lose the thread?",
  "How could I make my first answer stronger?",
  "What should I practise before the real thing?",
];

/** Ask Claude about how a session went. Answers come from the transcript, report and measured delivery;
 *  each quote is checked against the transcript and links to its turn. */
export function AskPanel({ sessionId, questions, jobs, onChange, onQuote }: {
  sessionId: number;
  questions: SessionQuestion[];
  jobs: Job[];
  onChange: () => void;
  onQuote: (turn: number) => void;
}) {
  const api = useApi();
  const [q, setQ] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [asked, setAsked] = useState("");
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const running = jobs.find((j) => j.kind === "ask" && (j.state === "queued" || j.state === "running"));
    if (running && !job) setJob(running);
  }, [jobs, job]);
  useEffect(() => {
    if (questions.length) endRef.current?.scrollIntoView({ block: "nearest" });
  }, [questions.length]);

  const ask = async (text: string) => {
    const t = text.trim();
    if (t.length < 2 || job) return;
    setError(null);
    try {
      setJob((await api.ask(sessionId, t)).job);
      setAsked(t);
      setQ("");
    } catch (e) {
      setError(String((e as Error).message ?? e));
    }
  };
  const remove = async (id: number) => {
    await api.deleteQuestion(id).catch(() => undefined);
    onChange();
  };

  return (
    <section className="qst-card qst-ask">
      <h2>Ask about this session</h2>
      <p className="qst-muted qst-small">Claude answers from your transcript, report and measured delivery, quoting your words.</p>
      <ErrorNote error={error} onClose={() => setError(null)} />
      <div className="qst-ask-list">
        {questions.map((h) => (
          <div key={h.id} className="qst-ask-item">
            <div className="qst-ask-q">
              <span>{h.question}</span>
              <button className="qst-quiet qst-small" aria-label="Delete this question" title="Delete" onClick={() => remove(h.id)}>
                ✕
              </button>
            </div>
            <p className="qst-ask-a qst-pre-line">{h.answer}</p>
            {h.quotes.length > 0 && (
              <ul className="qst-ask-quotes">
                {h.quotes.map((x, i) => (
                  <li key={i}>
                    <button className="qst-link-plain" onClick={() => onQuote(x.turn)} title="Show in the transcript">
                      <span className="qst-turn-ref">T{x.turn}</span> “{x.quote}”
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
        {job && (
          <div className="qst-ask-item">
            <div className="qst-ask-q">
              <span>{asked || "Your question"}</span>
            </div>
            <JobPanel
              job={job}
              onEnd={(j) => {
                setJob(null);
                if (j.state === "failed") setError(j.error ?? "Claude couldn't answer.");
                onChange();
              }}
              hint="Usually 5 to 15 seconds."
            />
          </div>
        )}
        <div ref={endRef} />
      </div>
      {questions.length === 0 && !job && (
        <div className="qst-chips qst-mt">
          {SUGGESTIONS.map((s) => (
            <button key={s} className="qst-chip" onClick={() => ask(s)}>
              {s}
            </button>
          ))}
        </div>
      )}
      <div className="qst-ask-input qst-mt">
        <AutoText
          minRows={2}
          value={q}
          maxLength={1000}
          placeholder="e.g. How did I handle the follow-up about testing?"
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              ask(q);
            }
          }}
          aria-label="Your question"
        />
        <button className="qst-primary" disabled={!!job || q.trim().length < 2} onClick={() => ask(q)}>
          {job ? <Spinner /> : null} Ask
        </button>
      </div>
    </section>
  );
}

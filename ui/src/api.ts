import { createContext, useContext } from "react";
import type { PcmResponse } from "./speech";
import type { LocalEngine, Company, LibraryItem, NotesResult, PrepQuestion, RoleDetail, Catalogue, CompanyAdded, InformantCompany, InformantHit, CovrApplication, CovrExport, CovrStatus, Job, NotesExport, NotesStatus, TranscriptHit, Progress, TtsInfo, RecordingState, Resource, SessionDetail, SessionRow, Settings, Space, Status, SystemInfo, Turn, TurnEvent, VoiceInfo, VoiceResult, CvSummary, ResourceKind } from "./types";

type Query = Record<string, string | number | boolean | null | undefined>;

function qs(q?: Query): string {
  if (!q) return "";
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

/** A File as base64 (without the data: prefix), for JSON uploads. */
export function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",", 2)[1] ?? "");
    r.onerror = () => reject(r.error ?? new Error("Couldn't read the file"));
    r.readAsDataURL(file);
  });
}

async function errorText(r: Response): Promise<string> {
  let msg = (await r.text()).slice(0, 400);
  try {
    const j = JSON.parse(msg);
    const d = j.detail;
    msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((e: { msg: string; loc?: string[] }) => `${e.loc?.slice(-1)[0] ?? ""}: ${e.msg}`).join("; ") : msg;
  } catch {
    /* not JSON */
  }
  return msg || `${r.status}`;
}

export type SpaceInput = Partial<Omit<Space, "id" | "key" | "builtin" | "session_count" | "last_session_at" | "resource_count">>;

export function createApi(base: string, token?: string) {
  const headers: Record<string, string> = token ? { "X-Hub-Token": token } : {};

  async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
    const r = await fetch(base + path, {
      method,
      headers: body === undefined ? headers : { ...headers, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!r.ok) throw new Error(await errorText(r));
    return r.json() as Promise<T>;
  }
  const get = <T,>(path: string, q?: Query) => call<T>("GET", path + qs(q));
  type JobRes = { job: Job };

  /** One conversation turn: the reply streams back as NDJSON events (read with fetch, never a URL token). */
  async function turn(
    sessionId: number,
    body: { kind?: string; text?: string; spoken?: boolean; audio_ms?: number; lead_ms?: number | null; recording_id?: string },
    onEvent: (e: TurnEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    const r = await fetch(`${base}/api/sessions/${sessionId}/turn`, {
      method: "POST",
      headers: { ...headers, "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
    if (!r.ok || !r.body) throw new Error(await errorText(r));
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let nl: number;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (line) onEvent(JSON.parse(line) as TurnEvent);
      }
    }
    if (buf.trim()) onEvent(JSON.parse(buf) as TurnEvent);
  }

  return {
    status: () => get<Status>("/api/status"),
    system: () => get<SystemInfo>("/api/system"),
    catalogue: () => get<Catalogue>("/api/catalogue"),
    settings: () => get<{ settings: Settings }>("/api/settings"),
    saveSettings: (s: Partial<Settings>) => call<{ settings: Settings }>("PUT", "/api/settings", s),

    spaces: () => get<{ spaces: Space[] }>("/api/spaces"),
    space: (id: number) => get<{ space: Space; resources: Resource[]; sessions: SessionRow[] }>(`/api/spaces/${id}`),
    addSpace: (s: SpaceInput) => call<{ space: Space }>("POST", "/api/spaces", s),
    updateSpace: (id: number, s: SpaceInput) => call<{ space: Space }>("PUT", `/api/spaces/${id}`, s),
    resetSpace: (id: number) => call<{ space: Space }>("POST", `/api/spaces/${id}/reset`),
    deleteSpace: (id: number) => call<{ ok: boolean }>("DELETE", `/api/spaces/${id}`),
    copySpace: (id: number) => call<{ space: Space }>("POST", `/api/spaces/${id}/copy`),
    draftSpace: (description: string) => call<JobRes>("POST", "/api/spaces/draft", { description }),

    addResource: (spaceId: number, text: string, title = "", use_by_default = true) =>
      call<{ resource: Resource }>("POST", `/api/spaces/${spaceId}/resources`, { text, title, use_by_default }),
    uploadResource: async (spaceId: number, file: File, use_by_default = true) =>
      call<{ resource: Resource }>("POST", `/api/spaces/${spaceId}/resources/upload`, { filename: file.name, data_base64: await fileToBase64(file), use_by_default }),
    updateResource: (id: number, r: { title?: string; text?: string; use_by_default?: boolean; general?: boolean; kind?: ResourceKind }) => call<{ resource: Resource }>("PUT", `/api/resources/${id}`, r),
    deleteResource: (id: number) => call<{ ok: boolean }>("DELETE", `/api/resources/${id}`),

    sessions: (spaceId?: number) => get<{ sessions: SessionRow[] }>("/api/sessions", { space_id: spaceId }),
    startSession: (body: { space_id: number; mode: string; focus: string[]; resource_ids: number[]; context: string; length: number; difficulty: string; feedback: string; covr_application_id?: number | null; covr_label?: string; role_id?: number | null; use_prep?: boolean; prep_seconds?: number; answer_seconds?: number; rerecord?: boolean }) =>
      call<SessionDetail & { notes?: NotesResult }>("POST", "/api/sessions", body),
    fileSession: (id: number, role_id: number | null) => call<unknown>("POST", `/api/sessions/${id}/file`, { role_id }),

    interviews: () => get<{ space_id: number; companies: Company[]; unfiled: SessionRow[]; cv: CvSummary | null }>("/api/interviews"),
    addRole: (body: { company?: string; title?: string; details?: string; copy_ids?: number[]; covr_application_id?: number | null; with_cv?: boolean; file_session_id?: number | null }) =>
      call<RoleDetail>("POST", "/api/roles", body),
    role: (id: number) => get<RoleDetail>(`/api/roles/${id}`),
    updateRole: (id: number, body: { title?: string; details?: string }) => call<RoleDetail>("PUT", `/api/roles/${id}`, body),
    deleteRole: (id: number) => call<{ ok: boolean }>("DELETE", `/api/roles/${id}`),
    renameCompany: (id: number, name: string) => call<unknown>("PUT", `/api/companies/${id}`, { name }),
    addRoleResource: (roleId: number, text: string, title = "", kind: ResourceKind = "") =>
      call<{ resource: Resource }>("POST", `/api/roles/${roleId}/resources`, { text, title, kind }),
    uploadRoleResource: async (roleId: number, file: File, title = "", kind: ResourceKind = "") =>
      call<{ resource: Resource }>("POST", `/api/roles/${roleId}/resources/upload`, { filename: file.name, data_base64: await fileToBase64(file), title, kind }),
    copyResource: (roleId: number, resource_id: number, kind?: ResourceKind) =>
      call<{ resource: Resource }>("POST", `/api/roles/${roleId}/resources/copy`, kind === undefined ? { resource_id } : { resource_id, kind }),
    library: (q: string, roleId?: number) => get<{ resources: LibraryItem[] }>("/api/library", { q, role_id: roleId }),
    /** replace: regenerate (unanswered suggestions are replaced); answered: what happens to answered ones. */
    generateQuestions: (roleId: number, opts?: { replace: boolean; answered: "keep" | "save" | "remove" }) =>
      call<JobRes>("POST", `/api/roles/${roleId}/questions/generate`, opts ?? {}),
    addPrep: (roleId: number, question: string) => call<{ question: PrepQuestion }>("POST", `/api/roles/${roleId}/questions`, { question }),
    updatePrep: (id: number, body: { question?: string; bullets?: string }) => call<{ question: PrepQuestion }>("PUT", `/api/prep/${id}`, body),
    deletePrep: (id: number) => call<{ ok: boolean }>("DELETE", `/api/prep/${id}`),
    roleNotes: (roleId: number) => call<NotesResult>("POST", `/api/roles/${roleId}/notes`),
    session: (id: number) => get<SessionDetail>(`/api/sessions/${id}`),
    renameSession: (id: number, title: string) => call<unknown>("PUT", `/api/sessions/${id}`, { title }),
    turn,
    /** One-way practice: store question number `question` and your answer (no Claude call). */
    answerOneWay: (sessionId: number, body: { question: number; text: string; spoken?: boolean; audio_ms?: number; lead_ms?: number | null; used_ms?: number; recording_id?: string }) =>
      call<{ turns: Turn[] }>("POST", `/api/sessions/${sessionId}/answer`, body),
    correctTurn: (id: number, text: string) => call<{ turn: Turn }>("PUT", `/api/turns/${id}`, { text }),
    endSession: (id: number, report = true) => call<SessionDetail>("POST", `/api/sessions/${id}/end`, { report }),
    rerunReport: (id: number) => call<JobRes>("POST", `/api/sessions/${id}/report`),
    reopenSession: (id: number) => call<SessionDetail>("POST", `/api/sessions/${id}/reopen`),
    deleteSession: (id: number) => call<{ ok: boolean }>("DELETE", `/api/sessions/${id}`),

    voice: () => get<VoiceInfo>("/api/voice"),
    voicePrepare: () => call<{ model: string; model_status: string }>("POST", "/api/voice/prepare"),
    voiceStart: (session_id: number) => call<{ recording: RecordingState }>("POST", "/api/voice/start", { session_id }),
    voiceState: () => get<{ recording: RecordingState | null }>("/api/voice/state"),
    voiceStop: (id: string) => call<VoiceResult>("POST", "/api/voice/stop", { id }),
    voiceCancel: (id: string) => call<{ ok: boolean }>("POST", "/api/voice/cancel", { id }),

    fixTranscript: (sessionId: number) => call<JobRes>("POST", `/api/sessions/${sessionId}/transcript/fix`),
    recheckTranscript: (sessionId: number) => call<JobRes>("POST", `/api/sessions/${sessionId}/transcript/recheck`),
    undoFix: (turnId: number, n: number) => call<{ turn: Turn }>("DELETE", `/api/turns/${turnId}/fixes/${n}`),
    informant: () => get<CovrStatus>("/api/informant"),
    informantSaved: (fresh = false) => get<{ companies: InformantCompany[] }>("/api/informant/saved" + qs({ fresh: fresh || undefined })),
    informantSearch: (q: string) => get<{ results: InformantHit[] }>("/api/informant/search" + qs({ q })),
    informantUse: (space_id: number, company_number: string, role_id: number | null = null) =>
      call<CompanyAdded>("POST", "/api/informant/use", { space_id, company_number, role_id }),
    informantLookup: (space_id: number, company_number: string, website = "", role_id: number | null = null) =>
      call<JobRes>("POST", "/api/informant/lookup", { space_id, company_number, website, role_id }),
    covr: () => get<CovrStatus>("/api/covr"),
    covrApplications: () => get<{ applications: CovrApplication[] }>("/api/covr/applications"),
    covrImport: (space_id: number, application_id: number, role_id: number | null = null) =>
      call<{ resources: Resource[]; context: string; application: { id: number; label: string } }>("POST", "/api/covr/import", { space_id, application_id, role_id }),
    covrDraft: (sessionId: number) => call<JobRes>("POST", `/api/sessions/${sessionId}/covr/draft`),
    covrSend: (sessionId: number, body: { items: { item: number; question: string; answer: string }[]; scope: "general" | "application"; application_id?: number | null }) =>
      call<{ covr_exports: CovrExport[] }>("POST", `/api/sessions/${sessionId}/covr/send`, body),

    searchTranscripts: (q: string, spaceId?: number) => get<{ results: TranscriptHit[] }>("/api/transcripts", { q, space_id: spaceId }),
    saveTranscript: (sessionId: number) => call<{ path: string; folder: string }>("POST", `/api/sessions/${sessionId}/transcript/save`),
    openPath: (path: string, reveal = false) => call<{ ok: boolean }>("POST", "/api/open", { path, reveal }),
    ask: (sessionId: number, question: string) => call<JobRes>("POST", `/api/sessions/${sessionId}/ask`, { question }),
    deleteQuestion: (id: number) => call<{ ok: boolean }>("DELETE", `/api/questions/${id}`),
    progress: (spaceId?: number) => get<Progress>("/api/progress", { space_id: spaceId }),
    openSessionDone: () => call<{ ok: boolean }>("POST", "/api/open-session/done"),
    notes: () => get<NotesStatus>("/api/notes"),
    saveNotes: (sessionId: number, items: { segment_idx: number | null; topic: string }[]) =>
      call<{ notes_exports: NotesExport[] }>("POST", `/api/sessions/${sessionId}/notes`, { items }),
    tts: () => get<TtsInfo>("/api/tts"),
    ttsPrepare: (engine: LocalEngine, voice: string) => call<{ status: string }>("POST", "/api/tts/prepare", { engine, voice }),
    /** A whole WAV (voice samples). */
    ttsSpeak: async (engine: LocalEngine, text: string, voice: string, rate: number): Promise<ArrayBuffer> => {
      const r = await fetch(`${base}/api/tts/speak`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ engine, text: text.slice(0, 2000), voice, rate }),
      });
      if (!r.ok) throw new Error(await errorText(r));
      return r.arrayBuffer();
    },
    /** One sentence as raw 16-bit mono PCM, streamed as it's made (speech.ts plays it as it arrives). */
    ttsStream: async (engine: LocalEngine, text: string, voice: string, rate: number, signal?: AbortSignal): Promise<PcmResponse> => {
      const r = await fetch(`${base}/api/tts/stream`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ engine, text: text.slice(0, 2000), voice, rate }),
        signal,
      });
      if (!r.ok || !r.body) throw new Error(r.ok ? "No audio" : await errorText(r));
      return { sampleRate: Number(r.headers.get("X-Sample-Rate")) || 24000, body: r.body };
    },

    turnAudio: async (turnId: number): Promise<ArrayBuffer> => {
      const r = await fetch(`${base}/api/turns/${turnId}/audio`, { headers });
      if (!r.ok) throw new Error(await errorText(r));
      return r.arrayBuffer();
    },

    job: (id: string) => get<{ job: Job }>(`/api/jobs/${id}`),
    cancelJob: (id: string) => call<{ ok: boolean }>("POST", `/api/jobs/${id}/cancel`),
  };
}

export type Api = ReturnType<typeof createApi>;
export const ApiContext = createContext<Api | null>(null);
export function useApi(): Api {
  const api = useContext(ApiContext);
  if (!api) throw new Error("ApiContext missing");
  return api;
}

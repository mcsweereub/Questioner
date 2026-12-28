export type ModeKey = "interview" | "one_way" | "discussion" | "teach" | "quiz" | "pitch" | "think_aloud";

export interface Settings {
  turn_model: string;
  report_model: string;
  spelling: "british" | "american";
  speak_replies: boolean;
  voice: string;
  speech_rate: number;
  name: string;
  voice_input: boolean;
  hands_free: boolean;
  stt_model: "small.en" | "base.en" | "tiny.en";
  polish: boolean;
  input_device: string;
  auto_end_seconds: number;
  covr_dir: string;
  tts_engine: "browser" | LocalEngine;
  piper_voice: string;
  phonon_voice: string;
  transcript_dir: string;
  informant_dir: string;
  recheck_model: "large-v3-turbo" | "medium.en" | "small.en";
  keep_audio: boolean;
  my_words: string;
  fix_transcript: boolean;
}

export interface VoiceInfo {
  available: boolean;
  reason: string;
  devices: { index: number; name: string; default: boolean }[];
  models: { id: string; label: string }[];
  model: string;
  model_status: "idle" | "loading" | "ready" | "error";
  model_error: string;
  models_dir: string;
  polish_model: string;
  polish_status: string;
  polish_error?: string;
  recheck_models?: { id: string; label: string }[];
}

export interface RecordingState {
  id: string;
  session_id: number;
  level: number;
  speaking: boolean;
  elapsed_ms: number;
  silence_ms: number;
  has_speech: boolean;
  auto_end: boolean;
  auto_end_ms: number;
  /** One-way mode: the answer's time limit (0 = none). */
  limit_ms: number;
  limit_reached: boolean;
  pending: number;
  text: string;
  errors: string[];
  model_status: string;
  model_error: string;
}

export interface VoiceResult {
  id: string;
  text: string;
  audio_ms: number;
  lead_ms: number | null;
  error: string;
  finish_ms: number;
}

export interface Job {
  id: string;
  kind: string;
  label: string;
  lane: string;
  session_id: number | null;
  state: "queued" | "running" | "done" | "failed" | "cancelled";
  messages: string[];
  error: string | null;
  result: Record<string, unknown> | null;
  created_at: string;
  finished_at: string | null;
}

export interface Status {
  app: string;
  version: string;
  revision: number;
  counts: { spaces: number; sessions: number; live: number };
  jobs: Job[];
  settings: Settings;
  turn_model: string;
  report_model: string;
  hub_model: string | null;
  open_session: number | null;
}

export interface SystemInfo {
  claude_cli: string | null;
  models: { id: string; label: string }[];
  data_dir: string;
  default_turn_model: string;
  default_report_model: string;
}

export interface ModeInfo {
  key: ModeKey;
  name: string;
  blurb: string;
  report: "answers" | "discussion";
  counts: "questions" | "minutes";
}

export interface Catalogue {
  modes: ModeInfo[];
  difficulty: string[];
  feedback: string[];
}

export interface RubricItem {
  name: string;
  description: string;
}

export interface Space {
  id: number;
  key: string | null;
  builtin: boolean;
  name: string;
  description: string;
  persona: string;
  modes: ModeKey[];
  default_mode: ModeKey;
  rubric: RubricItem[];
  focus_areas: string[];
  context_label: string;
  memory: string;
  turn_model: string;
  report_model: string;
  color: number;
  archived: boolean;
  session_count?: number;
  last_session_at?: string | null;
  resource_count?: number;
}

export interface Resource {
  id: number;
  space_id: number;
  title: string;
  filename: string;
  text: string;
  use_by_default: boolean;
  chars: number;
  created_at: string;
  /** The interview role it belongs to (Interview prep); null = the space's own. */
  role_id?: number | null;
  /** Generally useful: found first when adding from the library. */
  general?: boolean;
  /** "cv": the user's CV (an interview has one). */
  kind?: ResourceKind;
}

export type ResourceKind = "" | "cv";

/** A CV as offered or shown (no text). */
export interface CvSummary {
  id: number;
  title: string;
  filename: string;
  chars: number;
  updated_at: string;
  role_id: number | null;
}

/** A resource found in the library (any interview's, or a generally useful one). */
export interface LibraryItem {
  id: number;
  role_id: number | null;
  title: string;
  filename: string;
  general: boolean;
  kind: ResourceKind;
  chars: number;
  preview: string;
  role_title: string | null;
  company: string | null;
  updated_at: string;
}

export interface RoleSummary {
  id: number;
  company_id: number;
  title: string;
  details: string;
  questions: number;
  answered: number;
  sessions: number;
  last_session: string | null;
  active_at: string;
}

export interface Company {
  id: number;
  name: string;
  company_number: string;
  roles: RoleSummary[];
  active_at: string;
}

export interface Role {
  id: number;
  company_id: number;
  company: string;
  company_number: string;
  title: string;
  details: string;
  setup: { mode?: ModeKey; length?: number; difficulty?: "gentle" | "realistic" | "tough"; focus?: string[]; use_prep?: boolean; prep_seconds?: number; answer_seconds?: number; rerecord?: boolean };
  covr_application_id: number | null;
  covr_label: string;
  updated_at: string;
}

export interface PrepQuestion {
  id: number;
  role_id: number;
  idx: number;
  question: string;
  category: string;
  why: string;
  bullets: string;
  mine: boolean;
  notes_hash: string;
  notes_at: string | null;
}

export interface RoleDetail {
  role: Role;
  resources: Resource[];
  questions: PrepQuestion[];
  sessions: SessionRow[];
  generating: boolean;
  /** This interview's CV, and (when it has none) your latest from another interview, to offer. */
  cv: CvSummary | null;
  latest_cv: CvSummary | null;
  /** The details, CV or ticked resources changed since the questions were made. */
  stale: boolean;
  notes: { available: boolean; topic: string; pending: number; reason: string };
}

export interface NotesResult {
  available: boolean;
  sent: number;
  topic?: string;
  reason: string;
}

export interface Setup {
  focus: string[];
  resource_ids: number[];
  context: string;
  length: number;
  difficulty: "gentle" | "realistic" | "tough";
  feedback: "as_you_go" | "end";
  covr_application_id?: number | null;
  covr_label?: string;
  /** One-way practice: the questions and timings. */
  one_way?: { questions: string[]; prep_seconds: number; answer_seconds: number; rerecord: boolean };
}

export interface SessionRow {
  id: number;
  space_id: number | null;
  space_name: string;
  title: string;
  mode: ModeKey;
  status: "live" | "ended" | "reported";
  started_at: string;
  ended_at: string | null;
  report_error: string;
  setup: Setup;
  score: number | null;
  answers: number;
  color: number | null;
  role_id?: number | null;
  role_title?: string | null;
  company?: string | null;
}

export interface RubricScore {
  criterion: string;
  score: number;
  evidence: string;
  comment: string;
}

export interface ReportItem {
  prompt: string;
  turns: number[];
  you_said: string;
  worked: string;
  improve: string;
  stronger_answer: string;
  reusable: boolean;
  general_question: string;
}

export interface Delivery {
  answers: number;
  total_words?: number;
  avg_words?: number;
  max_words?: number;
  long_answers?: number;
  fillers?: number;
  fillers_per_100?: number;
  spoken_answers?: number;
  wpm?: number | null;
  avg_lead_seconds?: number | null;
  per_answer?: { turn: number; words: number; seconds: number | null }[];
}

export interface Report {
  title: string;
  summary: string;
  overall_score: number;
  rubric: RubricScore[];
  strengths: string[];
  improvements: string[];
  items: ReportItem[];
  topics: { title: string; summary: string; key_points: string[]; first_turn: number; last_turn: number; tags: string[] }[];
  next_steps: string[];
  delivery: Delivery;
  /** One-way practice: time used against the limit, per question. */
  timing?: { question: string; turn: number; used_seconds: number; limit_seconds: number; ran_out: boolean; answered: boolean }[];
  generated_at: string;
}

export interface Session extends Omit<SessionRow, "score" | "answers" | "color"> {
  system: string;
  turn_model: string;
  report: Report | null;
  report_model: string;
  covr_draft: CovrDraft | null;
}

export interface CovrDraft {
  answers: { item: number; question: string; answer: string; changes: string }[];
  model: string;
  generated_at: string;
}

export interface CovrExport {
  id: number;
  item: number;
  question: string;
  answer: string;
  scope: "general" | "application";
  application_id: number | null;
  fact_id: number | null;
  sent_at: string;
}

export interface SessionQuestion {
  id: number;
  question: string;
  answer: string;
  quotes: { turn: number; quote: string }[];
  model: string;
  error: string;
  created_at: string;
}

export interface TranscriptHit extends SessionRow {
  matches: { idx: number; speaker: "claude" | "you"; snippet: string }[];
  match_count: number;
}

export interface NotesExport {
  id: number;
  segment_idx: number | null;
  topic: string;
  saved_at: string;
}

export interface NotesStatus {
  available: boolean;
  reason: string;
  topics: string[];
}

/** Voices made on this PC by the backend (tts.py): Phonon (natural) or Piper (older). */
export type LocalEngine = "phonon" | "piper";

export interface LocalVoice {
  id: string;
  label: string;
  status: "missing" | "downloading" | "loading" | "ready" | "loaded" | "error";
  error: string;
}

export interface TtsEngine {
  id: LocalEngine;
  label: string;
  available: boolean;
  reason: string;
  voices: LocalVoice[];
  default: string;
  folder: string;
}

export interface TtsInfo {
  engines: TtsEngine[];
}

export interface ProgressPoint {
  id: number;
  space_id: number | null;
  space_name: string;
  title: string;
  mode: ModeKey;
  started_at: string;
  minutes: number | null;
  score: number | null;
  rubric: Record<string, number>;
  answers: number;
  delivery: { avg_words: number | null; wpm: number | null; fillers_per_100: number | null; avg_lead_seconds: number | null };
}

export interface Progress {
  points: ProgressPoint[];
  criteria: string[];
  summary: { sessions: number; answers: number; minutes: number; avg_score: number | null; early_avg: number | null; recent_avg: number | null; window: number };
  latest: { id: number; title: string; started_at: string; improvements: string[]; next_steps: string[] } | null;
}

/** A company The Informant has researched (its index). */
export interface InformantCompany {
  company_number: string;
  name: string | null;
  title: string | null;
  status: string | null;
  website: string | null;
  description: string | null;
  sectors: string[] | null;
  generated_at: string | null;
}

/** A Companies House match (to research a company that isn't saved yet). */
export interface InformantHit {
  company_number: string;
  title: string;
  status?: string | null;
  date_of_creation?: string | null;
  address?: string | null;
}

export interface CompanyAdded {
  resource: Resource;
  company: { name: string; company_number: string };
}

export interface CovrStatus {
  available: boolean;
  reason: string;
  dir: string;
}

export interface CovrApplication {
  id: number;
  company: string;
  role: string;
  location: string;
  status: string;
  updated_at: string;
}

export interface Turn {
  id: number;
  session_id: number;
  idx: number;
  speaker: "claude" | "you";
  kind: "speech" | "start" | "hint" | "skip" | "wrap" | "retry" | "question";
  text: string;
  spoken: number;
  audio_ms: number | null;
  lead_ms: number | null;
  edited: number;
  error: string;
  created_at: string;
  /** The speech model's own text before Claude's fixes ("" = not checked since the last re-check). */
  heard?: string;
  heard_by?: string;
  doubts?: string[];
  fixes?: TurnFix[];
}

/** A word Claude found mis-heard: what the speech model wrote and what you said. */
export interface TurnFix {
  heard: string;
  meant: string;
  why: string;
}

export interface Segment {
  id: number;
  idx: number;
  title: string;
  summary: string;
  key_points: string[];
  tags: string[];
  first_turn: number | null;
  last_turn: number | null;
}

export interface SessionDetail {
  session: Session;
  turns: Turn[];
  segments: Segment[];
  covr_exports: CovrExport[];
  notes_exports: NotesExport[];
  questions: SessionQuestion[];
  /** Turn ids whose recording is kept (on this PC). */
  audio_turns?: number[];
  busy: boolean;
  jobs: Job[];
  space: Space | null;
  job?: Job;
}

export type TurnEvent =
  | { type: "user"; turn: Turn }
  | { type: "delta"; text: string }
  | { type: "done"; turn: Turn; ended: boolean }
  | { type: "error"; message: string; turn?: Turn };

export interface SpaceDraft {
  name: string;
  description: string;
  persona: string;
  modes: ModeKey[];
  rubric: RubricItem[];
  focus_areas: string[];
}

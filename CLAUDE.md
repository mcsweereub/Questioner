# Questioner

Spoken practice conversations with your own Claude Code: mock interviews first, plus any field set up as
a "space" (development, design, hydroponics, marketing, business, your own). One module of the user's hub
(see ../TheInformantGUI/CLAUDE.md for the hub design: pywebview + React + FastAPI, hub contract v1; Orpheus,
formerly MyHub, itself is C:\Code\Orpheus). Works standalone (`questioner-gui`) and as a hub tab (`manifest.json`,
`QuestionerModule`). Built from ../Covr's structure. PLAN.md holds the agreed design and build order.

## Rules
- Don't edit `hubcontract.py` here: it's a copy of `shared/hubcontract.py` in the Orpheus repo (`scripts/sync-contract.ps1` there updates it).
- The session token is never optional and only accepted as the X-Hub-Token header (the turn stream is read
  with fetch(), never EventSource/WebSocket: HubGuard refuses websockets). CORS/framing only for explicit
  origins. Request bodies are strict pydantic models (extra="forbid", bounded).
- Claude only through `claude.py`, in step with Covr's claude.py: `claude -p`, `--tools ""`,
  `--strict-mcp-config`, empty temp cwd, ANTHROPIC_API_KEY/HUB_TOKEN stripped, token counts (never content)
  to HUB_USAGE_FILE. Two ways in: `complete()` (structured, `--json-schema`: reports, drafts) and
  `Conversation` (one process per live call, stream-json in/out, `--include-partial-messages`).
  Models: reports `choose_model` (HUB_CLAUDE_MODEL > space > settings > Opus); turns `choose_turn_model`
  (space > settings > Sonnet; MyHub's model deliberately doesn't apply: speed matters mid-call).
  Tests never run real Claude: FakeClaude via `create_app(complete=...)`, FakeConversation via `Live(factory)`.
- Live calls (`live.py`): one turn at a time per session (Busy -> 409). The reply is produced on a worker
  thread and stored when complete, even if the client disconnects. A dead or reaped conversation is
  restarted with `prompts.resume_message` (the transcript so far). `END_MARK` ([[END]]) is stripped by
  `EndFilter` before any text reaches the UI or speech. Messages from the app start with `APP_PREFIX`.
- Prompts (`prompts.py`): material (resources, space memory, transcript) is fenced in tags and is not
  instructions; GROUND_RULES on every call (nothing invented about the user, "you", never guess pronouns).
  Stronger answers use bracketed placeholders for details the user didn't give. Spoken turns: SPOKEN_STYLE
  (no markdown, short). Report schema changes need the UI types (ui/src/types.ts) changed too.
- Delivery stats (`delivery.py`) are measured, never asked of Claude; pace only from spoken turns.
- Spaces: built-in `key`s are stable (never rename); built-ins can be hidden or reset, not deleted. Each
  report replaces the space's `memory` with its merged memory (<= 4000 chars).
- Covr only through `covr.py` (its `covr <cmd> --json` CLI, cwd = Covr's folder, HUB_TOKEN stripped), never
  its database. Facts go in with source `practice`; `covr_exports` records each sent report item so nothing
  goes twice. Covr drafts (`prompts.CovrDraft`) use only the user's words: no placeholders, nothing added.
  Tests fake the CLI runner (test_covr.py); smoke runs set COVR_DATA_DIR to a scratch folder, never .covr_data.
- The Informant only through its `--json` CLI (`informant.py`, kept in step with Covr's informant.py; cwd =
  its folder, HUB_TOKEN stripped), never imported. Profile files are read only via its `list` index, inside
  its output folder. `brief()` leaves people out. Lookups (quick depth) run on the `lookup` job lane, one at a
  time; they write to The Informant's own output/, so smoke runs never start one. Tests fake run/popen
  (test_informant.py).
- Notes only through MyHub's inbox (`notes.py`: HUB_NOTES_INBOX, write .tmp then rename to .json; HUB_NOTES_DIR
  read-only for topic titles). `notes_exports` records what went where. Standalone there's no inbox: say so.
- Local voices (`tts.py`, research in docs/voice-research.md): `Engine` base with two engines. Phonon
  (default, `ptts` wheel, phonon-31m-en + phonon-voices pinned to a revision, files into
  models_dir()/phonon; one model speaks every voice; `ptts.set_num_threads(THREADS)`; `phonon_text` fixes
  "£5.50"/"50p"; speech rate -> `duration_delta`). Piper is the fallback (models_dir()/piper; 4 intra-op
  threads, no spinning: the default spinning pool slowed it 30x while Whisper re-checked). The UI asks
  `/api/tts/stream` per sentence (raw 16-bit PCM, X-Sample-Rate; made on a worker thread into a queue so a
  slow reader never holds the voice lock) and plays each piece with Web Audio as it arrives (not
  <audio>/blob URLs: hubcontract's CSP stays as is); speechSynthesis speaks any sentence that fails.
  `/api/tts/speak` (whole WAV) serves the blind comparison (VoiceCompare.tsx). Tests use fake
  loaders/downloaders; scripts/voice_bench.py measures the real thing.
- The `questioner` CLI (`cli.py`) and `skill.md` change together (tests/test_cli.py), then re-run
  `uv run questioner install-skill`. `prepare` stores the session and sets meta `open_session`; the UI
  opens it from /api/status and clears it (POST /api/open-session/done). Shared logic is in `actions.py`.
- Progress (`progress.py`) only reads stored reports and delivery: nothing new is asked of Claude.
- Transcripts (`transcripts.py`): Markdown files only into the transcripts folder (setting `transcript_dir`,
  QUESTIONER_TRANSCRIPT_DIR), never overwriting. `/api/open` only opens files inside that folder (explorer
  /select or os.startfile, never a shell). Search reads stored turns only.
- Ask about a session: a job on the research lane with the turn model, one at a time per session (409).
  `prompts.ask_*` fence report, delivery, transcript and earlier questions; `checked_quotes` keeps only quotes
  found in the transcript and fixes their turn numbers. Stored in `session_questions`.
- Interviews (`interviews.py`, Interview prep only; other spaces keep SetupView): `companies` (names unique
  ignoring case) > `roles` (a saved interview; the same title at the same company is the same role) >
  sessions (`role_id`). Role resources have `role_id` and stay out of the space's own list; `general` marks
  generally useful ones; `library()` lists each copy once. One resource per role has `kind` 'cv'
  (`interviews.set_cv` replaces it; new roles copy the latest; the prep prompt fences it as <cv>).
  Earlier practice (`weak_spots`, from any interview) is a gauge of skills only: the prompts forbid taking
  topics, companies or recruiters' remarks from it, and role sessions are told the space memory may be about
  other companies. `roles.prep_inputs` fingerprints details + CV + ticked resources (`stale`); Regenerate
  replaces unanswered suggestions only after Claude answers, and "save" sends to Notes before anything goes. Likely questions (`prompts.PrepQuestions`, report
  model, a `prep` job on the research lane, one at a time per role) go in `prep_questions` with the user's
  bullets. Bullets go to Orpheus Notes only by append (the inbox can't edit): `notes_hash` records what was
  sent, a changed answer is appended again with "(updated)". Sent on session start and on Save to Notes.
  `setup["prep"]` is the snapshot practice uses (`<prepared_questions>` / `<prepared_answers>` fences).
- Segments (topics) are stored per session from the report: they're the input for "Save to Notes" later.
- Browser speech output (engine "browser", and the fallback) is speechSynthesis. The automatic voice is local only: online voices send
  text to Microsoft and are used only when picked by name (`speech.ts` `isOnline`).
- Microphone (`voice.py`): MyHub's module browser denies permission requests, so capture must be in the
  backend (sounddevice, WASAPI devices, resampled to 16 kHz + faster-whisper), not getUserMedia. Turn ends
  on Space/Done or `auto_end_seconds` (15) of silence; Esc cancels. Phrases are
  transcribed while the user talks; provisional snapshots only when the worker is idle, and the segmenter
  resets its snapshot state only if the snapshot was accepted (otherwise words get dropped). Live model
  `base.en` by default; the `Polisher` re-checks each whole answer (chunks of phrases <= CHUNK_MS, primed
  with "My words" + session terms) with setting `recheck_model` (large-v3-turbo default) and replaces the turn
  text only if it wasn't edited (clearing Claude's fixes); the report waits for pending re-checks. Tests
  (test_voice.py, test_fixes.py) feed synthetic audio and a fake transcriber: never a real mic or model.
- Recordings (`voice.AudioStore`, data_dir()/audio/<session>/<turn>.wav) never leave the PC. They're deleted
  when the report is written, after KEEP_DAYS (14) unreported, or with the session, unless `keep_audio`.
  Only GET /api/turns/{id}/audio serves them.
- Fixes (`fixes.py`): Claude (turn model) may only swap short mis-heard spans in uncorrected spoken answers;
  `fixes.check` refuses anything changing fillers or negations, or > 6/8 words. The speech model's text stays
  in `turns.heard`, each fix in `turns.fixes` (undoable). They run once per re-check before the report
  (setting `fix_transcript`), or on demand. Delivery stats must keep coming from the user's real words.
- UI styles stay scoped under `.qst` with `--qst-*` tokens mapped from `--hub-*` (also MyHub's
  `--hub-text`/`--hub-subtext`). Base copied from Covr's styles.css. No global CSS, no router touching the
  URL. Fonts bundled. `--sp` = the current space's palette colour.

## Checks
- `uv run pytest`, `uv run ruff check src tests`; UI: `cd ui; npm run build` (runs tsc). Node is on the
  PowerShell PATH, not Git Bash (`cmd //c "npm run build"` works from Bash).
- Smoke test: `HUB_TOKEN=<16+ chars> QUESTIONER_DATA_DIR=<scratch> uv run questioner-api --port 8836 --db
  <scratch>.sqlite3`, drive a session over HTTP (stream the turn endpoint), then screenshot
  `http://127.0.0.1:8836/#token=...&view=X` (X = home, setup:<id>, session:<id>, space:<id>, settings) with
  headless Edge. Real Claude uses the user's plan: keep smoke runs to a few turns. Never point experiments
  at the user's .questioner_data.

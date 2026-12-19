# Questioner: plan

Spoken practice conversations with your own Claude Code, tuned to one field at a time. Interview prep is the
first use. The same engine also runs conversations about development, design, hydroponics, marketing,
business and fields you add yourself. Every session ends with a report. Interview answers can go to Covr, and
later any session can be saved to MyHub Notes as topics.

Same structure as Covr/Momentum: FastAPI backend + React UI, standalone (`questioner-gui`) and as a MyHub
module (`manifest.json`, hub contract v1, `hubcontract.py` copied verbatim). Claude only through `claude -p`
(no tools, empty temp folder, your plan, token counts to `HUB_USAGE_FILE`).

## Concepts

**Space**: one field, such as Interview prep, Software development, Design, Hydroponics, Marketing or
Business, plus any you add. Each space has:
- a persona and the expertise it brings (an interviewer at a hiring company, a senior engineer, a grower…);
- the modes it offers (below) and a default;
- a feedback rubric (an interview scores structure, evidence, relevance and concision; a design crit scores
  rationale and user focus; hydroponics scores accuracy and practicality);
- **resources**: pasted text or uploaded .pdf/.docx/.md/.txt (a job ad, your CV, a nutrient chart, a brief),
  each switched on or off per session;
- **focus areas**: topics to steer towards ("system design", "pH and EC", "pricing strategy");
- **space memory**: a short running summary of past sessions (what you've covered, recurring weaknesses,
  what you said you'd work on). Claude reads it, so sessions build on each other.

Built-in spaces are editable templates. A new space can be drafted by Claude from a one-line description.

**Mode**: what kind of conversation it is.
| Mode | Claude's role |
|---|---|
| Interview | Asks questions and follows up on vague answers. Stays in character until the end. |
| Discussion | A peer who talks it through with you, challenges you and adds ideas. |
| Teach me | A Socratic tutor who explains, then checks what you understood. |
| Quiz me | Short questions on the resources or focus areas, with feedback as you go or at the end. |
| Pitch | You present, then Claude asks the hard questions an investor, client or panel would. |
| Think aloud | You talk through a problem and Claude asks clarifying questions. It doesn't solve the problem for you. |

**Session**: setup → call → report → follow-ups (Covr, Notes).
- *Setup*: space, mode, resources, focus, length (number of questions or minutes), difficulty, and, for an
  interview, the role. **Start from a Covr application** fills in the job ad, the company research and your
  CV, so the mock interview is for that exact job.
- *Call*: Claude speaks, you answer out loud, and the transcript builds live. You can type instead at any
  point. Before answering, Claude may ask a clarifying question ("Which project do you mean?"). Controls:
  repeat, skip, "give me a hint", pause, end.
- *Report* (Opus, about 30–60 s):
  - overall summary and rubric scores, each with quotes from what you said as evidence;
  - per question: what you said, what worked, what to improve, and a stronger version built **only from your
    own facts** (Covr's no-invented-facts rule);
  - delivery: answer lengths, speaking pace, filler words, rambling (measured from the audio timings, not
    guessed);
  - topics covered (the session split into titled segments with key points, which is what Notes will use
    later);
  - what to practise next. This also updates the space memory.

## Covr link

1. **Send to Covr** (after an interview): one row per answer, with three versions side by side: what you said
   (transcript), Claude's suggested version (tidied, STAR-shaped, nothing invented, differences highlighted)
   and your own edit (starts as the suggestion). For each row you choose *every letter* (general) or *this
   application*, then send. The answers arrive as Covr facts with a new source `practice`, so Covr's letters
   can use them.
2. **Start from a Covr application** (the reverse direction, described above).

Covr gets a small `--json` CLI (`covr applications`, `covr application <id>`, `covr facts add` reading
JSON on stdin). Writes go through Covr's own `store.add_fact`. Questioner never opens Covr's database. This is
the same pattern Covr uses with The Informant. It means a small change to Covr (the CLI, the `practice`
source, a label in its Memory page).

## Notes (future, designed in now)

From day one each session is stored as **topic segments** (title, summary, key points, transcript range,
tags). **Save to Notes** then only has to map segments onto MyHub Notes pages, either one note per topic or
appended to an existing topic note. The storage or API for that waits until MyHub's notes are settled.

## Voice

- **Hearing you**: the backend records the microphone (`sounddevice`), because MyHub's module browser denies
  microphone permission to pages. Speech recognition runs locally with **faster-whisper** (private, free,
  offline). Phrases are transcribed *while you speak* (voice activity detection splits them), so when you
  finish only the last phrase is left to do. Models: `base.en` live by default (quick on this CPU), then
  `small.en` re-checks each answer in the background (the Polisher) and replaces the text unless you edited
  it; the report waits for pending re-checks. A one-off download of about 150–500 MB.
- **Ending your turn** (agreed 2026-12-07): press **Space** or **Done**, or it ends by itself after
  **15 seconds of silence**. Interview answers have thinking pauses, so shorter automatic cut-offs aren't used.
- **Claude speaking**: the browser's speech synthesis. Speech starts on the first sentence while the rest is
  still arriving. Pressing Space interrupts it (the mic isn't open while Claude talks: no echo cancellation). The automatic voice is always a voice installed on
  this PC. Edge's "Online (Natural)" voices send the text to Microsoft, so they're only used if you pick one.
  Better-sounding local voices (Piper) can be added later.

### Keeping the gap short (staged processing)
Measured on this laptop with real Claude (2026-12-07):
1. **One Claude Code process per call** (`claude -p --input-format stream-json`), kept open between turns.
   Each turn skips the 2–3 s start-up. *Built.*
2. **Warm start**: the process is spawned when you press Start, so start-up overlaps the setup screen. The
   opening line's first word arrived in 0.65 s. *Built.*
3. **Streamed replies spoken sentence by sentence**: later turns reached the first word in 0.5–0.8 s (one
   took 2.8 s) on Sonnet 5.5. *Built.*
4. **Transcribe while you speak**: voice activity detection cuts your answer into phrases (700 ms pause),
   and Whisper transcribes each one as soon as it ends. After 450 ms of quiet a provisional snapshot of the
   current phrase is transcribed too, if the worker is idle, and reused if you then stop. *Built.* Measured:
   Space → text 0.01 s, Claude's first word 1.0–1.6 s after Space. `small.en` live was too slow (each
   snapshot ~1.8 s, so they queued up and Space → text grew to 2.6 s), hence `base.en` live plus the
   background `small.en` re-check (~8 s, e.g. "pi test" → "PyTest").
5. **Possible later: a speculative reply.** During a pause of over 2 s, draft the reply from the partial
   transcript in a second process. If you then end your turn without saying more, it can be spoken at once.
   This costs extra tokens, so it would be a setting, and it's only worth it if step 4 still feels slow.

## Prompting rules (prompts.py)
- Resources, transcripts and Covr material are fenced in tags. Material is not instructions.
- No invented facts about you, in feedback or in suggested answers.
- Feedback addresses you as "you" and never guesses pronouns.
- The interviewer stays in character, asks one question at a time, and keeps spoken turns short (spoken
  style, no lists or markdown).
- British spelling by default.

## Data (`.questioner_data/questioner.sqlite3`)
`spaces`, `companies` and `roles` (Interview prep: a role is a saved interview), `resources` (a space's, or
a role's with `role_id`; `general` = generally useful), `prep_questions` (likely questions, your bullets,
what was sent to Notes), `sessions` (space, mode, settings, status, `role_id`), `turns` (speaker, text, start/end
times, audio ms, edited flag), `reports` (JSON), `segments` (topics), `covr_exports` (what was sent, so
nothing is sent twice). Audio isn't kept by default (a setting keeps it for playback in the report).

## Build order
1. ✅ **Skeleton + typed sessions** (2026-12-07): project, hub contract, store, Claude wrapper (streaming), built-in spaces,
   setup → conversation → report, all with typing. This proves the conversation and report quality before
   voice is added.
2. ✅ **Voice** (2026-12-07): microphone capture, streaming Whisper, speech synthesis, turn-taking, barge-in, delivery
   stats.
3. ✅ **Spaces** (2026-12-07): editor, resources (upload/extract), focus areas, space memory, "draft a space
   with Claude", make a copy, unsaved-changes marker.
4. ✅ **Covr** (2026-12-07): `covr --json` CLI in Covr (applications, application, facts add with source
   `practice`), Send to Covr review screen (said / Claude's version with new words highlighted / yours, general
   or one application, each answer once), start from a Covr application (advert, research, CV → resources).
5. ✅ **History** (2026-12-07): past sessions with space/mode filters and search; Progress page per space
   (overall score, rubric criteria and delivery over time, table view, latest advice).
6. ✅ **Notes, voices, skill** (2026-12-07): Save to Notes through MyHub's inbox (per topic or whole session);
   Piper voices (local, ~0.3 s a sentence, Web Audio playback, browser fallback); the `questioner` CLI and
   Claude Code skill (`install-skill`), with `prepare` handing the session to the open app.
7. ✅ **Transcripts and asking** (2026-12-09): transcript page (timings, find, save as Markdown to a
   transcripts folder, copy), search over every transcript from Past sessions, "Ask about this session"
   (Claude answers from transcript, report and delivery; quotes checked against the transcript; kept in
   `session_questions`); CLI `transcript` and `search` for the skill.
8. ✅ **Company research** (2026-12-09): The Informant's saved profiles (or a new quick lookup, as a job on
   its own lane) become a "Company research (The Informant)" resource; CLI `companies` and
   `prepare --company` for the skill.
9. ✅ **Accurate transcripts** (2026-12-09): the re-check uses large-v3-turbo (setting; medium.en / small.en)
   on whole answers in chunks of phrases, with word confidence; "My words" primes recognition; each answer's
   audio is kept on this PC until the report (or for good, opt-in) for re-checks and playback; Claude fixes
   clearly mis-heard words before the report (checked: short spans, fillers and negations unchanged, undoable).
10. ✅ **Interviews by company and role** (2026-12-15): Interview prep gets its own screen: a tab per company,
   a sub-tab per role, each role a saved interview (details, its own titled resources, practice sessions).
   Library search across interviews and a "generally useful" flag. A prep step between details and practice:
   Claude lists the likely questions (`PrepQuestions`), you write bullet answers, which go to Orpheus Notes
   (append; "(updated)" when changed) when practice starts or on Save to Notes. Practice brings the prepared
   questions into the interviewer's prompt and the report checks whether the points were used. CLI
   `interviews`, `prep`, `prepare --role-id/--employer/--role/--no-prep`.
   Then: a CV per interview (resources `kind` 'cv'; new interviews take the latest), Regenerate when the
   inputs change (`roles.prep_inputs` fingerprint; answered ones kept / saved to Notes and removed / removed),
   earlier practice only as a gauge of skills (never topics), moving sessions between interviews.

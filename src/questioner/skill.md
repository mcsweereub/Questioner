---
name: questioner
description: Set up spoken practice sessions in the user's Questioner app (mock interviews, and practice conversations in fields like software development, design, hydroponics, marketing and business), and answer questions about how their practice is going. Use when the user asks to practise or prepare for an interview ("practise an interview for the Monzo job", "mock interview me for the Monzo role tomorrow", "set up a tough system design interview"), wants a practice conversation or quiz in one of their fields ("quiz me on hydroponics", "let me pitch my startup"), or asks about past practice ("how are my interviews going?", "what did my last mock interview say I should work on?", "am I getting better at structure?"), or wants a past transcript or asks what they said in a session ("show me the transcript of my Monzo interview", "what did I say about the habit tracker?", "did I ramble on the conflict question?").
allowed-tools: Bash({{CMD}}:*), PowerShell({{CMD}}:*)
---

# Questioner: setting up practice sessions

Questioner is the user's spoken practice app (at `{{ROOT}}`): they talk with Claude out loud in a
"call" and get a report afterwards. You can't hold the spoken call yourself. You **set the session up**
and it opens in the app, where the user presses Start. Use its CLI, shown here as `Q`:

```
Q = {{CMD}}
```

Every command prints one JSON object. If `ok` is false, `error.message` says why.

## Setting up a session

1. **Find the space**: `Q spaces`. It lists each space's key (`interview`, `development`, `design`,
   `hydroponics`, `marketing`, `business`, or the user's own), its modes, focus areas and the question
   its setup asks (`context_label`). Skip this if you already listed the spaces in this conversation.
2. **For a job interview, look for the job in Covr** (the user's cover-letter app): `Q covr-applications`.
   If the job they named is there, pass its id as `--covr-application ID`. The job advert, company research
   and CV then become the session's material, and the role becomes its context. If it isn't there, put
   the role and company in `--context`. If Covr isn't available, just use `--context`.
   **Company research from The Informant** (the user's company research app): `Q companies` lists the
   companies it has researched. If the company is there, add `--company NUMBER` (or a distinctive part of
   its name). Its profile (what they do, products, history, recent news) becomes session material, so the
   interviewer can ask about the company. A Covr application may already carry research; adding the
   Informant's is still fine. If the company isn't there, say the user can research it from the app's
   setup screen (it takes a few minutes); don't start research yourself.
3. **Pick the mode** from the space's modes. The mode keys are:
   - `interview`: Claude interviews them.
   - `quiz`: short questions.
   - `teach`: Claude explains and checks understanding.
   - `discussion`: a conversation about a topic.
   - `pitch`: they present and Claude asks questions.
   - `think_aloud`: they reason through a problem.

   Leave the mode out to use the space's default.
4. **Prepare it**:
   ```
   Q prepare --space interview --covr-application 3 --focus "Behavioural (STAR)" --difficulty tough
   Q prepare --space interview --context "Senior designer at Figma, final round"
   Q prepare --space interview --context "Junior Python developer at Monzo" --company 09446231
   Q prepare --space business --mode discussion --company greggs --context "Their growth strategy"
   Q prepare --space hydroponics --mode quiz --focus "Nutrients" --length 8
   ```
   - `--focus` can be repeated. Use the space's focus areas or a short topic of the user's own.
   - `--length` is the number of questions, or minutes for the discussion, teach and think-aloud modes.
   - `--difficulty` is `gentle`, `realistic` (the default) or `tough`.
   - Don't invent context the user didn't give. Leave out what you don't know.
5. **Open it**: the Questioner window switches to the new session by itself. If the orpheus MCP server is
   available, call `open_in_hub` with `module:questioner` to bring Orpheus to the front. Then tell the user
   in one or two sentences what's set up: space, mode, the role or focus, the material used. Tell them to
   press Start (they answer out loud, then press Space).

## Questions about their practice

- "How am I doing?" / "am I improving?": `Q progress` (add `--space interview` for one field). Use
  `points[].score`, the rubric scores per criterion, and the delivery numbers (words per answer, pace,
  filler words per 100 words, thinking time). Say what changed, with numbers, and don't over-read one
  or two sessions.
- "What should I work on?": `Q progress --space S`, then `latest.improvements` and `latest.next_steps`.
- One session in detail: `Q sessions --space S` for the ids, then `Q report ID`.
- What they actually said: `Q transcript ID` (every turn with its number, time and, for their answers, word
  count and seconds before they started). Quote their words exactly and give the turn number.
- Finding a session by what was said ("the interview where I talked about the habit tracker"):
  `Q search habit tracker` (add `--space S`). Then use `Q transcript ID`.
- Specific questions about how they did ("did I ramble on the conflict question?", "how did I answer why
  Monzo?"): read `Q transcript ID` and `Q report ID`, then answer from them. Use measured numbers for
  length, pace and pauses. If the transcript can't show it (like tone of voice), say so. The app's
  report page also has "Ask about this session".

Address the user as "you". Answer from the output only, and never invent scores or feedback.

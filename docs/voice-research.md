# Claude's voice: choosing a natural local TTS (December 2026)

Goal: replace Piper, which sounds robotic, with an open model that runs in real time on a CPU-only laptop
(the weaker one is an i5-1335U with 16 GB of RAM and no GPU), is licensed for personal use, and has
British English voices. Quality had to be judged by independent blind listening, not by vendor claims.

Source grades (research standard): **A** = primary, independent or reproducible; **B** = the authors writing
about their own work; **C** = reputable press; **D** = blogs and listicles (used as leads only).

## Shortlist

| Model | Blind-vote Elo (AA Speech Arena) | Runs in real time on CPU? | Licence | British voices |
|---|---|---|---|---|
| **Phonon 31M (Gradium, Oct 2026)** | **1105** (2,372 samples) | Yes: measured 0.05 RTF here (4 threads) | Apache 2.0 (code MIT/Apache) | 15 (en-gb) |
| Kokoro 82M v1.0 | 1060 (5,799 samples) | Barely: 0.64 RTF on a 4-core Xeon (independent) | Apache 2.0 | Yes (bf_/bm_) |
| Pocket TTS (Kyutai) | not ranked | Barely: 0.71 RTF on the same Xeon | MIT code, CC-BY weights | Not stated |
| Fish Audio Drama 3, Breeze TTS 2, Voxtral, Ming | 1096-1280 | No: billions of parameters (Drama 3 is 35B and needs a 48 GB GPU) | Mixed | — |
| Piper (the old voice) | not ranked | Yes: 0.016 RTF here | MIT / per-voice | Yes |

RTF (real-time factor) is time to make the audio divided by its length: below 1 is faster than it is spoken.

### Evidence and confidence

- **Phonon ranks above Kokoro in blind votes.** Artificial Analysis Speech Arena, a public blind pairwise
  vote, read December 2026: Phonon 31M (English) at 1105, Kokoro 82M at 1060, Chatterbox at 1021, Zonos at
  1000, XTTS v2 at 914 [A]. Gradium's own blind test (1,189 raters, 17,270 votes) puts Phonon 31m above
  Kokoro too [B]. An independent-style vendor eval finds them "essentially tied" on UTMOS (4.48 vs 4.41),
  with Kokoro slightly more intelligible (WER 1.63% vs 2.23%) [D, codesota]. **Confidence: medium-high**
  that Phonon is at least as good as Kokoro and clearly better than Piper-class models. Your own ears (the
  blind comparison in Settings) are the final test.
- **Speed.** Gradium claims 7 ms to first audio on a laptop CPU [B]. Measured here (below): 19-25 ms
  [A, reproducible with scripts/voice_bench.py]. An independent CPU benchmark (HeyNEO, 4-core Xeon 8272CL,
  public repo gauravvij/kokoro-tts-vs-supertonic-3-tts) found Kokoro at 0.64 RTF and Pocket TTS at 0.71 RTF,
  with UTMOS 4.44 and 4.10 [A/D: vendor blog, but reproducible]. **Confidence: high.**
- **Licence.** The phonon-31m-en model card says Apache 2.0 for the weights, tokenizer and voices. The code is
  MIT or Apache 2.0 [A]. Gradium's other Phonon sizes (4.5M-13M, 40M) are CC BY-NC, so don't switch to them
  without checking. **Confidence: high.**
- **British voices.** The phonon-voices catalogue lists 15 voices with locale en-gb (8 female, 7 male)
  [A, read from voices.jsonl]. Whisper transcribed Maeve's and Edwin's speech word for word.
- Leads only: ocdevel, micdrop, pinggy, localaimaster, vdf.ai and similar "best TTS 2026" posts [D].

## Measured on this laptop

The machine was an i7-12800H (6 performance and 8 efficiency cores, 20 threads), 16 GB, on mains power.
Each row is `scripts/voice_bench.py` with four interview sentences (1-9 s of speech), 3 timed runs after a
warm-up.

| Engine, threads | First audio (median) | Whole sentence (median / max) | RTF | Memory: model + speaking |
|---|---|---|---|---|
| Phonon, 4 (the setting used) | 19-25 ms | 0.44-0.52 s / 0.73 s | 0.047-0.055 | ~250 MB |
| Phonon, 2 | 28 ms | 0.59 s / 0.97 s | 0.064 | ~250 MB |
| Phonon, 1 | 40 ms | 0.76 s / 1.07 s | 0.082 | ~220 MB |
| Phonon, 4, Whisper busy | 42 ms | 0.79 s / 1.03 s | 0.082 | ~215 MB |
| Piper, 4 | 136 ms (no streaming: whole sentence) | 0.14 s / 0.18 s | 0.016 | ~210 MB |
| Piper, 4, Whisper busy | 265 ms | 0.27 s / 0.33 s | 0.029 | ~225 MB |

- Through the app's HTTP endpoint (in-process), the first bytes of audio arrived 22-23 ms after the request
  once warm, and 73 ms on the first request. A whole 4 s sentence finished in 0.42-0.48 s.
- Loading Phonon takes 0.07-0.13 s. The first download is about 65 MB for the model plus 0.25 MB per voice.
- Process peak: about 290 MB with Phonon alone. Whisper base.en adds about 470 MB, which it uses anyway.
- Phonon is slower per sentence than Piper but streams. Speech starts after the first 80 ms frame, so it
  begins sooner than Piper's (which has to finish the whole sentence first).

## What to expect on the weaker laptop (i5-1335U, 15 W, 2 performance + 8 efficiency cores)

This is an estimate, not a measurement. Single-core burst speed is close to the i7-12800H (4.6 vs 4.8 GHz),
but its 15 W power limit and having only two performance cores make sustained work roughly 1.5-2.5 times
slower, and slower still on battery. Expect Phonon to reach first audio in about 40-100 ms, at RTF about
0.1-0.2 (0.2-0.3 while Whisper re-checks). That is still 3-10 times faster than speech, so playback won't
stutter. Memory doesn't depend on the CPU: about 250 MB. Check it there with
`uv run python scripts/voice_bench.py phonon --whisper-busy`. If the RTF is ever above about 0.5, lower
`tts.THREADS`, or the Whisper re-check model.

## Known limits

- Phonon's text normaliser is American in places: "£5.50" became "5 pounds and 50 cents". `tts.phonon_text`
  fixes pounds-and-pence and "50p". Other British forms may still come out American.
- The speech rate maps to Phonon's `duration_delta`. Measured on one sentence: -0.5 made it 0.74 times as
  long, +0.5 made it 1.18 times. Slowing down has less effect than speeding up.
- Gradium is a young company and Phonon came out in October 2026. The model and voices are pinned to a
  revision, so an upstream change can't alter the voice without a code change.

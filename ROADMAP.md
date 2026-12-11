# Minutes — Roadmap & Agent Context

> **Purpose of this file:** give any AI coding agent (or future me) enough context to pick up work on Minutes and continue it.
> Work phase by phase. Do not start a phase before the previous phase's "Done when" items pass.
> Progress lives in GitHub Issues (see Phases). Keep this file for the vision, the current state and the **Decision Log**.

---

## 1. What Minutes is

Minutes is a local-first meeting assistant (inspired by Granola). It records meetings, transcribes them locally without heavy CPU/RAM usage, and generates summaries. Today, summaries run through the user's local Claude subscription.

**This is a learning and portfolio project, not a commercial product.** The goal is to build production-grade AI engineering skills and show them clearly. Specifically:
- Python backend (FastAPI)
- Multi-step / multi-agent LLM orchestration (Claude Agent SDK or similar)
- Evals (datasets, LLM-as-judge, regression gates in CI)
- RAG in production (semantic search over meetings)
- AWS deployment (Lambda/ECS, S3, RDS, IAM)
- Own MCP server (local + remote with OAuth)

**Guiding principle:** depth over breadth. Each feature must be measurable (evals, metrics) and documented with its trade-offs. A strong README with architecture, eval numbers, and trade-offs is worth more than 10 extra features.

## 2. Current state (as of 2026-11-19)

The architecture doc is the "How it works" and "Project layout" sections of [README.md](README.md). Agent rules start at [CLAUDE.md](CLAUDE.md), an index of the docs to read per task. Earlier product ideas, some of them already built, are in [docs/ideas.md](docs/ideas.md).

- **Stack:** a native macOS app in Swift/SwiftUI, built with `swiftc` and the Command Line Tools (no Xcode, no SwiftPM). The pipeline is shell scripts plus Python scripts that run on the macOS system Python 3.9, with the standard library only.
- **Audio capture:** two separate channels. The microphone (`MicRecorder`, `AVAudioEngine`) is "You". The system audio (`SystemAudioRecorder`, a Core Audio process tap) is "Them". Both are written as 16 kHz mono WAV in files of about 5 minutes. Recording only writes audio; nothing is processed until the user clicks Transcribe.
- **Transcription:** `scripts/transcribe.sh`, local, one meeting at a time. It has four stages:
  1. Prepare the audio: `repair_wav.py` recovers files after a crash, and `aec.py` removes speaker echo from the mic channel.
  2. Transcribe: Silero VAD finds speech, which is cut into clips of up to 28 s and sent to `whisper-cli` (large-v3-turbo, Metal).
  3. Separate voices: `diarize.py` runs `speech` (pyannote Community-1 on Core ML) on the "Them" channel.
  4. Merge: `merge.py` builds `transcript.md` on one timeline.
- **Summary:** `scripts/summarize.sh` pipes `notes.md` + `transcript.md` into one `claude -p` call. The whole system prompt is `scripts/summary-prompt.md`. The call uses the user's logged-in Claude Code account and returns free-form Markdown, not structured data.
- **Storage:** one folder per meeting in `recordings/<date> <title>/`, holding `meta.json`, `notes.md`, `transcript.md`, `summary.md`, `process.log` and `audio/`. The audio is deleted after transcription unless "Keep audio" is on. There is no database.
- **Known pain points:**
  - There are no tests for `scripts/` yet (`backend/` has `pytest` wired into `./check.sh`, but the pipeline is not ported yet).
  - Quality can only be judged by replaying a real meeting with the `debug-meeting` skill.
  - The summary is a single prompt with no measurement of its quality.
  - `speech` needs the network at start-up. Offline, it gives up and the transcript keeps a single "Them".
  - Voice separation can split one person in two or merge two voices: 9–16% DER on synthetic meetings.
  - The transcription stages are glued together by bash and file-name conventions, not typed interfaces. This makes the pipeline hard to follow, and nothing shows whether each stage earns its cost.

**Agent instruction:** before changing anything, check this section against the code and update it. Don't rewrite working behavior; reorganize it.

---

## Phases

Progress is tracked in GitHub Issues: one PRD issue per phase (label `prd`), with one sub-issue per reviewable PR (label `phase:N`). The PRD holds the scope, decisions, "Done when" and open questions. Only the current phase is broken into sub-issues; later PRDs are outlines, detailed when the phase starts.

### Phase 1 — Restructure & make it testable without real meetings

Same behavior as today, organized as a Swift frontend and one Python backend package, with synthetic fixture meetings that run end to end with one command, and baseline numbers that Phase 2 has to beat.

PRD: [#8](https://github.com/SouzaGabriel26/minutes/issues/8)

### Phase 2 — Better transcription and extraction pipeline

Better output quality, reached by adding steps one at a time and keeping only what the evals show is better.

PRD: [#23](https://github.com/SouzaGabriel26/minutes/issues/23)

### Phase 3 — Speaker identification (diarization)

Know who said what. Mostly built (`diarize.py`, `merge.py`); names and measurement are left.

PRD: [#24](https://github.com/SouzaGabriel26/minutes/issues/24)

### Phase 4 — Evals (core portfolio piece)

Measure quality and block regressions.

PRD: [#25](https://github.com/SouzaGabriel26/minutes/issues/25)

### Phase 5 — RAG: ask your meetings

Semantic search and Q&A over all meetings, starting with the simplest retrieval that works.

PRD: [#26](https://github.com/SouzaGabriel26/minutes/issues/26)

### Phase 6 — Cloud mode (optional per user)

The user chooses local or Minutes cloud processing and storage.

PRD: [#27](https://github.com/SouzaGabriel26/minutes/issues/27)

### Phase 7 — MCP server

Let Claude and Cursor query meetings through real tools, not raw file reads.

PRD: [#28](https://github.com/SouzaGabriel26/minutes/issues/28)

## Backlog / ideas

- Real-time notes during the meeting.
- Calendar integration (auto-name meetings, attendees as speaker names).
- Export to Notion/Linear (action items become issues).
- Weekly digest across meetings.

---

## Conventions for agents

Backend rules are in [backend/CLAUDE.md](backend/CLAUDE.md), and the legacy `scripts/` rules (system Python 3.9, stdlib only) in [scripts/CLAUDE.md](scripts/CLAUDE.md), until the pipeline moves. Keep PRs small, one checklist item (or a few) at a time, and update this file when finishing items.

## Decision log

| Date | Decision | Why | Alternatives considered |
| --- | --- | --- | --- |
| 2026-12-11 | **Decided (#17):** speech to text lives in `backend/src/minutes/transcription/` (`clips.py` for the pure calculations, `stage.py` for the stage) behind a `ChunkTranscriber` port (`ports/chunk_transcriber.py`: chunks in, `ChunkTranscript`s on the meeting timeline out), whose adapter `adapters/whisper_cpp.py` runs whisper.cpp's tools exactly as `transcribe.py` does: Silero VAD, clips joined across pauses under 6 s up to 28 s and padded by 200 ms, language detected once per channel on ~30 s of its longest clips, one `whisper-cli` run per language per 400 clips. The stage saves `audio/<stem>.json` through `MeetingRepository` only after every chunk is transcribed, with the same `STATUS` and log lines. A unit test runs `transcribe.py` and the port on the same fake whisper.cpp and requires identical files, lines and tool calls; `minutes eval transcription --transcriber backend` runs the ported stages (#16, #17), then `diarize.py` and `merge.py`, against the same baseline. | Same tools, flags and clips as the script, so Whisper sees the same input and the baseline holds; the parity test proves it on Linux CI without Whisper. A new port name, because `Transcriber` is already the folder-level door the evals use (and #18's `minutes transcribe` will implement it). | Renaming the eval's `Transcriber` (churn in finished code); whisper.cpp Python bindings such as pywhispercpp (another build of whisper.cpp to install, and not what the baseline measured); whisper.cpp's own `--vad` (glues speech across long silences with wrong timestamps, the reason the script cuts clips). |
| 2026-12-11 | **Decided (#16):** audio preparation lives in `backend/src/minutes/audio_prep/` (`repair.py`, `echo.py`, `stage.py`), with the same order, log lines, `STATUS` line and cancel safety as `repair_wav.py` and `aec.py`. `audioop.rms` becomes `levels.rms`, pure Python on `math.sumprod`, which reproduces audioop exactly (exact integer sum of squares, truncated square root), and the delay correlation keeps the script's arithmetic order, so decisions cannot drift on rounding. speexdsp stays behind ctypes, as an `EchoCanceller` port (`ports/echo_canceller.py`, adapter `adapters/speexdsp.py`, which also falls back to the system library search). The stage reads chunks through `MeetingRepository`, which gains the audio writes it needs (set a chunk aside as `*.wav.broken`, keep it in `audio/original/`, restore it, replace it atomically, discard stale temps). `minutes eval audio-prep` runs the scripts and the port on two copies of every rendered fixture and requires the same keep/remove decision per mic file and the same audio within one 16-bit step. | Decisions and audio stay identical to the scripts, so the transcription baseline still holds after the switch in #18, and the check is exact instead of a WER tolerance. A port for the canceller lets the stage's decisions and cancel safety be tested on Linux CI with fakes. | numpy for RMS and correlation (a large dependency, and its float sums round differently, which can flip a borderline decision); a generator sum of squares for RMS (same result, about 1.5× slower); comparing through `minutes eval transcription` only (WER would hide small audio differences). |
| 2026-12-11 | **Decided (#19):** `minutes summarize <folder>` ports `summarize.sh`: it loads the meeting through `MeetingRepository`, re-encodes notes and transcript with the `formats/` codecs, and calls `LLMProvider` (`claude -p` with no tools, outside the meeting folder) with `scripts/summary-prompt.md` as the system prompt and the meeting as the message. `STATUS` lines, error text and the atomic write follow the job contract. `LLMRequest` gains a `purpose`, and `ClaudeCLI` logs every call, failed ones too, with purpose, model, tokens, cost and latency; it also finds `claude` in the Homebrew and `~/.local/bin` folders the app's PATH lacks. `minutes eval summary --summarizer backend` scores it against the same baseline. | One prompt file for both until the app switches, so the eval compares like with like. A system prompt in place of Claude Code's agent prompt and no tools make the call a plain completion that cannot read or write files. Re-encoding keeps the core on domain types; the only difference from the raw files is the legacy `Me` label, written back as `You`, which the prompt already explains. | Reading the raw files (bypasses the repository and its validation); keeping the prompt as the positional `-p` argument with Claude Code's default system prompt (an agent prompt for a completion); moving the prompt into the package now (two copies while `summarize.sh` lives). |
| 2026-12-11 | **Decided:** the summary drops its Decisions and Open questions sections; what was decided or left open is written into the highlight or topic it belongs to, and the summary ends with the action items. `minutes eval summary` scores action items only (precision and recall); the fixture scripts keep their ground-truth decisions, unscored, for a later eval of questions over a meeting (Phase 5). The baseline file moves to schema 2. | In the first baseline, decisions had 0.62 precision with 1.00 recall: of the 8 extra bullets, 3 were summary errors (an action restated as a decision, a rejected option, a proposal not yet decided), 2 were one decision split over several bullets, 2 were decisions the ground truth leaves out and 1 was ambiguous. "Decision" is fuzzy even for the ground truth, so the number measured that ambiguity more than the summary. Action items are crisp (owner, task, quote) and are what exports and the MCP `get_action_items` use. "What was decided?" is better answered by a chat over the transcript and summary. | Keeping the sections and fixing the ground truth and the prompt's definition of a decision; dropping the section but scoring decision recall anywhere in the summary (still depends on the fuzzy definition, for little use today). |
| 2026-12-10 | **Decided (#14):** `minutes eval summary` runs today's `scripts/summarize.sh`, unchanged, on an ideal transcript built from each fixture script (`--transcripts` reads real ones), behind a `Summarizer` port (`ports/summarizer.py`) that the Phase 2 summary will also implement. A `Judge` interface (`evals/judge.py`) compares the summary with the ground truth; its one implementation is an LLM through `LLMProvider` (`claude -p`): it lists the bullets of the summary's Decisions and Action items sections and the ground-truth ids each states. Code computes precision (bullets that match / bullets) and recall (items found / items) per fixture and micro-averaged, writes `evals/baselines/summary.json` after a complete run, and prints the change since the previous file. Owners must match; due dates are ignored. | The simplest setup that is still organized: no API key, no eval platform, and the judge only classifies, so the counting is plain tested code. Ideal transcripts isolate summary quality from transcription errors (#13 measures those). One bullet list gives both metrics from the same answer, so they cannot contradict each other. | Langfuse or LangSmith (accounts and hosting for six fixtures); embedding or string similarity (misses paraphrases across PT and EN); a found/not-found verdict per gold item plus a separate extras list (two answers that can disagree); parsing the Markdown sections in code (headings are translated with the meeting's language). |
| 2026-12-10 | **Decided (#13):** `minutes eval transcription` measures today's `scripts/transcribe.sh` through a `Transcriber` port (`ports/transcriber.py`, adapter `adapters/transcribe_script.py`), so the Phase 1 port plugs into the same eval. Each rendered fixture (both variants) is copied to the gitignored `fixtures/rendered/eval/` and transcribed with `MINUTES_KEEP_AUDIO=1` and meta.json's language, as the app would. Scores: WER per channel (You = mic, Them = system audio) and combined, after the same normalization as the quote check (case, accents, punctuation; numbers are not spelled out); speaker attribution, where each script turn takes the label of the transcript line sharing most of its words around its start, and remote participants are mapped one-to-one to `Them (Speaker N)` labels by the mapping that agrees with the most words; wall time and real-time factor. Aggregates add counts across fixtures (`all`, `headset`, `speakers`). Each fixture runs 3 times; the max-min spread per metric is the run-to-run variance and becomes the tolerance (with floors of 0.5 pp WER, 2 pp accuracy, and for time 25% of the reference but at least 2 s or 0.02 real-time factor). A turn no transcript line shares a word with counts as misattributed. Aggregates are only compared when both runs add up the same fixtures, and `--save` refuses a subset of cases or variants. The committed baseline is `evals/baselines/transcription.json` (`--save`); every run writes `transcription-last.json` next to its work copies under `--rendered`, compares with `--against` (baseline by default) and exits 1 when a metric is worse beyond tolerance. | Measuring before the port makes the baseline both Phase 2's target and the port's regression check. Scoring per channel separates Whisper errors from echo leaking onto the mic; mapping labels by content rather than by order makes the score independent of how voice separation numbers voices. Measuring the spread instead of guessing a threshold keeps the gate honest on a nearly deterministic pipeline. | A WER library such as `jiwer` (one dependency for a 20-line alignment); scoring the merged transcript as one stream (crosstalk order is ambiguous); a diarization error rate on time (transcript.md has no end times); a single run (no variance, so no tolerance). |
| 2026-12-10 | **Decided (#12):** fixture audio is rendered with macOS `say` through a `SpeechSynthesizer` port (`ports/speech.py`, adapter `adapters/macos_say.py`), one distinct installed voice per participant in the script's language, and regenerated on demand (`minutes fixtures render`) into the gitignored `fixtures/rendered/`. Each case renders in two variants, `headset` and `speakers` (system audio leaking into the mic, 80 ms late at 0.3 gain), and `overlaps_previous` turns start up to 1.5 s before the previous turn ends. The true turn times go into the rendered folder's own `script.json`, not back into the committed scripts. | `say` ships with every Mac, needs no model download or account, and runs faster than real time, so a fixture costs nothing to rebuild. The audio is about 75 MB per variant and depends on the installed voices, so committing it (or Git LFS) would bloat the public repo for files any Mac can regenerate; keeping the times next to the audio they describe means a different voice set can never leave stale times in the golden dataset. | Neural TTS such as Piper or an OpenAI or ElevenLabs voice (more natural, but a model download or a paid API key); committing the WAVs or keeping them in Git LFS; writing the turn times back into `fixtures/meetings/`. |
| 2026-12-10 | **Decided (#11):** fixture scripts are the golden dataset. One `script.json` per case in `fixtures/meetings/<id>/`, committed and reviewed like code; `minutes fixtures generate` asks `claude -p` for a draft through a minimal `LLMProvider` port (`ports/llm.py`, adapter `adapters/claude_cli.py`, reused by #19), with the draft JSON Schema passed as `--json-schema`. Each decision and action item names the turn that states it and a verbatim quote; `fixtures/ground_truth.py` rejects a script whose quotes are not in their turns, and the generator sends the problems back to the LLM (up to 3 attempts). `Decision` and `ActionItem` are domain types in `domain/script.py`; due dates are absolute (`YYYY-MM-DD`) so they compare exactly. Turn times are `null` until #12 renders the audio. For #14, the summary is matched against these items by an LLM judge through the same `claude` CLI, local only (no Langfuse or LangSmith, no API key). | The scripts are what every later eval scores against, so the ground truth must be checkable in code, not trusted: a quote check catches items the speakers never say. Committing the scripts keeps the dataset fixed across runs; regenerating is an explicit `--force`. | Regenerating scripts on every run (the ground truth would drift between runs); free-text ground truth without turn links (no way to verify it); an eval platform such as Langfuse or LangSmith (hosting and accounts for six fixtures). |
| 2026-12-10 | **Decided:** `backend/src/minutes/` is split into `domain/` (pure frozen dataclasses: `Meeting`, `AudioChunk`, `Speaker`, `Segment`, `Turn`, `VoiceTurn`, `Note`, `Summary`), `formats/` (pure `str` <-> domain codecs for `meta.json`, audio file names, Whisper JSON, `turns.json`, `transcript.md`, `notes.md`; no file IO), and `ports/` + `adapters/` (empty until #15); `cli.py` stays an entrypoint. Domain types are `@dataclass(frozen=True, slots=True)`; Pydantic is used only for the JSON file schemas inside `formats/` (strict mode, no silent coercion) and mapped to dataclasses. Time is `int` milliseconds (`*_ms`) and datetimes are timezone-aware. `Speaker` is structured (You, or Them with an optional number); the legacy label `Me` reads as You and is written back as `You` (accepted loss); label rendering and parsing live in `formats/transcript_md.py`, not in the domain. `Segment` (Whisper segment with start and end) and `Turn` (merged transcript line, start only) are separate types because transcript.md has no end time. `Summary` is just Markdown; `ActionItem` and `Decision` wait for #14. All codecs raise `ValueError` (Pydantic's `ValidationError` is a subclass). | The port must read and write today's files compatibly (the Swift app writes `meta.json` with `JSONSerialization`, so that file is JSON-compatible, not byte-compatible), so each format gets one tested codec. Keeping the domain free of disk and JSON lets the pipeline and evals run without IO, and trusted internal data needs no runtime validation while files do. Integer ms avoids float drift between Whisper, diarization and transcript timestamps. | Pydantic for every type (validation cost and noise on trusted data); one flat module; `Speaker` as a plain string (parsing labels everywhere, the `Theme.speakerNumber` regex duplicated); defining `ActionItem` and `Decision` now (no data in today's files to ground them). |
| 2026-11-20 | **Decided: Typer** for the `backend/` CLI (`minutes` entrypoint). | Type-annotated CLI built on Click; aligns naturally with Pydantic and later FastAPI, gives clean `--help` and `CliRunner` testing, and offers a stronger learning surface than `argparse`. | `argparse` (stdlib, zero deps, more boilerplate as subcommands grow). |
| 2026-11-19 | Cursor model defaults live in [`.cursor/rules/model-selection.mdc`](.cursor/rules/model-selection.mdc) (always applied); [CLAUDE.md](CLAUDE.md) only points there. | [CursorBench 4.1](https://cursor.com/cursorbench) as of 2026-11-19: Neon Medium ~57.7% at ~$3/task vs Fable Max ~61.3% at ~$48/task. Cost matters more than the last few points of quality; avoid Extra High / Max by default. | One frontier model at Max for everything; Fable as daily driver. |
| 2026-11-19 | Fixtures and the baseline eval come before the pipeline port in Phase 1. | The baseline measured on today's scripts doubles as the regression check for the ported pipeline. | Port first, then measure (no way to tell whether the port changed quality). |
| 2026-11-19 | **Decided: (a)** The Swift app runs the Python backend as a CLI, one process per job (`minutes transcribe <folder>`, `minutes summarize <folder>`), keeping today's contract: `STATUS` lines on stdout, exit code, SIGTERM to the process group. The core is separate from its entrypoints (ports and adapters): `cli.py` now, `api.py` (FastAPI) in Phase 5 for RAG search, started on demand with idle shutdown, `mcp.py` in Phase 7. Recording stays pure Swift and never starts the backend. | The contract already works and the job queue stays in Swift. A server now would add a lifecycle to manage (orphan process, port, auth token, long jobs) before anything needs it. Separating the core keeps FastAPI a thin adapter later. | (b) FastAPI from Phase 1, started on demand, with jobs and SSE progress. |
| 2026-11-19 | **Decided: (b)** One uv-managed Python for the whole pipeline, packaged as one Python package; `audioop` is replaced. Update CLAUDE.md when the code moves. The code is object-oriented in the Python way: typed domain objects, `Protocol` interfaces, composition and dependency injection, plain functions for pure calculations. | The Phase 1 `Transcriber` interface and the evals have to run the pipeline itself, so the pipeline must live in the new package. Two runtimes would duplicate code. The system Python allows no dependencies (no Pydantic, pytest, numpy). | (a) Keep the system 3.9 for the recording pipeline and a managed Python only for the new backend. (c) Keep 3.9 everywhere and drop FastAPI and Pydantic. |
| 2026-11-18 | Phase 2 starts with a single structured call (each item carries a transcript quote), not with parallel agents. | One read of the transcript, items stay linked to each other, and the quote check catches invented items in code at no extra cost. | Parallel specialised agents from the start (about 4× the reads, loses links between items). Kept as step C if the evals call for it. |
| 2026-11-18 | Phase 5 indexes both transcript and summary, each as soon as it's written, and starts with plain vector top-k. | Summaries are manual, so indexing only after Summarize would hide meetings; the transcript keeps details the summary drops. Reranking and hybrid search are added only if recall@k shows a gap. | Index only after Summarize; index only the summary; hybrid search + reranking from the start. |
| 2026-11-17 | Phase 3 (diarization) was built before this roadmap existed, and Phase 4's baseline is pulled forward into Phase 1. | Without a baseline of today's single-prompt summary, Phase 2 cannot show that a multi-agent pipeline is better. | Following the phases strictly in order. |

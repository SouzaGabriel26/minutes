# Contracts between the app and the backend

Read this before changing how the Swift app (`frontend/`) or the backend (`backend/`) read or write a meeting's files, or how a job reports progress. These contracts cross language boundaries, and no compiler checks them. Change both sides together.

The typed versions of these formats live in `backend/src/minutes/formats/`, with tests that pin them. Keep them in step with this page.

## Build and bundle

- **`frontend/build.sh` belongs to the main checkout.** It writes the checkout's `recordings/` (at the repo root) into the bundle's `Info.plist` as `MinutesRecordingsFolder` and replaces `~/Applications/Minutes.app`. Built from a worktree or another clone, the user's app would lose sight of their meetings and would record into a folder that disappears with the worktree. Without the key, the app falls back to `~/Documents/Minutes`.
- **The app runs a pinned copy of the backend.** `frontend/build.sh` exports `backend/` and `scripts/summary-prompt.md` from the committed `HEAD` (`git archive`) into `~/Library/Application Support/Minutes/pipeline/<commit>/`, keeping the repo layout, runs `uv sync --locked --no-dev --managed-python` in its `backend/` (the venv records absolute paths, so it is made at its final path and never moved), and writes that folder into `Info.plist` as `MinutesPipelineFolder`. Jobs run `<pipeline>/backend/.venv/bin/minutes`, so a change to `backend/` or the prompt reaches the app only after it is committed and `./frontend/build.sh` runs again.
  - The build refuses uncommitted changes under `backend/` or to `scripts/summary-prompt.md`, and a checkout that is not on `main` unless `MINUTES_ALLOW_BRANCH=1` is set.
  - The install is editable: `minutes summarize` finds `scripts/summary-prompt.md` by walking up from its own source file, so the copy keeps `backend/src/` and `scripts/` side by side. The build checks that before it writes the `.minutes-ready` marker; a folder without the marker is rebuilt from empty.
  - The Python minor version is `backend/.python-version`, the same one `check.sh` and CI test (`UV_PYTHON` is ignored for the copy).
  - The build checks a ready copy again before reusing it (removing uv's managed Python breaks the venv) and rebuilds it if it no longer runs.
  - The build removes older `pipeline/` folders, except the one the installed app pointed to (a running app keeps the path it read at launch until it is relaunched) and any a running job's command line names. While Minutes is running it removes none.
  - Only the build needs `uv` and the package downloads. Jobs still use the network: `speech` at start-up and `claude -p`.

## Jobs

- **Progress protocol:** each stdout line `STATUS <text>` becomes the job's progress label in the UI. A non-zero exit marks the job failed, and the last output line becomes the error message, unless the user cancelled it. The app buffers the output and appends it to `<meeting>/process.log` when the job exits, so a running job has no entry there yet.
- **Command line:** the app starts `minutes transcribe <folder> <language>` and `minutes summarize <folder>` from the pinned copy, through `/usr/bin/python3`, which puts the job in its own process group and `exec`s the venv's entrypoint. Because the venv's path holds a space, that entrypoint is a `/bin/sh` trampoline that `exec`s the venv's Python, so a job shows up as `…/pipeline/<commit>/backend/.venv/bin/minutes transcribe|summarize …`. The app sets `PYTHONUNBUFFERED=1` so `STATUS` lines arrive as they are printed.
- **Cancel:** the app starts each job in its own process group and cancels it with SIGTERM to the whole group, then logs `== cancelled` instead of a failure. Every job must leave the meeting consistent when killed at any line:
  - write each output to a temp name the globs skip, then rename it into place (`LocalFolderRepository`, which every stage of `minutes transcribe` and `minutes summarize` writes through);
  - delete audio only as the last step.

  Crash recovery renames a file it can't read to `*.wav.broken`, which the `*.wav` globs skip. `minutes transcribe` turns SIGTERM into `SystemExit`, so temp folders and half-done writes unwind.
- **`MINUTES_KEEP_AUDIO`:** the app sets it from Settings. `minutes transcribe` deletes the WAVs once a transcript exists unless it is `1`. Whenever you run it by hand, set `MINUTES_KEEP_AUDIO=1`.

## Meeting files

- **Audio file names** are `audio/<me|them>.<offset-ms>.wav`, where the offset is milliseconds from the meeting start. A new segment starts on every device or sample-rate change, and every ~5 minutes (`CompactAudioWriter.chunkSeconds`), so a meeting has many files per speaker. Sort them by the numeric offset, not by name. Speech to text writes a `.json` with the same stem (Whisper's JSON), and the merge parses the stem for speaker and offset.
- **Transcript lines** look like `**[HH:MM:SS] You:** text`. `minutes transcribe` deletes audio only when the merge wrote at least one such line.
  - Remote voices are labelled `Them (Speaker N)` when more than one was found, or plain `Them`. `Theme.speakerNumber` parses `\(Speaker (\d+)\)$` for the color and avatar, so the label format and that regex change together.
  - Transcripts made before voice separation say `Me`, and the app still reads them.
- **Voice separation:** `backend/src/minutes/voices/` writes `audio/speakers/turns.json` (`[{"start": ms, "end": ms, "speaker": n | null}]`, meeting timeline) and the merge reads it. Its per-file cache, `audio/speakers/them.<offset-ms>.json` (`{"turns": [{"start": s, "end": s, "speaker": n}], "embeddings": {"n": [...]}, "seconds": {"n": s}}`, seconds from the file's start), holds voice embeddings, so `minutes transcribe` and `MeetingStore.deleteAudio` delete `audio/speakers/them.*` along with the audio and keep `turns.json`. Caches written by the old `diarize.py` script read the same.
- **`meta.json`** has the keys `title`, `startedAt` (ISO 8601) and `language` (`auto|pt|en`), plus `endedAt` (ISO 8601), written on Stop. Meetings recorded before it existed, or cut short by a crash, have no `endedAt`. The sidebar lists only folders that contain the file, and the app rewrites it atomically on Stop.
- `scripts/summary-prompt.md` holds the summary instructions: `minutes summarize` sends it as the whole system prompt of `claude -p`, with notes.md, a newline, then transcript.md as the message, and the JSON Schema of `backend/src/minutes/formats/summary_json.py` as `--json-schema`. Summary content and tone change there; the Markdown layout is `backend/src/minutes/summary/render.py`. The app's backend copy holds the committed version (see "Build and bundle").
- **`summary.json`** (Phase 2) is what `summary.md` is rendered from: `schema_version` (`1`), `title`, `language` (ISO 639-1), `tldr`, `highlights` (`{"note", "heading", "text", "evidence"}`), `other_topics` (`{"text", "evidence"}`) and `action_items` (`{"owner", "task", "due", "evidence"}`, `due` as said or null). `evidence` is `{"at": "HH:MM:SS", "quote"}`: a transcript line's time and words copied from it; it is `null` only on a highlight, when the transcript does not cover its note or its quote failed the check (the highlight's text is kept). Every quote in the file was found, as whole words in a row, in a transcript line starting within 60 s of `at` (`summary/evidence.py`); items that failed were dropped. `minutes summarize` writes `summary.json` then `summary.md`, each through a temp file, so a cancel between them leaves the new JSON beside the old Markdown. The app reads only `summary.md`; a free-form summary written later removes `summary.json`.

## Fixture scripts

- **`fixtures/meetings/<id>/script.json`** is a synthetic meeting's script and its ground truth (the golden dataset). `minutes fixtures generate` writes it, `minutes fixtures render` reads it, and the evals (#13, #14) score against it. The codec is `backend/src/minutes/formats/script_json.py`; `minutes fixtures check` validates every committed script.
  - Top level: `schema_version` (`1`), `id` (the folder name), `kind` (`one_on_one|daily|interview|group|crosstalk`), `language` (`pt|en`), `title`, `date` (`YYYY-MM-DD`), `topic`, `you` (the participant on the microphone channel), `participants`, `turns`, `notes`, `decisions`, `action_items`. Unknown keys are errors.
  - `participants`: `{"id", "name", "role"}`; ids are lowercase slugs.
  - `turns`: `{"id": "t1", "speaker", "text", "overlaps_previous"?, "start_ms"?, "end_ms"?}` in speaking order. `overlaps_previous` is written only when true. `start_ms` and `end_ms` are written together, and only in a rendered copy (below); committed scripts have none.
  - `notes`: `{"after_turn", "text"}`, what "You" types; rendered into `notes.md` at that turn's time.
  - `decisions`: `{"text", "turn", "quote"}`. `action_items`: `{"owner", "task", "due", "turn", "quote"}`, `due` is `YYYY-MM-DD` or `null`.
  - Every decision and action item points at the turn that states it, and its `quote` must appear in that turn's text (ignoring case, accents and punctuation). The list is exhaustive: anything said in the turns that is not listed is not a decision or action item.
- **`fixtures/rendered/<headset|speakers>/<id>/`** (gitignored) is a script rendered by `minutes fixtures render` with macOS `say`, laid out like a recorded meeting so the pipeline runs on it unchanged: `meta.json`, `notes.md`, `audio/<me|them>.<offset-ms>.wav` (16 kHz mono 16-bit, cut about every 5 minutes, never inside a turn) and `script.json`, the script with each turn's `start_ms` and `end_ms` on the meeting timeline. That copy is the ground truth for that rendering: the times depend on the voices installed, so they are never written back to `fixtures/meetings/`.
  - "You" (`you`) is the mic channel, every other participant the system channel. In `speakers` the mic also gets the system audio 80 ms late at 0.3 gain, for echo removal to remove. Both mic variants carry a low noise floor, like a real mic.
  - Run the pipeline on a copy of the folder, never on the rendering itself: `minutes transcribe` writes into the folder and, without `MINUTES_KEEP_AUDIO=1`, deletes the audio.

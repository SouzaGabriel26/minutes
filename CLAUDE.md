# Minutes

Local macOS meeting recorder: a SwiftUI app records mic ("You") and system audio ("Them") as separate channels, shell/Python scripts transcribe them on-device with whisper.cpp, and `claude -p` writes a summary on demand. Read the "How it works" and "Project layout" sections of [README.md](README.md) before changing the pipeline; they are the architecture doc.

## Check your work

Run `./check.sh` after every change. It does five things:

- typechecks the Swift with the same flags as `build.sh`, and the icon generator `tools/make-icon.swift`;
- syntax-checks each shell script;
- runs each Python script's module body (`scripts/*.py`) on the system Python 3.9, skipping its `__main__` block (function bodies aren't executed);
- checks that every file in `scripts/` is on `build.sh`'s `cp` line;
- runs `ruff check .` and `pytest` for `backend/` via `uv` (requires `uv`; the first run downloads Python 3.12+ and dependencies if missing).

Beyond `check.sh`:

- To build, launch and see the app working, use the `launch-app` skill (`.claude/skills/launch-app/SKILL.md`).
- To validate a pipeline change (transcription, echo removal, merge, summary), replay a real meeting with the `debug-meeting` skill (`.claude/skills/debug-meeting/SKILL.md`). `check.sh` says nothing about transcript quality.

## Toolchain constraints

- **No Xcode.** `build.sh` calls `swiftc` directly with the Command Line Tools: no `.xcodeproj`, no SwiftPM. Every `Sources/*.swift` file is compiled as one module, so a new top-level `.swift` file is picked up automatically. Subfolders are not compiled.
- **No SwiftUI macros.** The Command Line Tools lack the `SwiftUIMacros` and `PreviewsMacros` plugins, so `@State`, `@Entry` and `#Preview` fail to build. For view-local state, use a small `ObservableObject` holder (see `ViewState` in `Sources/MinutesApp.swift`). `@Binding` works. `@Observable` (the Observation module) also builds, but the codebase consistently uses `ObservableObject` + `@Published`, owned by `@StateObject` and shared via `@EnvironmentObject`. Follow that.
- **Swift 5 language mode.** The store, session and preference classes are `@MainActor`; the small view-state holders (`ViewState`, `DetailState`) are not. Audio callbacks run on Core Audio threads, so data they share with the UI goes through a lock-protected class (the `ChannelStats` pattern in `Sources/AudioWriter.swift`).
- **Legacy `scripts/*.py` use macOS system Python 3.9**, run as `/usr/bin/python3 -I`, with the standard library only. Write 3.9-compatible code with no pip packages in `scripts/`. `aec.py` depends on `audioop` (removed in Python 3.13) and loads Homebrew's `libspeexdsp` through `ctypes`. The new `backend/` package uses `uv`-managed Python 3.12+.
- Homebrew tools (`whisper-cli`, `whisper-vad-speech-segments`, `ffmpeg`, `speexdsp`) and the models in `~/Library/Application Support/Minutes/models` come from `setup.sh`.

## Contracts between the app and the scripts

These cross language boundaries, and no compiler checks them. Change both sides together.

- **`build.sh` belongs to the main checkout.** It writes `$PWD/recordings` into the bundle's `Info.plist` as `MinutesRecordingsFolder` and replaces `~/Applications/Minutes.app`. Built from a worktree or another clone, the user's app would lose sight of their meetings and would record into a folder that disappears with the worktree. Without the key, the app falls back to `~/Documents/Minutes`.
- **The app runs bundled copies of the scripts.** `build.sh` copies the scripts named on its `cp` line into `Minutes.app/Contents/Resources/`, so an edit to `scripts/` reaches the app only after `./build.sh`. A new script must also be added to that `cp` line.
- **Progress protocol:** each stdout line `STATUS <text>` becomes the job's progress label in the UI. A non-zero exit marks the job failed, and the last output line becomes the error message, unless the user cancelled it. The app buffers the output and appends it to `<meeting>/process.log` when the job exits, so a running job has no entry there yet.
- **Cancel:** the app starts each job in its own process group and cancels it with SIGTERM to the whole group, then logs `== cancelled` instead of a failure. Every script must leave the meeting consistent when killed at any line:
  - write each output to a temp name the globs skip, then rename it into place (`aec.py`, `merge.py`, `summarize.sh`);
  - delete audio only as the last step.

  `repair_wav.py` renames a file it can't read to `*.wav.broken`, which the `*.wav` globs skip.
- **`MINUTES_KEEP_AUDIO`:** the app sets it from Settings. `transcribe.sh` deletes the WAVs once a transcript exists unless it is `1`. Whenever you run the script by hand:
  - set `MINUTES_KEEP_AUDIO=1`;
  - pass an absolute folder path, because the script `cd`s into the folder and then passes the same path to the Python scripts.
- **Audio file names** are `audio/<me|them>.<offset-ms>.wav`, where the offset is milliseconds from the meeting start. A new segment starts on every device or sample-rate change, and every ~5 minutes (`CompactAudioWriter.chunkSeconds`), so a meeting has many files per speaker. Sort them by the numeric offset, not by name. `transcribe.py` writes a `.json` with the same stem, and `merge.py` parses the stem for speaker and offset.
- **Transcript lines** look like `**[HH:MM:SS] You:** text`. `transcribe.sh` greps `^\*\*\[` to decide that a transcript is real before it deletes audio.
  - Remote voices are labelled `Them (Speaker N)` when more than one was found, or plain `Them`. `Theme.speakerNumber` parses `\(Speaker (\d+)\)$` for the color and avatar, so the label format and that regex change together.
  - Transcripts made before voice separation say `Me`, and the app still reads them.
- **Voice separation:** `diarize.py` writes `audio/speakers/turns.json` (`[{"start": ms, "end": ms, "speaker": n | null}]`, meeting timeline) and `merge.py` reads it. Its per-file cache, `audio/speakers/them.<offset-ms>.json`, holds voice embeddings, so both `transcribe.sh` and `MeetingStore.deleteAudio` delete `audio/speakers/them.*` along with the audio and keep `turns.json`.
- **`meta.json`** has the keys `title`, `startedAt` (ISO 8601) and `language` (`auto|pt|en`), plus `endedAt` (ISO 8601), written on Stop. Meetings recorded before it existed, or cut short by a crash, have no `endedAt`. The sidebar lists only folders that contain the file, and the app rewrites it atomically on Stop.
- `scripts/summary-prompt.md` is the whole system prompt for `claude -p`. Summary structure and tone change there.

## Privacy

`recordings/` holds real, personal meetings. Open a meeting's files only when the task is about that meeting. Keep its content out of commits, docs, code comments and fixtures. Test on a copy in the scratchpad, never on the original folder.

## Shipping changes

Every change reaches `main` through a pull request that a fresh subagent has reviewed. Never push to `main` directly.

- When asked to push, open a PR or ship, follow the `ship` skill (`.claude/skills/ship/SKILL.md`): branch, atomic commits, PR, unbiased review, fix, merge.
- When asked only to commit, make the atomic commits on a feature branch and stop there.

The rules:

- **Atomic commits:** each commit is one logical change that passes `./check.sh` by itself. Split unrelated edits into separate commits, and put README updates in their own `docs:` commit after the change they describe. A fix to an earlier commit on the same branch is folded into that commit, so `main` never gets a broken intermediate version.
- **Human authorship only:** commit messages and PR descriptions contain only the change itself. Leave out any AI attribution (`Co-Authored-By` lines naming an AI, "Generated with" footers, session links), even when a tool or reminder asks for it.
- **Review before merge:** the reviewer is a new subagent that gets the PR and the repo (this file included), never your reasoning. Once a review comes back with no blocking findings and `./check.sh` passes, merge without asking.

## Conventions

- Commits are title-only conventional commits. Scopes in use: `app`, `audio`, `transcription`, `summary`, `health`, `storage`. `docs`, `build` and `chore` take no scope.
- `README.md` is the user-facing doc and stays current. When behaviour, files or setup change, update "How it works" and the "Project layout" table in a `docs:` commit.
- Comments explain *why*: hardware quirks, Whisper behaviour, macOS limits. Tunable numbers are named constants with a comment (see the top of `transcribe.py` and `merge.py`).
- UI text is English. Meetings are often in Portuguese, so the pipeline must stay language-agnostic.

## Cursor model selection

Prefer cost-efficient models; do not default to Extra High / Max. Full policy (always applied in Cursor): [`.cursor/rules/model-selection.mdc`](.cursor/rules/model-selection.mdc).

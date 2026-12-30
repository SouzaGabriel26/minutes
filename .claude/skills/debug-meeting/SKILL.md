---
name: debug-meeting
description: Diagnose a recorded meeting and replay its pipeline (echo removal, transcription, voice separation, merge, summary) on a safe copy. Use when a transcript or summary is wrong, missing, garbled or mislabeled, when a job failed, or to validate a change to the backend's pipeline against real audio.
---

# Debug a meeting

Meetings live in `recordings/<YYYY-MM-DD HHhMM Title>/`. They are private: read only the meeting in question, and keep its content out of commits and code.

## 1. Locate the failing stage

Pick the meeting and read its files in this order. For the newest meeting, sort by `startedAt`. The folder name is not reliable: its date is UTC but its hour is local, so a late-evening meeting sorts as the next day. `ls -t` is wrong too, because it follows the last write.

```bash
grep -H '"startedAt"' recordings/*/meta.json | sort -t'"' -k4 | tail -1 | sed 's|/meta.json:.*||'
```

1. `process.log`: every transcribe/summarize run with its `STATUS` lines and errors. The last line of a failed run is what the app displayed. A run the user stopped ends with `== cancelled`. `== transcribe-ahead` lines are what was done during the recording, when that setting is on.
2. `audio/capture.log`: device changes, segment starts, 5-minute file cuts (`me chunk at …`), sample-rate corrections during recording.
3. `ls -la audio/`: which `<me|them>.<offset-ms>.wav` segments exist, which have a `.json`, and whether `audio/original/` exists (echo removal ran and changed the mic audio).

Map the symptom to a stage:

| Symptom | Stage | Look at |
|---|---|---|
| "Missing …" / "No audio found" | setup or audio already deleted | `setup.sh`, `ls audio/` |
| Them lines missing or silent | capture (permission, tap) | `capture.log`, `them.*.wav` size |
| A stretch of the meeting missing | crash recovery: a file with no readable header | crash-recovery lines in `process.log` (`audio_prep/repair.py`), `*.wav.broken` files |
| Them speech duplicated as You (or Me) | echo removal / merge echo filter | echo removal lines in `process.log` (`audio_prep/echo.py`), `ECHO_*` in `transcription/merge.py` |
| Wrong timestamps, drift | segment offsets, rate correction | `capture.log`, file stems |
| Repeated or hallucinated lines | Whisper / VAD clipping, merge repeat filter | `.json` segments, `transcription/clips.py` constants, `REPEAT_WINDOW_MS` in `transcription/merge.py` |
| Lines right but badly joined | merge | `transcription/merge.py` constants |
| Plain "Them" where voices were expected, or wrong Speaker numbers | voice separation, merge labelling | voice separation lines in `process.log` (`speech can't run` gives the reason: it could not get its models, or stalled), `audio/speakers/turns.json`, `SAME_VOICE` in `voices/linking.py`, how many lines the voice check moved (`MARGIN` in `voices/check.py`), the voice labelling in `transcription/merge.py` |
| Summary off | prompt or inputs | `notes.md`, `transcript.md`, `scripts/summary-prompt.md` |

Done when you can name the stage and point at the evidence (a log line, a file, a JSON segment).

## 2. Replay on a copy

Work on a copy in the scratchpad, never on the original folder. Run the checkout's `backend/` with `uv run --directory backend minutes …`, not the app's pinned copy, so your edits take effect without a commit or a rebuild. Paths under `backend/src/minutes/` below are relative to that package.

`SRC` is the meeting folder under the app's recordings folder, the `MinutesRecordingsFolder` in `~/Applications/Minutes.app/Contents/Info.plist`. Use absolute paths, because `uv run --directory backend` runs from `backend/`. `WORK` is `<scratchpad>/replay/meeting`, alone in its folder because a summary replay also writes a search index, with the meeting's text, next to it. Shell variables don't survive between tool calls, so put both assignments at the start of **every** command below:

```bash
SRC="<absolute recordings folder>/<meeting>"; WORK="<scratchpad>/replay/meeting"
rm -rf "<scratchpad>/replay" && mkdir -p "<scratchpad>/replay" && cp -R "$SRC" "$WORK"
```

Voice separation reuses its per-file results in `audio/speakers/them.*.json`. They depend on `DIARIZE`, `EMBED` (`adapters/speech_cli.py`), `EMBED_SECONDS`, `MIN_EMBED_SECONDS` (`voices/stage.py`) and the `speech` version. When you change one of those, delete them in the copy first, or the replay won't show your change: `rm -f "$WORK"/audio/speakers/them.*`. `SAME_VOICE` and the clustering in `voices/linking.py`, and `MARGIN` and `VOICE_MS` in `voices/check.py`, are applied after the cache, so they need no wipe. A wipe re-diarizes every chunk, which takes minutes.

A meeting recorded with *Transcribe during the meeting* on, and not transcribed since, has `audio/ahead.json`: the replay then keeps the Whisper output and the cleaned mic files it lists. Before replaying a change to echo removal, VAD, clips or Whisper, delete it in the copy: `rm -f "$WORK"/audio/ahead.json`.

Pick the replay that covers the stage:

- **Transcription** (minutes; needs WAVs): `MINUTES_KEEP_AUDIO=1 uv run --directory backend minutes transcribe "$WORK" <auto|pt|en>`. Without `MINUTES_KEEP_AUDIO=1` it deletes the copy's audio at the end.
  - Echo removal copies the mic originals to `audio/original/`, and each later run starts again from those, so replays are repeatable.
- **Summary** (sends the notes and transcript text to Claude, then the summary once more to find the meeting type): `uv run --directory backend minutes summarize "$WORK"`

## 3. Compare and conclude

`diff "$SRC/transcript.md" "$WORK/transcript.md"` (or the summary) shows what your change did. Done when the symptom is gone in the replay and the rest of the transcript did not get worse. Read the diff, not only the line you targeted. Report the stage, the cause, and the before/after evidence. Then delete the copy and its search index, which hold the private audio and text: `rm -rf "<scratchpad>/replay"`.

If the fix is in `backend/` or `scripts/summary-prompt.md`, the app picks it up only once it is committed on `main` and `./frontend/build.sh` runs again (`launch-app` skill). Re-processing the original meeting is the user's call, done in the app after the rebuild: ⋯ → **Transcribe Again** (only while the meeting still has audio) or **Summarize Again**. When you offer it, tell them:
- it overwrites `transcript.md` (or `summary.md`);
- with *Keep audio after transcribing* off, Transcribe Again deletes the meeting's audio when it finishes.

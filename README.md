# Minutes

A lightweight, local meeting recorder for macOS, inspired by Granola.

It records your meeting in two channels, lets you take timestamped notes while
you talk, transcribes everything **on your Mac** when the meeting ends, and has
Claude write a summary that focuses on the topics you noted.

Requires macOS 14.4+ on Apple Silicon.

## How it works

```
 During the meeting                      After you press Stop
 ──────────────────                      ────────────────────
 Microphone ──► audio/me.<ms>.caf   ─┐
                                     ├─► ffmpeg ─► whisper.cpp ─► merge.py ─► transcript.md ─┐
 System audio ─► audio/them.0.caf   ─┘   (16 kHz)   (local, Metal)  (one timeline)               ├─► claude -p ─► summary.md
                                                                                                 │
 Notes window ─► notes.md  ──────────────────────────────────────────────────────────────────────┘
```

### 1. Recording (Swift app)

- **You ("Me")**: `MicRecorder` records the default microphone with `AVAudioEngine`.
  If the input device changes mid-call (for example, AirPods connect), it starts a new
  segment file named with its offset in milliseconds (`me.95000.caf`), so the timeline stays correct.
- **Everyone else ("Them")**: `SystemAudioRecorder` creates a **Core Audio process tap**
  (macOS 14.2+), the same mechanism Granola uses on macOS. It captures everything the Mac
  plays, so it works with Zoom, Meet, Teams, Slack or anything else, with no bot joining
  the call and no screen recording.
- Splitting your voice and theirs into two files is what labels the speakers. Nothing
  has to guess who is talking.
- During the call the app only writes audio to disk, which uses almost no CPU.

### 2. Notes

The floating window has one text field. Each note you add gets the elapsed time
(`[00:12:40] pricing objection`) and is saved to `notes.md` right away.

### 3. Transcription (`scripts/process.sh`, runs when you press Stop)

1. `ffmpeg` converts each recording to 16 kHz mono WAV, then deletes the large raw `.caf`.
2. [`whisper.cpp`](https://github.com/ggml-org/whisper.cpp) transcribes each file **locally**
   with the `large-v3-turbo` model on the GPU (Metal). Silero voice-activity detection
   skips silence, which stops Whisper from inventing text during quiet stretches.
   Nothing leaves your Mac in this step.
3. `scripts/merge.py` combines both channels into one timeline sorted by time. It drops
   "Me" lines that repeat what "Them" said at the same moment (that happens when your mic
   hears your speakers), and joins consecutive lines from the same speaker into one turn.

### 4. Summary

`process.sh` pipes `notes.md` + `transcript.md` into `claude -p` (Claude Code's
non-interactive mode) with the instructions in `scripts/summary-prompt.md`.
Claude prioritizes your notes. For each one, it looks at what was said around
its timestamp. It also lists decisions, action items and open questions, in the
language of the meeting.

`claude -p` runs inside the meeting's folder and uses the account you're already
logged into in Claude Code, so it needs no extra setup. Only the text (notes and
transcript) goes to Claude, never the audio. If `claude` isn't installed, the
summary step is skipped.

## Setup

```bash
./setup.sh   # whisper.cpp + ffmpeg (Homebrew) and models (~550 MB) in ~/Library/Application Support/Minutes
./build.sh   # builds and installs ~/Applications/Minutes.app (Command Line Tools only, no Xcode)
```

On the first Start, macOS asks for **Microphone** and **System Audio Recording**
permission. If the "Them" side comes out silent, enable Minutes under System Settings →
Privacy & Security → Screen & System Audio Recording → *System Audio Recording Only*.

The app is ad-hoc signed, so macOS may ask for permissions again after each rebuild.

## Usage

1. Open Minutes, type a title, choose the language (Auto / Português / English), and press **Start**.
2. Type notes during the meeting. The pin button keeps the window on top.
3. Press **Stop** (⌘.). When it finishes, **Summary** opens the result.

Meetings are saved in `recordings/` inside this repo (git-ignored). `build.sh`
writes that path into the app.

```
recordings/2026-11-05 14h00 Launch sync/
├── notes.md        your timestamped notes
├── transcript.md   merged Me/Them timeline
├── summary.md      Claude's summary, centered on your notes
├── meta.json       title, start time, language
├── process.log     output of the processing step
└── audio/          16 kHz WAVs + Whisper JSON
```

To re-run processing by hand (for example, with a different language):

```bash
bash scripts/process.sh "recordings/<meeting>" pt
```

## Tips

- **Headphones** give the cleanest transcript. Without them, the echo filter catches most duplicates, but not all.
- **A faster or smaller model**: set `MINUTES_WHISPER_MODEL=/path/to/ggml-*.bin`.
- **Disk**: about 230 MB per hour of meeting once processing finishes.

## Project layout

| Path | Purpose |
|---|---|
| `Sources/MinutesApp.swift` | SwiftUI window: title, language, Start/Stop, notes |
| `Sources/MeetingSession.swift` | Meeting state, files, runs `process.sh` |
| `Sources/MicRecorder.swift` | Microphone capture |
| `Sources/SystemAudioRecorder.swift` | System audio via Core Audio process tap |
| `scripts/process.sh` | Convert, transcribe, merge, summarize |
| `scripts/merge.py` | Two channels → one transcript, echo removal |
| `scripts/summary-prompt.md` | Instructions for the summary |

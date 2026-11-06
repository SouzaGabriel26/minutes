# Minutes

A lightweight, local meeting recorder for macOS, inspired by Granola
([how Granola works](docs/granola-research.md)).

It records your meeting in two channels and lets you take timestamped notes
while you talk. When the meeting ends, it transcribes everything **on your
Mac**. When you ask for it, Claude writes a summary that focuses on the
topics you noted.

Requires macOS 14.4+ on Apple Silicon.

## How it works

```
 During the meeting                     After Stop (automatic, local)                       When you click Summarize
 ──────────────────                     ─────────────────────────────                       ────────────────────────
 Microphone ──► audio/me.<ms>.wav   ─┬─► echo removal (aec.py) ─┐
                                     │                          ├─► Silero VAD ─► speech clips ─► whisper.cpp ─► merge.py ─► transcript.md ─┐
 System audio ─► audio/them.<ms>.wav ─┴─────(reference)──────────┘                                                                         ├─► claude -p ─► summary.md
 Notes window ─► notes.md  ─────────────────────────────────────────────────────────────────────────────────────┘
```

### 1. Recording (Swift app)

- **You ("Me")**: `MicRecorder` records the microphone with `AVAudioEngine`.
- **Everyone else ("Them")**: `SystemAudioRecorder` captures everything the Mac plays through a
  **Core Audio process tap** (macOS 14.2+), the same mechanism Granola uses. No bot joins the
  call, and there's no screen recording.
- Splitting your voice and theirs into two files is what labels the speakers.
- `CompactAudioWriter` converts both channels to **16 kHz mono 16-bit WAV** as they're recorded
  (about 115 MB/hour each), so nothing big piles up on disk.
- **Device changes**: when the input or output device changes, or its sample rate changes (Bluetooth
  headsets drop to 16 kHz "call mode" when a call starts), a new segment file starts. Its name holds
  its offset from the meeting start in milliseconds (`them.95000.wav`). The system-audio recorder
  also checks the delivered sample rate against the wall clock and corrects it if they disagree.
- During the call the app only writes audio to disk. Capture details go to `audio/capture.log`.

### 2. Notes

A single text field. Each note you add gets the elapsed time (`[00:12:40] pricing objection`)
and is saved to `notes.md` right away.

### 3. Transcription (`scripts/transcribe.sh`, runs automatically after Stop)

1. **Echo removal** (`aec.py`): without headphones, the mic also hears the other people through the
   speakers. The "Them" channel is exactly what the speakers played, so it's a perfect reference for
   an acoustic echo canceller ([speexdsp](https://speex.org/)). The script estimates the
   speaker→mic delay, then cancels the echo and suppresses what's left of it. It keeps the result only
   if the canceller removed real echo, so headset recordings pass through. Your own voice comes through
   at about the same level. The originals are kept in `audio/original/`.
2. `transcribe.py` runs **Silero VAD** (`whisper-vad-speech-segments`) to find where people speak.
3. Nearby speech is grouped into clips of up to 28 s and sliced out of the WAV.
4. The language is detected once per channel from about 30 s of speech, unless you chose one.
5. A single `whisper-cli` run (large-v3-turbo, Metal) transcribes all the clips. Each result is
   shifted back to meeting time, so timestamps stay exact even across long silences.
6. `merge.py` puts both channels on one timeline. It drops Whisper repetition loops and "Me" lines
   that echo what "Them" said at the same moment (your mic hearing your speakers), and joins
   consecutive lines from the same speaker.

It runs at low priority. Expect about 7 minutes for a 30-minute meeting on an M2. Nothing leaves your Mac.

### 4. Summary (`scripts/summarize.sh`, when you click **Summarize**)

`notes.md` + `transcript.md` are piped into `claude -p` (Claude Code's non-interactive mode) with
the instructions in `scripts/summary-prompt.md`. Claude prioritizes your notes. For each one, it
looks at what was said around its timestamp. It also lists decisions, action items and open
questions, in the language of the meeting.

`claude -p` runs inside the meeting's folder with the account you're already logged into in
Claude Code. Only text goes to Claude, never audio.

### 5. System health bar

The top of the window warns about conditions that make a Mac stutter during calls, along with how to fix them:

| Check | Warns when |
|---|---|
| Free disk | < 15 GB (critical < 5 GB): macOS swaps to disk, and a full disk stalls everything |
| Memory | Memory pressure is high or critical, or more than 6 GB is in swap |
| Uptime | Not restarted in 3+ days |
| Bluetooth | The headset is in 16 kHz call mode (lower transcript quality) |
| While recording | No computer audio for 90 s, the mic is silent, or system audio is recording at the wrong speed |

## Setup

```bash
./setup.sh   # whisper.cpp + ffmpeg (Homebrew) and models (~550 MB) in ~/Library/Application Support/Minutes
./build.sh   # builds and installs ~/Applications/Minutes.app (Command Line Tools only, no Xcode)
```

On the first Start, macOS asks for **Microphone** and **System Audio Recording** permission. If the
"Them" meter stays flat while people talk, enable Minutes under System Settings → Privacy & Security
→ Screen & System Audio Recording → *System Audio Recording Only*.

The app is ad-hoc signed, so macOS may ask for permissions again after each rebuild.

## Usage

The window has a sidebar with **New Meeting** at the top, then your meetings, newest first. The
system health bar is at the bottom of the sidebar.

1. Select **New Meeting**, type a title, choose the language (Auto / Português / English), and press
   **Start** (⌘↩).
2. Watch the Me/Them meters move, and type notes (Enter adds one).
3. Press **Stop** (⌘.). The app jumps to the meeting, which transcribes in the background.
4. Read the formatted **Summary**, **Transcript** (searchable, with times and Me/Them labels) and
   **Notes** tabs. Click **Summarize** to have Claude write the summary. The ⋯ menu copies the summary or
   transcript, re-runs either step, opens the folder or VS Code, and deletes the audio or the meeting.

The window behaves like any other window. Use the pin button in the toolbar to keep it above other
apps during a call. The setting is remembered.

**Audio is deleted once the meeting is transcribed.** It's only needed for transcription, and the
transcript, notes and summary stay. To keep it (so you can transcribe again later), turn on
*Keep audio after transcribing* in Minutes → Settings (⌘,).

Meetings are saved in `recordings/` inside this repo (git-ignored). `build.sh` writes that path into the app.

```
recordings/2026-11-05 14h00 Launch sync/
├── notes.md        your timestamped notes
├── transcript.md   merged Me/Them timeline
├── summary.md      Claude's summary (after Summarize)
├── meta.json       title, start time, language
├── process.log     output of transcription/summary runs
└── audio/          Whisper JSON, capture.log (+ 16 kHz WAVs until transcribed)
```

To run the steps by hand:

```bash
# Use an absolute path. MINUTES_KEEP_AUDIO=1 keeps the audio (otherwise it's deleted after transcribing).
MINUTES_KEEP_AUDIO=1 bash scripts/transcribe.sh "$PWD/recordings/<meeting>" pt
bash scripts/summarize.sh "$PWD/recordings/<meeting>"
```

## Tips

- Your Mac's state matters more than the app. Keep 20+ GB free and restart every few days.
- **Any audio setup works.** With a Bluetooth headset, the 16 kHz "call mode" costs nothing for
  transcription, because Whisper works at 16 kHz anyway. With speakers and no headphones, echo removal
  takes the other people out of your mic channel.
- For a faster but less accurate model, set `MINUTES_WHISPER_MODEL=/path/to/ggml-*.bin`.

## Project layout

| Path | Purpose |
|---|---|
| `Sources/MinutesApp.swift` | Window, sidebar, settings |
| `Sources/RecorderView.swift` | Start/Stop, level meters, notes, health bar |
| `Sources/MeetingDetailView.swift` | Summary, transcript and notes tabs, meeting actions |
| `Sources/MarkdownView.swift` | Renders the Markdown summary and notes |
| `Sources/MeetingSession.swift` | The meeting being recorded, notes, capture checks |
| `Sources/MeetingStore.swift` | Saved meetings and the transcribe/summarize jobs |
| `Sources/MicRecorder.swift` | Microphone capture |
| `Sources/SystemAudioRecorder.swift` | System audio via Core Audio process tap |
| `Sources/AudioWriter.swift` | 16 kHz conversion and live levels |
| `Sources/SystemHealth.swift` | Disk, memory, uptime and Bluetooth checks |
| `check.sh` | Fast checks: Swift typecheck, shell syntax, Python 3.9 import/definition check |
| `scripts/transcribe.sh`, `transcribe.py` | VAD, clipping, Whisper |
| `scripts/aec.py` | Echo removal for speakers without headphones |
| `scripts/merge.py` | Two channels → one transcript |
| `scripts/summarize.sh`, `summary-prompt.md` | Claude summary |
| `docs/granola-research.md` | How Granola works, from inspecting the installed app |

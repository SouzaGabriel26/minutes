# How Granola works on macOS: research notes

This is what we learned by inspecting the Granola desktop app installed on this Mac. We used it to design Minutes.

- **Target:** `/Applications/Granola.app`, version **7.726.2** (`com.granola.app`), Electron, universal binary (arm64 + x86_64).
- **Host:** MacBook Air M2, 16 GB RAM, macOS 27.0.1.
- **Date:** 2026-11-05.
- **Method:** static inspection only. We read `Info.plist`, listed the bundle's native modules, extracted `Resources/app.asar` with `@electron/asar`, and searched the bundled JavaScript. We also read Granola's cached feature flags (`~/Library/Application Support/Granola/local-state.json`) and watched its running processes with `ps`. We did not decompile anything, attach a debugger or capture network traffic. Statements marked *inferred* are conclusions drawn from code we read, not behavior we watched happen.

## 1. Architecture at a glance

Granola is an Electron app. Its main process (`dist-electron/main/index.js`, about 6.6 MB) starts a utility process for each subsystem:

| Utility process (`dist-electron/…`) | Purpose |
|---|---|
| `audio_process` | Native audio capture worker (used on **Windows**; see §2) |
| `local_asr_process` | On-device speech recognition (sherpa-onnx, Parakeet) |
| `local_diarization_process` | On-device speaker separation (plus a `Resources/granola-diarizer` binary) |
| `mic_monitor_v2_process` | Detects when other apps use the mic or play audio |
| `macos_mic_apps_with_devices_process` | Lists which apps hold which audio devices (meeting detection) |
| `accessibility_process` | Reads the Accessibility tree of meeting apps (speaker names) |
| `eventkit_process` | Calendar (EventKit) |
| `sqlite_process` | Local database (`better-sqlite3-multiple-ciphers`, encrypted) |
| `tcc_process` | Permission state (microphone, screen and system-audio recording) |
| `third_party_meeting_automation_process`, `mission_control_process`, `network_doctor_process`, `dictation_utils_process` | Meeting app automation, window management, connectivity checks, dictation |

`Resources/native/` holds about 20 Node native modules: `ax_meeting_detector.node`, `accessibility_tree.node`, `eventkit.node`, `tcc.node`, `macos_mic_apps_with_devices.node`, `keychain.node` and others. With the app idle, we counted about 10 Granola processes running, which had been up for 3 days.

## 2. Audio capture

Granola records **two separate streams** and never needs to work out which voice is the user's:

| Stream | macOS mechanism | Evidence |
|---|---|---|
| **Microphone** (the user) | `getUserMedia` inside a Chromium renderer, processed by an `AudioWorkletProcessor` that batches 100 ms Float32 frames (`dist-app/assets/audioWorkletProcessor-*.js`) | Feature flag `browser_audio_capture: true`; capture mode `browser` on macOS (`hA()` returns `browser` unless the platform is win32) |
| **System audio** (everyone else) | Chromium's **loopback** display-media audio. Granola sets Chromium flags at startup: `MacCatapSystemAudioLoopbackCapture` (Core Audio process tap, macOS 14.2+) when the `core_audio` flag is on, otherwise `MacSckSystemAudioLoopbackOverride` (ScreenCaptureKit), plus `MacLoopbackAudioForScreenShare`. `setDisplayMediaRequestHandler` answers with `audio: 'loopback'`. | Flag `core_audio: true`; `Info.plist` has `NSAudioCaptureUsageDescription` and `NSScreenCaptureUsageDescription` ("uses screen capture to transcribe system audio") |

On Windows, a native `granola.native.windows.*.node` runs in `audio_process`. It uses per-process WASAPI loopback with special handling for Teams (`windows_teams_device_loopback`, `windows_process_loopback_blind`).

Safeguards in the code: an `audio_process_max_memory_restart` flag (500 MB), `audio_capture_reacquire_max_retries` (5), and a hang watchdog (`hang_watchdog_worker.js`) that reports "Application Not Responding" events to Sentry.

## 3. Transcription

By default, transcription happens **in the cloud and streams live**:

- Audio goes over a websocket to Granola's relay at `wss://transcription.granola.club/transcription`.
- The relay forwards it to **Deepgram** (`api.deepgram.com/v1/listen`) or **AssemblyAI Universal streaming** (`streaming.assemblyai.com/v3/ws`).
- If the relay is unreachable, the client gets a short-lived token (`/v1/get-transcription-auth-token`) and connects to the provider directly. Its network doctor reports this as "falling back to connecting to the transcription provider directly".
- Flags such as `transcription_assembly_turn_detection`, `multilingual_transcription_provider: assembly-universal-3-5-pro` and `transcription_keyterm_phrases` tune the providers.

A **local mode** also ships, but it was disabled for us (`transcription_local_asr: false`):

- `local_asr_process` uses **sherpa-onnx** with `sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8` (English, with hotwords), Silero-style voice-activity detection, and a stabilizer that commits partial results once they stop changing.
- There is also a bundled `whisper-server-v1.9.1-metal-darwin-arm64` (`whisper-small-en-q5-keyterms`).

## 4. Meeting context

- **Calendar:** EventKit plus Google Calendar polling (`google_calendar_polling_interval_ms: 600000`) supplies the title, attendees and time.
- **Meeting detection:** the mic monitor and `macos_mic_apps_with_devices` notice when Zoom, Meet or Teams start using audio devices, and `ax_meeting_detector.node` confirms it.
- **Speaker names:** `accessibility_process` polls the **Accessibility tree** of the meeting app every **250 ms** (`i=250` in the poller) and sends a snapshot to the renderer whenever it changes. Zoom, Teams and Meet-in-Chrome have speaker attribution flags enabled (`zoom_speaker_attribution`, `teams_speaker_attribution`, `meet_chrome_native_speaker_attribution`). A Chrome extension host (`Resources/native-host/meet-consent-host`) handles Meet.
- **Summaries and chat:** the client sends the transcript and the user's notes to `stream.api.granola.ai/v1/generate-summary`, `/v1/chat-with-documents`, `/v1/pre-meeting-brief` and similar endpoints. An LLM proxy (`/v1/llm-proxy-stream`) generates the result on the server.

## 5. Why it may freeze a Mac (hypotheses)

We never caught a freeze while watching, and Granola keeps no local logs (they go to its backend), so these are ranked hypotheses:

1. **Accessibility polling every 250 ms.** Reading a Chromium app's Accessibility tree makes Chromium build and maintain that tree for its pages. That is known to be expensive with many tabs open. It fits "sometimes fine, sometimes not", since the cost depends on the open tabs. *Inferred.*
2. **Running constantly:** about 10 resident processes, plus Chromium loopback capture in a hidden renderer, all running alongside the meeting app and a browser on a 16 GB machine.
3. **Machine state (observed later):** about 10 GB of swap in use, under 6 GB of free disk (98% full) and 3 days of uptime. When the disk is nearly full, swapping stalls the whole system regardless of which app is recording.

## 6. What Minutes does differently

| | Granola | Minutes |
|---|---|---|
| Mic capture | Chromium `getUserMedia` | `AVAudioEngine` |
| System audio | Chromium loopback (Core Audio tap / ScreenCaptureKit) | Core Audio process tap directly, written as 16 kHz mono WAV |
| Transcription | Cloud, live (Deepgram / AssemblyAI) | Local, after the meeting (whisper.cpp large-v3-turbo + Silero VAD) |
| Speaker labels | Two streams + Accessibility tree for names | Two streams ("Me" / "Them") |
| Summary | Granola backend LLM | `claude -p`, centered on the user's timestamped notes |
| Work during the call | ~10 processes, live streaming, Accessibility polling | Writing audio to disk only |

### Lessons learned while building Minutes

- **Bluetooth headsets switch to 16 kHz "call mode"** when a meeting starts. The process tap's own format still reported 48 kHz, and trusting it produced audio 3× too fast, which Whisper turned into repeated nonsense ("So we're going to have to do that." in a loop). Minutes now takes the rate from the aggregate device, checks it against the wall clock a few seconds in, and starts a new segment whenever the output device or its rate changes.
- **whisper.cpp's built-in `--vad` merges speech across long silences.** One segment ran from 01:40 to 25:34. Minutes runs Silero VAD separately, slices speech into clips of up to 28 s, and transcribes them all in one Whisper run with exact offsets.

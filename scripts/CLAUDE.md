# Pipeline scripts (`scripts/`)

The transcription and summary pipeline the app runs today. It is being ported to `backend/` (ROADMAP Phase 1); until then, these rules hold.

- **System Python 3.9.** `transcribe.sh` runs `scripts/*.py` as `/usr/bin/python3 -I`, with the standard library only. Write 3.9-compatible code (no `int | None` at runtime, no `match`) and no pip packages. `aec.py` depends on `audioop` (removed in Python 3.13) and loads Homebrew's `libspeexdsp` through `ctypes`.
- Architecture: "How it works" and "Project layout" in [README.md](../README.md). Read them before changing the pipeline.
- Homebrew tools (`whisper-cli`, `whisper-vad-speech-segments`, `ffmpeg`, `speexdsp`) and the models in `~/Library/Application Support/Minutes/models` come from `setup.sh`.
- Every script is a job the app starts, reports progress through and can kill at any line, and every file it writes is read by the app or another script. Before changing a script, read [docs/contracts.md](../docs/contracts.md): `STATUS` lines, cancel safety, `MINUTES_KEEP_AUDIO`, file names and formats, and the `frontend/build.sh` `cp` line a new script must join.
- To check transcript or summary quality after a change, replay a meeting with the `debug-meeting` skill (`.claude/skills/debug-meeting/SKILL.md`).

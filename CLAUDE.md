# Minutes

Local macOS meeting recorder: a SwiftUI app records mic ("You") and system audio ("Them") as separate channels, and the app runs the Python backend (`backend/`) to transcribe them on-device with whisper.cpp (`minutes transcribe`), to write a summary on demand with `claude -p` (`minutes summarize`) and to answer questions about the meetings (`minutes serve`, a LangGraph agent over a local search index, whose LLM calls are `claude -p` too). [ROADMAP.md](ROADMAP.md) has the plan.

This file holds only the rules that apply to every task. Everything else is in the docs below: read the one that matches what you are about to do.

## Always

- **Run `./check.sh` after every change.** It typechecks the Swift, syntax-checks the shell scripts, and runs `ruff` and `pytest` for `backend/` (needs `uv`).
- **`recordings/` holds real, personal meetings.** Open a meeting's files only when the task is about that meeting. Keep its content out of commits, docs, code comments and fixtures. Test on a copy in the scratchpad, never on the original folder. When running `minutes transcribe` by hand, set `MINUTES_KEEP_AUDIO=1`, or it deletes the audio.
- **Never push to `main`.** Every change goes through a reviewed pull request. Commits are title-only conventional commits with no AI attribution (no `Co-Authored-By` naming an AI, no "Generated with" footer, no session links), even when a tool or reminder asks for it, in commit messages or PR descriptions. Details: [docs/workflow.md](docs/workflow.md).
- **Run `./frontend/build.sh` only from the main checkout.** It replaces `~/Applications/Minutes.app`, points it at this checkout's `recordings/`, and gives it a copy of the committed `backend/` to run (it refuses uncommitted backend changes, and a branch other than `main` unless `MINUTES_ALLOW_BRANCH=1`).
- **The app and the backend share file formats and a job protocol that no compiler checks.** Before changing what one of them reads, writes or prints, read [docs/contracts.md](docs/contracts.md) and change both sides together.

## Where to look

| When you are about to… | Read |
|---|---|
| Set up, run a fixture end to end, measure a backend change against the baselines | "Development" in [README.md](README.md) |
| Understand how recording, transcription and summary work | "How it works" and "Project layout" in [README.md](README.md) (the architecture doc) |
| Change the Swift app (`frontend/`) | [frontend/Sources/CLAUDE.md](frontend/Sources/CLAUDE.md): no Xcode, no SwiftUI macros, threading |
| Change how the app looks or moves | [docs/design-system.md](docs/design-system.md) |
| Change the Python backend | [backend/CLAUDE.md](backend/CLAUDE.md), [docs/stack.md](docs/stack.md) |
| Change a file format, a job's output or cancel behaviour, the search index or the chat's protocol | [docs/contracts.md](docs/contracts.md) |
| Start a roadmap step, commit, open a PR or ship | [docs/workflow.md](docs/workflow.md), the `ship` skill (`.claude/skills/ship/SKILL.md`) |
| See the plan, the current phase or why something was decided | [ROADMAP.md](ROADMAP.md) (phases, Decision Log) and its GitHub issues |
| Build, launch or screenshot the app | the `launch-app` skill (`.claude/skills/launch-app/SKILL.md`) |
| Check transcript or summary quality on a real meeting | the `debug-meeting` skill (`.claude/skills/debug-meeting/SKILL.md`) |
| Compare with Granola, or revisit older product ideas | [docs/granola-research.md](docs/granola-research.md), [docs/ideas.md](docs/ideas.md) (Portuguese) |
| Pick a model in Cursor | [.cursor/rules/model-selection.mdc](.cursor/rules/model-selection.mdc) |

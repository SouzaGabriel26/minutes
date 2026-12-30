---
name: launch-app
description: Build, install and launch Minutes.app to see a change running. Use when asked to run, start, rebuild or screenshot the app, or to confirm a Swift or backend change works in the real app.
---

# Launch the app

The installed app is the user's real recorder. Every step keeps it pointed at their meetings, and none of them interrupts a recording or a job.

1. **Check:** `./check.sh`. Done when it prints `All checks passed`.

2. **Confirm this is the checkout the app records into.** `frontend/build.sh` writes this checkout's `recordings/` into the app. Compare that with the folder the installed app uses now:
   ```bash
   cd "$(git rev-parse --show-toplevel)"
   REC=$(/usr/libexec/PlistBuddy -c 'Print :MinutesRecordingsFolder' ~/Applications/Minutes.app/Contents/Info.plist 2>/dev/null)
   if [ -z "$REC" ]; then echo "FIRST INSTALL"
   elif [ "$REC" = "$PWD/recordings" ]; then echo "SAME CHECKOUT"
   else echo "OTHER CHECKOUT: the app records into $REC"; fi
   ```
   - `SAME CHECKOUT`: continue.
   - `OTHER CHECKOUT` (a worktree, a second clone): stop. Building here would hide the user's meetings and record new ones into this folder. Typecheck here, and ask the user to build from the checkout that owns their recordings.
   - `FIRST INSTALL`: ask the user to confirm that meetings should be saved in `$PWD/recordings`.

   Done when it prints `SAME CHECKOUT`, or the user has confirmed a first install.

3. **Commit what the app should run.** The jobs run a copy of `backend/` (and `scripts/summary-prompt.md`) exported from the committed `HEAD`, and `frontend/build.sh` refuses to build when either has uncommitted changes, or when the checkout is not on `main`.
   - On `main`: commit or stash first.
   - To try a branch in the real app: commit on the branch, and set `MINUTES_ALLOW_BRANCH=1` on the build below. The app then runs that branch's backend on real meetings, and transcribe deletes their audio, so rebuild from `main` once you are done.

   Done when `git status --short -- backend scripts/summary-prompt.md` prints nothing.

4. **Build, and relaunch only when idle.** Building is safe while the new app is running: each commit gets its own backend copy, and the build removes no older copy while Minutes is running. (An app from before the backend switch loads its bundled scripts step by step, so for that first build, wait for its jobs to finish.) Relaunching is not safe:
   - **A relaunch kills a running job** and drops the queued ones, which live only in the app's memory (their meetings go back to *Not transcribed*). Check the sidebar for *Waiting…* before you relaunch.
   - **The app has no quit handler.** Quitting mid-recording loses the rest of the meeting.

   So build, then check everything right before the quit:
   ```bash
   job() { pgrep -f 'pipeline/[^/]+/backend/\.venv/bin/minutes (transcribe|summarize|enrich|index|prepare)' >/dev/null; }
   recording() { [ -n "$(find "$PWD/recordings" -name '*.wav' -mmin -1 2>/dev/null)" ]; }
   if ! ./frontend/build.sh; then echo "BUILD FAILED"
   elif job || recording; then echo "BUSY: built, not relaunched"
   else
     osascript -e 'quit app "Minutes"' 2>/dev/null
     for _ in $(seq 50); do pgrep -x Minutes >/dev/null || break; sleep 0.2; done
     open ~/Applications/Minutes.app
   fi
   ```
   (Prefix `./frontend/build.sh` with `MINUTES_ALLOW_BRANCH=1` for a branch, as in step 3.)
   - A WAV written in the last minute means a recording is in progress.
   - A `…/pipeline/<commit>/backend/.venv/bin/minutes transcribe`, `transcribe-ahead` (during a recording), `summarize`, `enrich`, `index` or `prepare` process means a job is running.
   - The first build of a commit runs `uv sync`, which needs the network and takes a little longer; later builds of the same commit reuse the copy.

   On `BUSY: built, not relaunched`:
   - tell the user the new build is installed but the running app is the old one, still running the old backend copy;
   - ask them to quit and reopen Minutes once the meeting or job is done (or re-run the relaunch half of this step then).

   Done when `pgrep -x Minutes` prints a PID after `Installed ~/Applications/Minutes.app`, or the user has been told about `BUSY`.

5. **Observe.**
   - Screenshot only the Minutes window, because other windows may show private content:
     ```bash
     R=$(osascript -e 'tell application "System Events" to tell process "Minutes" to set {p, s} to {position, size} of window "Minutes"' -e 'return (item 1 of p as text) & "," & (item 2 of p as text) & "," & (item 1 of s as text) & "," & (item 2 of s as text)')
     screencapture -x -R "$R" <scratchpad>/minutes.png
     ```
     Then Read the image. Error -1719 means the main window isn't open: ask the user to open it. If the bounds lookup fails another way (it needs Accessibility permission), or the image is black (it needs Screen Recording permission), ask the user to grant the permission. Don't fall back to a full-screen capture.
   - Runtime logs: `log stream --predicate 'process == "Minutes"' --style compact` (run it in the background).
   - Job output: `<meeting>/process.log`, written when each job exits, and by `transcribe-ahead` as it goes. Capture diagnostics: `<meeting>/audio/capture.log`.

## Gotchas

- Each rebuild re-signs ad hoc, so macOS may ask for Microphone and System Audio Recording permission again. Only the user can click those dialogs: tell them to, and wait.
- Recording needs real audio and a person in the loop. Ask the user to run a short Start → Stop test meeting rather than trying to drive one yourself. Then inspect the new folder in `recordings/` with the `debug-meeting` skill.
- Backend-only change (`backend/`, `scripts/summary-prompt.md`)? Replay a meeting by hand with `uv run --directory backend minutes …` (`debug-meeting` skill) instead of rebuilding. Rebuild only to test the app↔backend wiring.

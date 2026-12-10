---
name: launch-app
description: Build, install and launch Minutes.app to see a change running. Use when asked to run, start, rebuild or screenshot the app, or to confirm a Swift or script change works in the real app.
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

3. **Build only with no job running, and relaunch only when idle.** Two hazards:
   - **A running job loads each Python step from the bundle as it reaches it.** Rebuilding during a job mixes old and new scripts, and a mismatched merge can still pass the transcript check and delete the audio.
   - **The app has no quit handler.** Quitting mid-recording loses the rest of the meeting.

   A recording alone is safe to build over, because the running binary isn't touched. So check for jobs before the build, and check everything again right before the quit:
   ```bash
   job() { pgrep -f 'Resources/(transcribe|summarize)\.sh' >/dev/null; }
   recording() { [ -n "$(find "$PWD/recordings" -name '*.wav' -mmin -1 2>/dev/null)" ]; }
   if job; then echo "BUSY: job running, not built"
   elif ! ./frontend/build.sh; then echo "BUILD FAILED"
   elif job || recording; then echo "BUSY: built, not relaunched"
   else
     osascript -e 'quit app "Minutes"' 2>/dev/null
     for _ in $(seq 50); do pgrep -x Minutes >/dev/null || break; sleep 0.2; done
     open ~/Applications/Minutes.app
   fi
   ```
   - A WAV written in the last minute means a recording is in progress.
   - A `transcribe.sh` or `summarize.sh` process means a job is running.
   - Queued transcriptions live only in the app's memory. A relaunch drops them, and their meetings go back to *Not transcribed*, so check the sidebar for *Waiting…* before you relaunch.

   On `BUSY: job running`, wait for the job to finish (its `STATUS Done`, or `pgrep` going empty), then re-run this step. On `BUSY: built, not relaunched`:
   - tell the user the new build is installed but the running app is the old one;
   - ask them to quit and reopen Minutes once the meeting or job is done (or re-run the relaunch half of this step then).

   Done when `pgrep -x Minutes` prints a PID after `Installed ~/Applications/Minutes.app`, or the user has been told about `BUSY`.

4. **Observe.**
   - Screenshot only the Minutes window, because other windows may show private content:
     ```bash
     R=$(osascript -e 'tell application "System Events" to tell process "Minutes" to set {p, s} to {position, size} of window "Minutes"' -e 'return (item 1 of p as text) & "," & (item 2 of p as text) & "," & (item 1 of s as text) & "," & (item 2 of s as text)')
     screencapture -x -R "$R" <scratchpad>/minutes.png
     ```
     Then Read the image. Error -1719 means the main window isn't open: ask the user to open it. If the bounds lookup fails another way (it needs Accessibility permission), or the image is black (it needs Screen Recording permission), ask the user to grant the permission. Don't fall back to a full-screen capture.
   - Runtime logs: `log stream --predicate 'process == "Minutes"' --style compact` (run it in the background).
   - Job output: `<meeting>/process.log`, written when each transcribe or summarize job exits. Capture diagnostics: `<meeting>/audio/capture.log`.

## Gotchas

- Each rebuild re-signs ad hoc, so macOS may ask for Microphone and System Audio Recording permission again. Only the user can click those dialogs: tell them to, and wait.
- Recording needs real audio and a person in the loop. Ask the user to run a short Start → Stop test meeting rather than trying to drive one yourself. Then inspect the new folder in `recordings/` with the `debug-meeting` skill.
- Script-only change (`scripts/`)? Replay a meeting by hand (`debug-meeting` skill) instead of rebuilding. Rebuild only to test the app↔script wiring.

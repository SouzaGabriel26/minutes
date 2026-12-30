# Minutes

A lightweight, local meeting recorder for macOS, inspired by Granola
([how Granola works](docs/granola-research.md)).

It records your meeting in two channels and lets you take timestamped notes
while you talk. When you're ready, it transcribes everything **on your
Mac**. When you ask for it, Claude writes a summary that focuses on the
topics you noted. After that, you can [ask questions about your meetings](#6-ask-your-meetings), and
the answers cite the meeting and the moment they come from.

Requires macOS 14.4+ on Apple Silicon.

> **Recording people may require their consent.** Read [Responsible use](#responsible-use)
> before you record a meeting.

## How it works

```
 During the meeting                     When you click Transcribe (local)                   When you click Summarize
 ──────────────────                     ─────────────────────────────────                   ────────────────────────
 Microphone ──► audio/me.<ms>.wav   ─┬─► echo removal ──────────┐
                                     │                          ├─► Silero VAD ─► speech clips ─► whisper.cpp ─► merge ────► transcript.md ─┐
 System audio ─► audio/them.<ms>.wav ─┼─────(reference)──────────┘                                                  ▲                       ├─► claude -p ─► summary.md
                                     └─► voice separation (speech) ─────────────────────────────────────────────────┘                       │
 Notes window ─► notes.md  ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 1. Recording (Swift app)

- **You**: `MicRecorder` records the microphone with `AVAudioEngine`.
- **Everyone else ("Them")**: `SystemAudioRecorder` captures everything the Mac plays through a
  **Core Audio process tap** (macOS 14.2+), the same mechanism Granola uses. No bot joins the
  call, and there's no screen recording.
- Splitting your voice and theirs into two files is what tells you apart from the others. The voices
  on the other side are told apart later, from the audio (see Transcription).
- `CompactAudioWriter` converts both channels to **16 kHz mono 16-bit WAV** as they're recorded
  (about 115 MB/hour each), so nothing big piles up on disk.
- **5-minute files**: each channel is split into files of about 5 minutes, cut at a pause so words
  aren't split (after 30 s without one, it cuts anyway). The next file starts exactly where the last
  one ended. A crash only affects the file that was open, and its audio is recovered (see below).
  Every processing step holds one file in memory at a time, however long the meeting.
- **Device changes**: when the input or output device changes, or its sample rate changes (Bluetooth
  headsets drop to 16 kHz "call mode" when a call starts), a new segment file starts. Its name holds
  its offset from the meeting start in milliseconds (`them.95000.wav`). The system-audio recorder
  also checks the delivered sample rate against the wall clock and corrects it if they disagree.
- During the call the app only writes audio to disk, unless you turn on
  [transcribing during the meeting](#transcribing-during-the-meeting-off-by-default). Capture details
  go to `audio/capture.log`.
- **Stop only stops.** Nothing more is processed until you ask, so you can stop mid-meeting and keep the
  Mac free until it's a good moment.

### 2. Notes

A single text field. Each note you add gets the elapsed time (`[00:12:40] pricing objection`)
and is saved to `notes.md` right away.

### 3. Transcription (`minutes transcribe`, when you click Transcribe)

The app runs `minutes transcribe` from its own copy of `backend/` (paths below are under
`backend/src/minutes/`). Transcriptions run one at a time, in a queue: Whisper keeps the GPU busy, so a second one would
only compete for it. While a meeting is recording, queued transcriptions wait until you press Stop.

0. **Crash recovery** (`audio_prep/repair.py`): a file the app never closed (crash, power loss) still holds
   its audio, but its header says it's empty. The job fixes the header. A file cut inside its
   header has no audio to recover and is set aside as `.wav.broken`.
1. **Echo removal** (`audio_prep/echo.py`): without headphones, the mic also hears the other people through the
   speakers. The "Them" channel is exactly what the speakers played, so it's a perfect reference for
   an acoustic echo canceller ([speexdsp](https://speex.org/)). The job estimates the
   speaker→mic delay, then cancels the echo and suppresses what's left of it. It keeps the result only
   if the canceller removed real echo, so headset recordings pass through. Your own voice comes through
   at about the same level. It works one mic file at a time, reading only the matching stretch of
   system audio, and warms the canceller up on the end of the previous file. The originals are kept
   in `audio/original/`.
2. Speech to text (`transcription/`) runs **Silero VAD** (`whisper-vad-speech-segments`) to find where people speak.
3. Nearby speech is grouped into clips of up to 28 s and sliced out of the WAV.
4. The language is detected once per channel, from about 30 s of its longest clips across all its
   files, unless you chose one.
5. `whisper-cli` (large-v3-turbo, Metal) transcribes the clips of every file in one run per language
   (per 400 clips), so the model isn't reloaded for each file. Each result is shifted back to meeting
   time, so timestamps stay exact even across long silences.
6. **Voice separation** (`voices/`): the system audio mixes everyone on the other side. For each
   5-minute file with sound in it, [`speech`](https://soniqo.audio) (pyannote Community-1 on Core ML)
   finds who speaks when, and turns each voice into a voice embedding. Embeddings are compared across
   files, so the same person keeps the same number for the whole meeting. When `meta.json` lists the
   attendees, the other side should not have more voices than attendees minus you: the closest voices
   are merged until it fits, since the usual fault is one person split in two. Voices that sound like
   different people stay apart all the same, each with 20 seconds of speech or more, because the list
   may miss somebody who joined late. It runs while
   Whisper does (`voices/ahead.py`), one file and one 30-second voice sample at a time, since a sample
   takes about 1 GB for a second: with Whisper, the job peaks at about 2.3 GB, GPU memory included
   (12-minute meeting). Results go to `audio/speakers/` and are reused if the
   job is cancelled and started again. Without `speech` installed, this step is skipped.
7. **Voice check** (`voices/check.py`): the diarizer sometimes gives a clean line, one person speaking
   for a few seconds, to somebody else. When there are two or more voices, each Whisper line of half a
   second or more gets its own voice embedding and is compared with the average of each voice's lines;
   a line that sounds clearly more like another voice moves to it. It runs `speech embed-speaker` once
   per line, three at a time, and the embeddings are cached with the rest of the voice separation.
8. The merge (`transcription/merge.py`) puts both channels on one timeline. It drops Whisper repetition loops and "You" lines
   that echo what the other side said at the same moment (your mic hearing your speakers). Each line
   from the system audio goes to the voice that speaks most during it: **Them (Speaker 1)**,
   **Them (Speaker 2)**…, numbered in order of appearance, or just **Them** when only one voice was
   found. Consecutive lines from the same speaker are joined.

It runs at low priority. On an M2, a 12-minute test meeting with four remote voices took 165 seconds,
nearly all of it Whisper, against 200 when the voices were separated after it and the voice check ran
one line at a time (2026-12-29, two interleaved runs each, same transcript). The job logs how long
each step took.

No audio leaves your Mac. `speech` checks its models against the Hugging Face Hub each time it
starts, even with them downloaded, and a long meeting starts it hundreds of times, more than the Hub
allows (500 requests in 5 minutes). So it runs against a small local mirror
(`adapters/hub_mirror.py`), which asks the Hub for each model's file list once per transcription and
saves it in `~/Library/Caches/Minutes/hub-listings`. When the Hub refuses or there is no network,
the saved list is used, and with the models downloaded voice separation still runs. With nothing
saved yet (the first transcription after installing), the job checks in at most 3 seconds that the Hub
answers; offline it skips voice separation, and the transcript keeps a single "Them".

The attendee count caps only the linking of voices across files: passing it to `speech` as
`--max-speakers` made it merge different people inside a file (speaker accuracy 71% against 86% with
the linking cap alone, on the multi-person fixtures). The transcription eval warns next to a run
whose voice separation stopped or skipped files, since their lines score as a single "Them", and
next to one whose voice check did, since those lines keep the diarizer's voice.

Voice separation tested at 9–12% diarization error on a 5-minute synthetic four-person meeting in
Portuguese (clean and call-quality audio) and 16% on a 30-minute one, and found both people on the
other side of a real 30-minute call.
It can split one person in two, merge two similar voices, or count a shared video as a person. The
numbers are not names, and meetings transcribed before this step keep their "Me"/"Them" labels.

#### Measuring transcription quality (`minutes eval transcription`)

Scores `minutes transcribe`'s pipeline on the rendered fixtures (`minutes fixtures render`), on a Mac
with the models from `setup.sh`:

```bash
uv run --directory backend minutes eval transcription
```

1. Each fixture, in both variants (`headset`, and `speakers` where the mic also hears the other
   side), is copied to `fixtures/rendered/eval/` and transcribed with `MINUTES_KEEP_AUDIO=1`, three
   times (`--runs`).
2. **WER** (word error rate) is counted per channel (`You` = mic, `Them` = system audio) and for
   both, after ignoring case, accents and punctuation. Numbers are not spelled out.
3. **Speaker accuracy**: each script turn takes the label of the transcript line holding its
   words, and each remote participant is matched to one `Them (Speaker N)` label. **Side
   accuracy** only asks whether the turn landed on You or Them. A turn missing from the
   transcript counts as wrong.
   **Word speaker accuracy** is the same question asked per word: of the remote words the transcript
   got right, the share under the right person. It does not depend on where lines break, so it tells
   a real gain from one that only moved line breaks. Without the voice check it is 90.6% on
   headset, with it 97.4%.
   Each wrong turn also gets one cause, printed as a share of all turns: `missing_turn` (no line
   holds its words), `wrong_side` (You vs Them), `shared_line` (its line also holds another
   person's words), `split_voice` (an extra label no participant was mapped to) and
   `merged_voices` (the label of another participant).
4. Aggregates add up the counts of their fixtures. The spread between runs is the noise: a later
   run is flagged, and exits 1, only when a number gets worse by more than that spread (at least
   0.5 points of WER, 2 points of accuracy, and 25% of the time but no less than 2 s or 0.02
   time/audio). `--save` writes the baseline.
5. **Ablation:** `--without echo`, `--without vad` (Whisper hears fixed 28 s windows of the whole
   file), `--without voices` (one "Them") or `--without voice-check` (labels as the diarizer gave
   them) turns a step off, to see what it is worth. The table
   compares the run with the baseline as usual, but a worse number is the result, not a failure;
   the run goes to `fixtures/rendered/eval/transcription-without-<steps>.json`.
6. **Attendee list:** the fixtures give the pipeline the exact list, which real meetings often do not
   have. `--attendees one-short` (the last one missing, as when somebody joins late), `one-extra` or
   `none` measures the voices with a wrong one. Like an ablation, it is reported, not gated.

Baseline (`evals/baselines/transcription.json`, 2026-12-22, `minutes transcribe` with the
fixtures' attendees, Apple M2,
`ggml-large-v3-turbo-q5_0`, 10 fixtures × 2 variants × 1 run):

| | WER | WER You | WER Them | Speaker | Speaker, per word | Side | Time / audio |
|---|---|---|---|---|---|---|---|
| headset | 10.2% | 6.6% | 11.8% | 91% | 97% | 97% | 0.84 |
| speakers | 11.1% | 9.5% | 11.8% | 90% | 97% | 96% | 0.79 |
| all | 10.7% | 8.1% | 11.8% | 90% | 97% | 96% | 0.81 |

The six first fixtures alone scored 6.8% WER, 86% speaker and 99% side accuracy (2026-12-15);
the four harder ones added in PRD 4 (#94) account for the difference, overlap-en most of all.
The time of this baseline is not typical: the Mac was busy, and the recorded run made right after it
measured 0.42. The recorded runs before the voice check measured 0.30 to 0.33, so the check costs
roughly 0.1 of the audio's length. A time regression is judged against the busy run's time, so it
has to be large to show.

| Fixture | WER headset | WER speakers | Speaker headset | Speaker speakers |
|---|---|---|---|---|
| crosstalk-pt | 13.6% | 14.0% | 86% | 86% |
| daily-en | 1.1% | 1.1% | 100% | 100% |
| group-en | 3.6% | 8.1% | 97% | 97% |
| interview-pt | 5.5% | 5.3% | 100% | 100% |
| one-on-one-en | 6.3% | 6.3% | 94% | 94% |
| one-on-one-pt | 5.4% | 9.0% | 100% | 97% |
| long-pt | 8.1% | 8.2% | 98% | 97% |
| names-pt | 5.9% | 6.3% | 95% | 95% |
| noisy-call-en | 10.5% | 10.5% | 90% | 90% |
| overlap-en | 48.4% | 47.6% | 46% | 46% |

- overlap-en, where 32 of 52 turns overlap and two remote voices often speak at once, is the
  hardest case by far: 48% WER (62% on the system audio) and 46% speaker accuracy, with 15% of
  its turns lost and 31% on a line shared with another person. The degraded call line of
  noisy-call-en costs less (10.5%), and the long meeting and the ambiguous names transcribe like
  the six first fixtures.
- Runs score the same (three in the 2026-12-17 baseline, and the recorded run after this
  one): only the time moves, so quality changes are measured against the minimum tolerances.
- People talking over each other cost the most: crosstalk-pt doubles the WER, 16.7% on the
  system audio, where the overlapping voices share one channel. Part of that is word order: when
  Whisper splits one voice's turn around another's, the moved words count as errors.
- Echo hurts the mic, not the other side: with speakers, `You` goes from 6.6% to 9.5% WER,
  mostly in group-en (3% to 21%) and one-on-one-pt (6% to 13%), while `Them` stays at 11.8%.
- Turns almost always land on the right side (96%), and 90% on the right remote voice
  (84% before the voice check; on six fixtures, 74% before Phase 3 capped the voices at the attendees
  and 86% after). No voice is split in two any more. What is left is mostly a line that holds two
  people's words (`shared_line`, 6% of turns, 11% of crosstalk-pt's and 31% of overlap-en's).

Known limits: `say` voices are cleaner and more regular than people on a call, so real meetings
will score worse. Ten fixtures are still a small sample. Side accuracy is not purely echo: a lost turn,
or a line of the other side matched by shared words, also counts, so even headset fixtures stay
below 100%. Times depend on the machine; the comparison
warns when the baseline came from another machine or model.

#### How the port was checked

`minutes transcribe` replaced `scripts/transcribe.sh` and its Python scripts (#21). Before the
switch, unit tests ran the scripts next to their ports on the same input (a fake whisper.cpp, a
fake `speech`, 40 random meetings for the merge) and required identical files and log lines, and
`minutes eval audio-prep` required the same echo decisions and audio on every rendered fixture.
The first baseline (2026-12-11) was measured on the scripts. The first full run of the port
(2026-12-14) stayed within its tolerance everywhere and scored better on two headset fixtures
(daily-en WER 2.2% to 1.1% and speakers 77% to 81%, group-en WER 5.0% to 3.6%); the cause was not
isolated (the fixtures were rendered again for that run, and the speakers variant did not change). That run is the baseline above. One
deliberate difference: a missing Whisper model is named with its path. A SIGTERM at any step leaves
the folder ready for a second run, which a test checks at each step from echo removal on.


#### Transcribing during the meeting (off by default)

With *Transcribe during the meeting* on in Settings, the app runs `minutes transcribe-ahead`
(`transcription/ahead.py`) soon after each 5-minute file is finished (a mic file waits for
the system audio that played during it), and Transcribe then has only the last
files and the merge to do. The transcript is the same either way: `minutes transcribe` still makes every
decision from the whole meeting, and does again what the early run got wrong (the language, mostly).

The call comes first (`EarlyTranscriber.swift`):

- One file at a time, about a minute of work, then a rest at least as long. The voices wait for Whisper
  instead of running next to it, which takes less memory.
- Before each file the app waits while macOS reports memory pressure, the Mac is warm or Low Power Mode is on.
- A file that takes over two minutes, critical memory pressure or a throttling Mac stops it for the rest of
  the meeting. So does any error. What was not done is left for Transcribe.
- Turning the setting off, or Stop, ends the file being transcribed at once.
- A file still being recorded is never touched. A finished mic file with speaker echo is replaced by its
  cleaned version, with the recording kept in `audio/original/`, as Transcribe does.

On an M2 with 16 GB, the 12-minute test meeting took 55 seconds from Stop to the transcript, against 140
without it. Each file took 32 to 59 seconds and up to 0.9 GB during the recording (2026-12-30, one run each,
on battery). It has not been measured next to a real video call.

The meeting's `process.log` has the time each one started and ended, to compare with a moment the call
stuttered.

### 4. Summary (`minutes summarize`, when you click **Summarize**)

`notes.md` + `transcript.md` are sent to `claude -p` (Claude Code's non-interactive mode) with
the instructions in `scripts/summary-prompt.md` as the system prompt. Claude prioritizes your
notes. For each one, it looks at what was said around its timestamp. What was decided or left open
is written into the topic it belongs to, and the summary ends with the action items, in the
language of the meeting.

Claude answers with JSON (`summary.json`): who each `Them (Speaker N)` label is (a name only when
the transcript or one of your notes shows it, with that line, else a role such as "design"), a TL;DR, one highlight per
note, other topics and action items, each item with the time of a transcript line and a quote
copied from it. An action item's owner is written as that name, or as the label with its role. Code checks every
quote against the transcript. Items whose quote is not found are sent back to Claude once, and
dropped if the second answer still cannot quote them, so the summary cannot list something nobody
said. `summary.md` is rendered from the JSON.

**Speaker names.** When `meta.json` lists the attendees, the summary gets them (and the names you
already gave) before the notes, and says how sure it is of each name (`high`, `medium`, `low`).
Code turns that into a score (`summary/names.py`): an attendee's name scores higher, a name nobody
on the list has scores lower, and a meeting with one remote attendee and one remote voice needs no
guess at all. Names scoring at least 0.75 are shown; the rest stay `Speaker N` for you to confirm.
The result goes to `speakers.json`; `transcript.md` keeps its labels, and a name you give always wins.
In the app, **Add who took part** under the meeting's title fills the attendee list, the transcript
shows names in place of `Them (Speaker N)`, a slim bar lists the voices still without a name, and
clicking a voice's label lets you pick an attendee, accept the summary's guess or type a name.

`claude -p` runs with the account you're already logged into in Claude Code, with no tools and
outside the meeting folder. Only text goes to Claude, never audio. The job reads the meeting
through the meeting-folder repository, writes `summary.json` and `summary.md` atomically, and
logs each call's model, tokens, cost and latency, and how many quotes were found, to `process.log`.

**Ready for questions.** With the summary saved, the same job makes the meeting searchable
(see [Ask your meetings](#6-ask-your-meetings)):

1. A small Claude call reads the title, the attendees and the summary and says what type of meeting it was ("planning", "1:1"). It
   sees the types your other meetings have and reuses one, or makes a new one when none fits. The type
   goes to `type.json`, and summarizing again keeps it. You can change it in the app, next to who took
   part, and rename or merge types in Settings.
2. The search index is brought up to date, on the Mac.

If this part fails, the summary stays and the app says what went wrong. **⋯ → Prepare for Questions**
(`minutes enrich <folder>`) tries it again without paying for another summary. When meetings you
summarized before have no type, or there is no index yet, the app offers to prepare them all at once
(`minutes prepare <recordings>`): one short Claude call for each meeting without a type, then the index.

#### Measuring summary quality (`minutes eval summary`)

Scores `minutes summarize`'s summary against the action items of the fixture meetings
(`fixtures/meetings/*/script.json`, each item anchored to a verbatim quote). The scripts also hold
ground-truth decisions, which are not scored: the summary has no Decisions section, and questions
such as "what was decided?" are left to a later chat over the meeting.

```bash
uv run --directory backend minutes eval summary
```

1. For each fixture, an ideal `transcript.md` and `notes.md` are built from the script (the
   pipeline's `You` / `Them (Speaker N)` labels, times estimated from word counts), so the
   numbers measure the summary alone. `--transcripts fixtures/rendered/eval/headset` reads
   the real transcripts that `minutes eval transcription` leaves there instead (relative paths
   are read from the repo root).
2. The summarizer of `minutes summarize` writes each summary, `--repeats k` times (default 1).
3. An LLM judge (`claude -p`, your Claude Code login, no API key), on the first repeat only,
   lists every bullet of the summary's Action items section and names the ground-truth items each one states. An action
   item matches only with the right owner; due dates are ignored.
4. Code counts **recall** = ground-truth items found / ground-truth items, and
   **precision** = bullets that match an item / bullets. The aggregate sums the counts over all
   fixtures (micro average).
5. For a structured summary, code also matches each action item to the ground truth **by quote**
   (a match needs 4 words in a row in common, or the whole of a shorter quote), once with owners
   ignored and once **with the owner** (`+ owner`): the owner as summary.md shows it (a label
   the summary named reads as that name) must name the item's person by full name or by a first name no one else in the meeting has, or
   be "Me" for the user. Both print under the judge's line, with the number of items that failed
   the quote check. A ground-truth item found by quote but never with its owner is listed as
   "found by quote, wrong owner", usually a task given to the wrong or an unnamed person.
6. **The gate** (PRD 4) is the match by quote and owner, the only metric the command fails on:
   it is deterministic, so its run-to-run spread is the summarizer's alone. The mean precision
   and recall over the k repeats are compared with the baseline's mean; a drop fails (exit 1)
   only beyond the tolerance, which is the baseline's own spread over its repeats and never
   below one item (1 / ground-truth items for recall, 1 / summary items for precision). The
   judge's numbers are reported, not gated. A run of a subset of the fixtures, or against a
   baseline saved before the gate (no `quote_repeats`), is not gated.

`--save` writes the run as `evals/baselines/summary.json` (`summary.<folder>.json` with
`--transcripts`; committed, with the items missed and the extra bullets per fixture, each
repeat's match by quote and owner in `quote_repeats`, and the judge's and summarizer's models),
even when it is worse: re-baselining after a deliberate change is what it is for, with a Decision
Log entry. Save a baseline with several repeats (e.g. `--repeats 5`) so its spread is measured;
a check can run fewer (CI runs 2, to keep the API spend low). Every run prints each number's
change since the baseline file. The summaries of the first repeat go to the gitignored
`evals/runs/summary/`.

```bash
uv run --directory backend minutes eval summary --repeats 5 --save   # a new baseline, on purpose
uv run --directory backend minutes eval summary --repeats 2          # the gate
uv run --directory backend minutes eval summary --repeats 2 --without correction   # ablation
```

**Name confidence:** `minutes eval`'s report ends with how well the speaker-name scores predict a
right name, per transcript source: the Brier score (0 is perfect, 0.25 a coin flip), names and
right names per score range, and the name accuracy and precision if names were shown from each of
several thresholds, the current `SHOW_NAME` marked. It is what the threshold and the score's
weights (`summary/names.py`) are chosen from.

**Ablation:** `--without correction` (one call, no second call to fix quotes that failed the
check) or `--without notes` (the transcript alone, no `notes.md`) turns a summary step off to see
what it is worth. The run is compared with the baseline as usual, but a drop is the result, not a
failure, and `--save` refuses it.

Known limits: the summary and the judge are both LLM calls, so two runs differ a little; the
gate measures that noise with the repeats, the judge's line does not. Action items written outside their
section do not count. The judge can be wrong on paraphrases; the bullets it rejected are in the
baseline file for a person to check. Ten fixtures (56 action items) are still a small sample,
so one item moves a fixture's numbers a lot. Two bullets that state the same item
both count as matched, so repetition does not lower precision. `minutes summarize` uses Claude Code's
default model; baselines saved from PRD 4 record it (`summary_model`), so a change of default can
be told apart from a change in quality.

Baseline on ideal transcripts (`evals/baselines/summary.json`, 2026-12-17, summary and judge
`claude-opus-5-5`, 10 fixtures, 5 repeats):

| | Precision | Recall | Found | Summary bullets |
|---|---|---|---|---|
| Action items (judge, first repeat) | 0.95 | 1.00 | 56 / 56 | 59 (3 extra) |
| Action items, by quote and owner (mean of 5) | 0.85 | 0.91 | | |

The judge finds every action item; the quote match is lower because it needs 4 words in a row
of the script's quote and the right owner, and a paraphrased quote counts as both missed and
extra (one-on-one-pt's proposal document). On the six first fixtures (2026-12-11) the summary
found every item and listed nothing else. The first run of this format scored
0.93 precision: both extra bullets were commitments said in the first person that the ground
truth left out (Luis doing the export after the Northwind fix, and the go-live date in
one-on-one-en), so they were added to the dataset. With a perfect score on ideal transcripts,
this eval now mainly guards against regressions; the harder test is real transcripts.

Baseline on real transcripts (`evals/baselines/summary.headset.json`, 2026-12-22, summary and
judge `claude-opus-5-5`, the headset transcripts of the transcription baseline above, 10 fixtures,
5 repeats):

| | Precision | Recall | Found | Summary bullets |
|---|---|---|---|---|
| Action items (judge, first repeat) | 0.96 | 0.96 | 54 / 56 | 56 |
| Action items, by quote and owner (mean of 5) | 0.90 | 0.89 | | |
| Speaker names | accuracy 0.97 | precision 1.00 | 28 / 29 labels | 28 shown |

Before the voice check (2026-12-17) this was 0.88 / 0.89 (50 / 56) by the judge and 0.80 / 0.81 by
quote and owner. Both misses left are in overlap-en, where the lines that state them were lost or
garbled under other voices.

On the six first fixtures (2026-12-15) this was 0.93 / 0.93 (26 / 28) with names at 0.93 / 1.00
(13 / 14 labels). Before Phase 3 this was 0.89 (25 / 28, 2026-12-14). Both misses were then the same fault: the
summary found the task but gave it to the wrong person, because voice separation put the line
under another person's label (crosstalk-pt, where two voices share the line) or under a label it
could not name (group-en). Each one counts as a missed item and an extra bullet. Every task was
found by quote, so on those fixtures the gap came from speaker attribution, not from word errors
or from the summary.

```bash
uv run --directory backend minutes eval transcription
uv run --directory backend minutes eval summary --transcripts fixtures/rendered/eval/headset
```

Phase 2, step A (the structured summary with quotes, 2026-12-15, one run each, `--no-save`):

| | Judge, ideal | Judge, real (headset) | By quote, ideal | By quote, real |
|---|---|---|---|---|
| Action items (precision = recall) | 1.00 (28 / 28) | 0.89 (25 / 28) | 0.96 (27 / 28) | 0.89 (25 / 28) |

Every quote was found on the first attempt, and the quote check dropped nothing. The judge's
numbers equal the free-form baselines. The three misses on real transcripts are again tasks found
with the wrong owner: each was said by a person whose voice landed under another person's label
(crosstalk-pt, group-en, interview-pt), which is voice separation's work (Phase 3). The quote
match is lower than the judge where the summary quoted a different line of the same exchange than
the ground truth.

Phase 2 closed here (#23): step A is kept, steps B and C were not needed, and the real-transcript
number passed its 0.89 baseline once Phase 3 fixed most of the voice labels (0.93 above).

#### One fixture end to end (`minutes run`)

```bash
uv run --directory backend minutes run fixtures/meetings/daily-en
```

Renders the fixture if `fixtures/rendered/` has no copy yet, transcribes a copy of it in
`fixtures/rendered/run/<variant>/<id>/` with the pipeline of `minutes transcribe`, summarizes the
transcript with the summarizer of `minutes summarize`, and scores both like the evals above. It
prints the transcription numbers next to `evals/baselines/transcription.json` and the action
items next to `evals/baselines/summary.json` (made on ideal transcripts, so a gap there includes
the transcription's errors). It exits 1 when a step fails or the transcript's quality (WER,
speaker accuracy) is worse than its baseline beyond the tolerance. Time and the summary's scores
are reported, not gated, since one run varies; a failed summary still prints the transcription's
numbers. `--variant speakers` picks the echo variant, `--no-summary` skips the two `claude -p`
calls, and a bare id (`minutes run daily-en`) works too. The copy keeps its transcript, summary
and audio to inspect. An existing rendering is reused as it is: after changing a script, render it
again with `minutes fixtures render`.

End-to-end tests run the same steps with the real tools on the shortest fixture. They take
minutes and spend a summary and a judge call, so `pytest` (and `check.sh`) leave them out; run
them on a Mac set up with `setup.sh`:

```bash
uv run --directory backend pytest -m e2e
```

Each test is skipped when a tool or model it needs is missing (`say`, whisper.cpp, ffmpeg,
`speech`, the default Whisper model). Without `-m e2e`, pytest deselects them, even when the file
is named.

### 5. System health bar

The health line at the bottom of the sidebar warns about conditions that make a Mac stutter during calls, along with how to fix them. While recording, thermal or memory pressure also shows in that line and on the recording page, and the live levels redraw less under serious or critical thermal throttling:

| Check | Warns when |
|---|---|
| Thermal | Mac is warming up (`fair`), under thermal pressure (`serious`), or throttling (`critical`) |
| Memory | Memory pressure is high or critical, or more than 6 GB is in swap |
| Free disk | < 15 GB (critical < 5 GB): macOS swaps to disk, and a full disk stalls everything |
| Uptime | Not restarted in 3+ days |
| Bluetooth | The headset is in 16 kHz call mode (lower transcript quality) |
| While recording | No computer audio for 90 s, the mic is silent, or system audio is recording at the wrong speed |

### 6. Ask your meetings

Questions are asked in the app, or from the terminal. Only summarized meetings can be
searched; **Summarize** also adds the meeting to the search index.

- **`minutes index <recordings>`** splits each summarized meeting into chunks (speech, notes, summary
  topics, action items), turns each chunk into a vector with a local embedding model
  ([EmbeddingGemma 2](https://ai.google.dev/gemma/docs/embeddinggemma/model_card_2), run by
  llama.cpp's `llama-server`), and stores both in one hidden SQLite file in the recordings folder,
  `.search-index.sqlite3`. There is no Docker and no database server. Summarize already does this, and
  the app does it again when it opens and after you delete a meeting, transcribe one again, name a voice or
  change who took part. Only what changed is embedded, and deleted meetings go away. A meeting without a summary, or transcribed
  again after it, is not searchable until you summarize it.
- **`minutes search <recordings> "<question>"`** finds chunks by meaning (`--mode vector`), by exact
  words (`--mode words`, which helps with names and acronyms) or by both joined (`--mode hybrid`, the
  default), with filters by `--meeting`, `--person`, `--kind`, `--since` and `--until`.

Indexing and searching send nothing out of the Mac. `llama-server` starts when a command needs it and stops with it, listens on
`127.0.0.1` with a key made for each run, and unloads the model after 5 minutes without use (also
if the command is killed with `kill -9`, which leaves the server behind).

Measured on an M2 with 16 GB (2026-12-23), over the 43 minutes of the synthetic library:

| | |
|---|---|
| Index everything (16 meetings, 254 chunks) | 6 to 8 s, about 10 s per hour of meeting |
| Run again with nothing changed | 0.3 s |
| A question into a vector | 0.02 s; 0.8 s when the server has to start, 0.5 s when it has to load the model again |
| Memory (resident) | about 530 MB for the server, 210 MB once the model is unloaded; 57 MB for Python |
| Index file | 3.6 MB; it grows in steps, and a large one takes about 6 KB per chunk |

Those meetings are 2 to 3 minutes long, so most of their chunks are notes and summary items. An
hour-long meeting should make about 75 chunks, which puts a thousand hours near 450 MB (an estimate).

**`minutes ask <recordings> "<question>"`** answers a question, and cites the meeting and the moment
each thing comes from. `--meeting <folder>` asks inside one meeting, and then nothing else is read.

```mermaid
flowchart LR
    Q([question]) --> D[decide<br/>one claude -p call]
    D -->|tools to run| T[tools<br/>in code]
    T --> D
    D -->|enough, or no steps left| A[answer<br/>claude -p, streamed]
    A --> C[check citations]
    C --> R([answer and sources])
```

- **The agent** is a LangGraph graph (`rag/agent.py`). Each step is one `claude -p` call on your
  subscription that picks the next tools, several at once when they do not depend on each other, for at
  most 4 rounds. Then one more call writes the answer, which appears as it is written.
  A question that takes over 2 minutes ends with an error.
- **The tools** only read: list and count meetings, search passages, read what was said around one, and
  read a summary with its action items. They are our own code; Claude Code's tools are off, so
  something said in a meeting has nothing to act on. The tools also hold the scope: in a meeting's chat
  they refuse any other meeting.
- **What is refused:** general knowledge. When the meetings do not hold the answer, it says so. A
  meeting that cannot be searched yet is named, with what to do about it; counting includes it.
- **Citations** are numbers the tools gave to what they returned. One that no tool gave is removed
  before it is shown, also in the forms a model may use instead of `[3]`, such as `[3, 5]` or
  `[source 3]`.
- **What leaves the Mac:** the question, what was said before in the conversation, and what the tools found
  for it (passages, notes, summaries, meeting titles and names) go to Claude, as the transcript does when
  you summarize. LangSmith, which comes with LangGraph and can record every step in a cloud service, is
  turned off in code.

Measured on an M2 with 16 GB (2026-12-23) with 24 of the synthetic library's questions, one run each:
23 right answers, 1 partly right and none wrong, judged by hand. The instructions were then changed for
the partly right one, which came out right both times it was asked again. Asked alone, a question about the
meetings took 9 to 9.5 s to its first words and 11.5 s in all, and an off-topic one 4.7 and 5.7 s.
One limit for now: a citation points at the start of its passage, up to a minute or so before the
sentence itself.

**In the app**, type in the capsule, or in **Ask** while a meeting is recording. The conversation opens, shows each step while the agent
works, and the answer appears as it is written. The stop button ends it and the `claude` behind it. A
citation, in the text or in the list of sources, opens that meeting's transcript at the moment (or just
the meeting, when what it cites has no time, such as a summary's TL;DR), and **Ask** in the sidebar
goes back to the conversation. When the question is about a meeting without a summary, the answer has a
**Summarize** button and then **Ask Again**; for one that has a summary but is not in the search index, it
has **Prepare for Questions**. If Claude Code is missing, signed out or at its limit, the answer says so
and what to do. When no meeting is in the index yet, the answer offers the same button, which adds every
summarized meeting at once. **Home** says when older meetings are not
ready for questions, when search could not be brought up to date, and which meetings had their
transcript changed after their summary: those are out of search until you click **Summarize Again**.

**Inside a meeting**, the capsule asks only that meeting. The answer opens in a chat next to the summary,
transcript and notes, with its own question field at the bottom, and the capsule only records, or shows
the meeting's job, until you close the chat. When the window is too narrow for both, the chat covers the page and the capsule keeps
the question. The **Ask** button in the toolbar opens and closes the chat. A citation scrolls the transcript to the moment. When the answer is not there,
**Ask all your meetings** opens **Ask** with the question in the field, for you to send or change. For a meeting
without a summary, or transcribed again after it, the chat has a **Summarize** button instead. Each meeting has
one conversation, which is not listed in **Ask**.

**Long conversations** are remembered from the start. Each question goes to Claude with every message before
it, whole, until they pass about 10,000 tokens (some 60 short questions and answers, fewer with long ones).
Then, after an answer and in the background, one more `claude -p` call writes notes that stand for the older
messages, and the last three questions and answers stay whole (`rag/memory.py`). The notes keep which
meeting and minute each fact came from, so the agent looks it up again instead of trusting them. Only what
Claude reads gets shorter: the conversation on the screen stays whole. If the notes cannot be written, the
next answer tries again, and until then Claude reads the newest messages, up to about 20,000 tokens.

Under the question field, an open conversation shows how much of it goes to Claude with the next question,
out of those 10,000 tokens, and how many tokens it has used in all. The first is an estimate; the second is
what Claude Code reports, searches included.

Conversations are saved as files in `recordings/.chats/` until you delete them. The chat inside a meeting is
deleted with the meeting, but one from **Ask** keeps what it says about it. The backend writes
the files, and the app sends it only the conversation's id with each question, and the meeting's inside one.

The app gets its answers from `minutes serve <recordings>`, which it starts at the first question. It
listens on `127.0.0.1` with a token made for each run, and ends when the app quits or after 10 minutes
without a question ([docs/contracts.md](docs/contracts.md#chat)).

## Setup

```bash
./setup.sh   # whisper.cpp, llama.cpp, ffmpeg, speexdsp, speech and uv (Homebrew), Whisper models (~550 MB)
             # and the search model (~310 MB) in ~/Library/Application Support/Minutes, and speech's voice models (~100 MB) in ~/Library/Caches
./frontend/build.sh   # builds and installs ~/Applications/Minutes.app (Command Line Tools only, no Xcode)
                      # with its copy of the committed backend/ (run it on main; uv needs the network the first time)
```

On the first Start, macOS asks for **Microphone** and **System Audio Recording** permission. If the
"Them" side of the live wave stays flat while people talk, enable Minutes under System Settings → Privacy & Security
→ Screen & System Audio Recording → *System Audio Recording Only*.

The app is ad-hoc signed, so macOS may ask for permissions again after each rebuild.

## Usage

The window has a sidebar with **Home** and **Ask** at the top, then your meetings grouped by date (Today,
Yesterday, Previous 7 Days, Previous 30 Days, then by month), with a search field for titles. A mark on a
meeting shows when it is recording, waiting, being worked on, not transcribed or failed. **Home** lists the same
meetings with the start of each summary. The system health line and the Settings gear are at the bottom of
the sidebar.

At the bottom of every page floats the **capsule**, the app's main control. It records and takes your
questions; during a recording it stops it and takes notes (where a chat is open, questions); and on a meeting being transcribed or
summarized it shows the step and cancels it.

1. Press **Record** in the capsule (⌘↩). The recording page opens: give the meeting a title, say who takes part
   and choose the language (Auto / Português / English) there, at any time before you stop.
2. Watch the clock and both channels (you above the line, them below), and type notes in the capsule
   (Enter adds one, and Stop keeps the one being typed). The button at its end opens a small recorder that floats over other apps, full-screen
   ones included.
3. Press **Stop** (⌘.). The meeting is saved, marked as not transcribed, and stays open.
4. Click **Transcribe**, or **Transcribe & Summarize** to also get the summary when it's done.
   **Cancel** stops a waiting or running job; the audio stays, so you can start again later (only the
   final "Deleting audio" step, which runs once the transcript exists, can't be undone).
5. Read the **Summary**, the **Transcript** (searchable, with times and voices, and a strip that shows who
   spoke when: click it to jump there) and your **Notes**. Click **Summarize** to have Claude write the
   summary. The toolbar copies what you are reading. Its ⋯ menu re-runs either step, opens the folder or
   VS Code, copies the folder's absolute path (to point an AI agent at the meeting), and deletes the audio
   or the meeting. Right-clicking a meeting in the sidebar also opens or copies its folder.
6. Under the title, say who took part, and pick the meeting's type or make a new one. Settings renames and
   merges types.

To ask about your meetings, type in the capsule. On a meeting's page it asks only that meeting,
and the chat that opens has its own field ([Ask your meetings](#6-ask-your-meetings)).

The window behaves like any other window. Use the pin button in the toolbar to keep it above other
apps during a call. The setting is remembered. The gear at the bottom of the sidebar opens Settings
(also ⌘,). The button next to it makes the app light, dark, or the same as the Mac.

You can also start and stop without the window: from the "m" icon in the menu bar (white on red
while recording), or from the Dock icon's menu (right-click). While recording, the Dock icon shows a
*REC* badge. Closing the window doesn't quit the app or stop the recording; quitting (⌘Q) stops it
like the Stop button.

**Discreet mode** (Settings, or the Dock icon's menu) is for sharing your screen. It hides the menu bar
icon and the Dock badge, keeps the window from floating, hides the window as soon as a recording
starts, and gives the window a neutral title. Start and stop from the Dock icon's menu. Two limits:
macOS always shows its own microphone indicator, which no app can hide; and since macOS 15.4, Meet,
Zoom and Teams capture windows even when an app asks to be left out, so a window you bring back on
screen can show up in the share.

**Audio is deleted once the meeting is transcribed.** It's only needed for transcription, and the
transcript, notes and summary stay. To keep it (so you can transcribe again later), turn on
*Keep audio after transcribing* in Settings (the gear in the sidebar, Minutes → Settings, or ⌘,).

Meetings are saved in `recordings/` inside this repo (git-ignored). `frontend/build.sh` writes that path into the app.

```
recordings/2026-11-05 14h00 Launch sync/
├── notes.md        your timestamped notes
├── transcript.md   merged timeline: You, Them (Speaker 1), Them (Speaker 2)…
├── summary.md      Claude's summary (after Summarize)
├── summary.json    what summary.md is rendered from: each item with a transcript quote
├── speakers.json   the name over each Them label, with its score and whether it is shown
├── type.json       what kind of meeting it was, such as "planning" (after Summarize)
├── meta.json       title, start and end time, language, attendees
├── process.log     output of transcription/summary runs, and when each file was transcribed during the recording
└── audio/          Whisper JSON, capture.log, speakers/ (who spoke when; voice embeddings until the audio is deleted)
                    (+ 16 kHz WAVs until transcribed, and ahead.json: what was done during the recording)
```

To run the steps by hand:

```bash
# Use an absolute path. MINUTES_KEEP_AUDIO=1 keeps the audio (otherwise it's deleted after transcribing).
MINUTES_KEEP_AUDIO=1 uv run --directory backend minutes transcribe "$PWD/recordings/<meeting>" pt
uv run --directory backend minutes summarize "$PWD/recordings/<meeting>"
```

Summarize also updates `.search-index.sqlite3` in the folder that holds the meeting's folder. It has the
meetings' text, so delete it too when you try this on a copy somewhere else.

## Development

You need macOS 14.4+ on Apple Silicon, the Xcode Command Line Tools (`xcode-select --install`),
[Homebrew](https://brew.sh), and Claude Code signed in (`claude`) for the summary and the summary
eval. The backend alone (`ruff`, `pytest`) also runs on Linux with [`uv`](https://docs.astral.sh/uv/).

```bash
./setup.sh                                # tools and models (see Setup)
./check.sh                                # Swift typecheck, shell syntax, backend ruff and pytest
```

`uv` installs the Python pinned in `backend/.python-version` (3.12) and the locked dependencies
on the first `uv run`. Every backend command runs as `uv run --directory backend minutes …`;
`--help` lists them.

**Try the pipeline without recording anyone.** `fixtures/meetings/` holds ten synthetic meetings
(Portuguese and English, two to five people), each a `script.json` with its ground-truth action
items. Four of them are harder on purpose (`backend/src/minutes/fixtures/cases.py`): `noisy-call-en` renders the other
side through a bad call line (far-end noise, a telephone band with 8-bit mu-law, 2% of 20 ms
packets lost), `overlap-en` has remote voices talking over each other for up to 3 s, `long-pt` is
long enough for three audio files, and `names-pt` has two people with the same first name, a
nickname, a name said only once and absent people named. One command speaks a fixture with macOS `say`, transcribes it, summarizes it and scores
both against the committed baselines:

```bash
uv run --directory backend minutes run daily-en                 # or --no-summary to skip claude -p
uv run --directory backend minutes run daily-en --variant speakers   # mic also hears the speakers
```

The result is in `fixtures/rendered/run/<variant>/daily-en/` (`transcript.md`, `summary.md`,
`process.log`). See [One fixture end to end](#one-fixture-end-to-end-minutes-run) for what it
gates on.

**Search the synthetic library.** `fixtures/library/meetings/` holds 17 connected meetings. Index a
copy and search it (see [Ask your meetings](#6-ask-your-meetings)):

```bash
cp -R fixtures/library/meetings /tmp/library
uv run --directory backend minutes index /tmp/library
uv run --directory backend minutes search /tmp/library "when does the pilot start?" --since 2026-10-15
uv run --directory backend minutes search /tmp/library "Newark" --mode words --person Priya
uv run --directory backend minutes ask /tmp/library "When does the pilot start?" --now 2026-10-30T18:00:00-0300 -v
```

`--now` sets when the question is asked, since the library's "this week" is in October, and `-v` shows
each call's tokens and time. `ask` spends your Claude subscription.

**Measure search.** `minutes eval retrieval` asks the library's questions and looks for the passages
that answer them. It makes no LLM call and takes under a minute:

```bash
uv run --directory backend minutes eval retrieval                # what search uses today, against the baseline
uv run --directory backend minutes eval retrieval --mode vector --mode words --chunk-tokens 150 --chunk-tokens 300
uv run --directory backend minutes eval retrieval --save         # a new baseline, on purpose
```

A question has one or more facts, and a fact is found at the place of the first chunk that holds one
of its passages. The report has, by kind of question and by language, the share of facts in the
first 5, 8 (what the agent reads per search) and 10 chunks, the share found within 1,000 tokens of
reading, the mean of 1 / place (MRR), and every fact that is not in the first 10. Only the 29
questions with facts count; the others are about counting, listing or refusing. `--model
qwen3-embedding-0.6b` compares the other model, once [its
file](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF) (`Qwen3-Embedding-0.6B-Q8_0.gguf`) is
next to the other models. On its own it only reports; `minutes eval` gates it.

**Measure the chat's answers.** `minutes eval answers` asks the real chat the library's 48
questions, one at a time, and scores what it says. **It spends your Claude subscription:** about 200
calls and 860,000 tokens a round.

```bash
uv run --directory backend minutes eval answers pilot-date corvo-salary       # a few questions, by id
uv run --directory backend minutes eval answers --max-tokens 1000000          # every question once, with a limit
uv run --directory backend minutes eval answers --rounds 2 --judge-model claude-opus-5-5 --save   # a new baseline
```

A run that stops (the plan's limit, `--max-tokens`, Ctrl-C) goes on from where it was when it is
started again with the same code and models; `--restart` forgets it. `--max-tokens` limits what one
start spends, so the same command again spends up to as much again. The scores:

| Score | What it is | Checked by |
|---|---|---|
| right | answers about facts with every expected fact and nothing against them | an LLM judge, which gets the expected facts and never the meetings |
| facts | expected facts said, of all of them | the same judge |
| counts | "how many" with the exact number (the meetings cited, when it says none); "which" with the right meetings cited, and others only when it gives the right total, since it may cite one to say it does not count | code |
| refused | off-topic questions refused | code |
| not found | questions the meetings do not answer, and said so; when the meeting has no summary yet, citing it too | code |
| cit. valid | citations the model wrote that point at something a tool returned (the chat hides the others) | code |
| cit. proves | answers about facts with a citation that opens a passage proving one (for a text to write, one of the right meeting) | code |

The tools used per question (mean), and the seconds to the first words, the seconds to the end and
the tokens (medians) are reported next to them. The questions asked inside a meeting are also
answered with the whole meeting in the prompt and no search, to compare. The judge does not see the
meetings, so it cannot tell whether an extra detail is invented, only whether it goes against the
expected answer.

**Measure long conversations.** `minutes eval memory` checks whether the chat still knows how a long
conversation began. The conversation is the baseline's 48 questions and answers, so it costs nothing, and
the real Claude writes its notes, at 6,000 tokens because this conversation does not reach the chat's
10,000. Then come 10 questions that point back to its start (`fixtures/library/follow-ups.json`), each asked
with the notes and with only the last 8 messages, which is what the chat read before. **It spends your
Claude subscription:** about 520,000 tokens a round. It only reports, and starts over when it is stopped.
The answers and the notes are in `evals/runs/memory/`.

```bash
uv run --directory backend minutes eval memory --judge-model claude-opus-5-5
uv run --directory backend minutes eval memory first-three-questions   # a few questions, by id
```

**Measure a change.** The evals score every fixture and compare with
`evals/baselines/`. Run them before and after a backend change:

```bash
uv run --directory backend minutes fixtures render              # once: all fixtures, both variants
uv run --directory backend minutes eval --repeats 2             # everything, gated on evals/thresholds.toml
uv run --directory backend minutes eval --no-chat --repeats 2   # only transcription and summary
uv run --directory backend minutes eval transcription           # WER and speaker accuracy, 3 runs each
uv run --directory backend minutes eval summary --repeats 2     # action items, gated by quote and owner
uv run --directory backend minutes eval summary --repeats 2 --transcripts fixtures/rendered/eval/headset  # on the real transcripts
uv run --directory backend minutes eval retrieval               # search: right passages found, no LLM
uv run --directory backend minutes eval answers                 # the chat: about 860,000 tokens
uv run --directory backend pytest -m e2e                         # opt-in end-to-end tests (minutes)
```

Today's baselines:

| Baseline | Number |
|---|---|
| Transcription WER (10 fixtures, both variants) | 10.7% (headset 10.2%, speakers 11.1%) |
| Speaker accuracy / per word / side accuracy | 90% / 97% / 96% |
| Transcription time / audio length (Apple M2, recorded run) | 0.42 |
| Summary action items, on ideal transcripts | judge 0.95 / 1.00 (56 / 56); by quote and owner 0.85 / 0.91 |
| Summary action items, on real headset transcripts | judge 0.96 / 0.96 (54 / 56); by quote and owner 0.90 / 0.89 |
| Speaker names, on real headset transcripts | accuracy 0.97, precision 1.00 (28 / 29 labels) |
| Search, facts in the first 5 / 8 / 10 chunks (70 facts, measured on Linux) | 0.89 / 0.93 / 0.97 |
| The chat's answers (48 questions, 2 rounds, Sonnet, judged by Opus) | right 100%, counts 100%, refused 100%, not found 86%, citations valid 100% |
| The chat's cost per question (medians) | 7.5 s to the first words, 9 s in all, 14,700 tokens |

`minutes eval` runs the transcription eval, then the summary eval on ideal transcripts and on the
headset transcripts it just made, then search and the chat's answers. It checks every metric in
`evals/thresholds.toml` against its baseline (within the measured tolerance) and an absolute floor,
and writes `evals/runs/eval/report.md` (a table of metric, baseline, now, change and status, then
the failures per case) and `results.json`, prints the report, and exits 1 when a gated metric fails
or a step fails. The summary is gated on the match by quote and owner; the LLM judge and the time
are reported, not gated. It never writes a baseline: re-baseline with the parts' `--save`.
`--no-summary` skips the summary eval and `--no-chat` search and the answers; with both, nothing
calls `claude -p`.

**The gate in CI** (`.github/workflows/evals.yml`) runs on every pull request into
`main`, on one into another branch with the `eval` label (from its next push: adding the label starts
no run), and by hand (Actions > Evals > Run workflow, on any branch). CI runs no eval: Whisper on a
GitHub runner is more than 20x slower than on a Mac, and the `claude -p` of the summary and of the
chat runs on your Claude subscription, with no API key and no secret in the repository. So the evals
run on a Mac with `minutes eval --record`, and CI only checks the committed result, in seconds and
for free. For each eval whose critical files the pull request changed (`minutes eval affected`, with
the critical paths of each eval in `backend/src/minutes/evals/critical.py`; a transcription change
counts for the summary too, which reads its transcripts), `minutes eval check-recorded --eval
transcription|summary|retrieval|answers` passes only if `evals/results/latest.json` holds a passing
run of that eval on those files as they are now (it compares a fingerprint of their content). To
make one, on a Mac with the changes committed:

```bash
export ANTHROPIC_MODEL=claude-opus-5-5   # the model the summary baselines were saved with
uv run --directory backend minutes eval --record --repeats 2 --judge-model claude-opus-5-5
git add evals/results/latest.json evals/transcripts && git commit -m "chore: record the eval run"
```

`--record` runs every eval in full: about an hour for the transcription, 2 summaries per fixture and
source, and a round of the chat. To record only what a change needs, add `--no-chat`, or
`--no-transcription --no-summary` for a change to search or the chat: the evals left out keep the
result they had. It records a verdict per eval, and refuses a run it could not vouch for: critical
files not committed or changed during the run, renderings that are not the committed fixtures, or a
non-default `--rendered`, `--thresholds` or `--report-dir`. Save summary baselines with the same
`ANTHROPIC_MODEL`, since the gate reads another model as a quality change. It also keeps the headset
transcripts it made in `evals/transcripts/`: `minutes eval --no-transcription` summarizes those
instead of transcribing, a quicker local loop while working on the summary (that summary cannot be
recorded). The git history of `latest.json` is the eval history: `minutes eval history` shows the
gated metrics of the last recorded runs, one column per run.

Details and known limits are under [Measuring transcription quality](#measuring-transcription-quality-minutes-eval-transcription)
and [Measuring summary quality](#measuring-summary-quality-minutes-eval-summary).

**Try a change in the app.** The app runs a copy of the committed `backend/` and
`scripts/summary-prompt.md`, made by `frontend/build.sh`. Commit first, then build:

```bash
./frontend/build.sh                          # on main
MINUTES_ALLOW_BRANCH=1 ./frontend/build.sh   # a branch, on purpose
```

`recordings/` holds real meetings. To replay one by hand, work on a copy and set
`MINUTES_KEEP_AUDIO=1` (see the end of [Usage](#usage)), or transcribing deletes its audio.

How to commit and open a pull request: [CONTRIBUTING.md](CONTRIBUTING.md) and
[docs/workflow.md](docs/workflow.md).

## Tips

- Your Mac's state matters more than the app. Keep 20+ GB free and restart every few days.
- **Any audio setup works.** With a Bluetooth headset, the 16 kHz "call mode" costs nothing for
  transcription, because Whisper works at 16 kHz anyway. With speakers and no headphones, echo removal
  takes the other people out of your mic channel.
- For a faster but less accurate model, set `MINUTES_WHISPER_MODEL=/path/to/ggml-*.bin`.

## Responsible use

Minutes records the audio of conversations, so how you use it is regulated by the law where you
and the other participants are.

- **Get consent.** Many jurisdictions require every participant to agree before a conversation is
  recorded, and some make recording without it a crime. Workplaces and meeting organizers often
  have their own rules too. Tell people you are recording, and don't record when they object.
- **You are responsible for complying with the law** that applies to you, including recording,
  privacy and data protection laws. The maintainers can't tell you whether a recording is legal.
- **Handle recordings with care.** Audio, transcripts, notes, summaries and chats are stored unencrypted
  in `recordings/` on your Mac. Transcription runs on your Mac (the voice-separation tool, `speech`,
  contacts the network when it starts, but the audio stays local), while **Summarize** sends the
  transcript and your notes to Claude through the `claude` CLI, under that service's terms. For a
  meeting that has no type yet, the end of **Summarize**, and **Prepare for Questions** when you run it,
  also send its title, attendee names and summary, to find what type of meeting it was. **Asking a
  question** sends it the same way, with what was found for it: passages, notes, summaries, titles and names.
- **No warranty.** Minutes is provided "as is", without warranty of any kind, as stated in the
  [license](LICENSE). Transcripts and summaries can be wrong or incomplete: check them before you
  rely on them.
- **Not affiliated.** Minutes is an independent project. It is not affiliated with, endorsed by or
  sponsored by Granola, Anthropic, Apple or any other company. Product names are trademarks of
  their owners.

This section is general information, not legal advice.

## Project layout

```
 Minutes.app (Swift, frontend/)                        minutes CLI (Python 3.12, backend/)
 ──────────────────────────────                        ───────────────────────────────────
 MicRecorder, SystemAudioRecorder ─► audio/*.wav
 Notes window ─────────────────────► notes.md
 MeetingStore job queue ── one process per job ──────► minutes transcribe <folder> [language]
                        ◄─ STATUS lines, exit code ──    audio_prep ─► transcription ─► voices ─► merge
                        ── Cancel: SIGTERM ──────────►  minutes summarize <folder>
                                                          summary ─► LLMProvider (claude -p)
                                                          meeting type, search index
 EarlyTranscriber ── a file finished (off by default) ►  minutes transcribe-ahead <folder> [language]
 SearchUpdater ── after a change ────────────────────►  minutes index | prepare <recordings>
 ChatServer ── a question, over local HTTP ──────────►  minutes serve <recordings>
             ◄─ steps, answer and sources ──────────     agent ─► search index, LLMProvider
 Sidebar, tabs ◄── reads ── recordings/<meeting>/ ◄─── MeetingRepository (the meeting folder)

 Every external tool sits behind a port (backend/src/minutes/ports/) with one adapter
 (adapters/): whisper.cpp, speech, speexdsp, ffmpeg, claude -p, llama-server, macOS say, the
 meeting folder.
 Fixtures and evals (minutes run, minutes eval) drive the same pipeline through those ports.
```

The formats and the job protocol between the two sides are in [docs/contracts.md](docs/contracts.md).

| Path | Purpose |
|---|---|
| `frontend/Sources/MinutesApp.swift` | Window, page navigation, settings |
| `frontend/Sources/Sidebar.swift` | The meetings list, and how the Mac is doing |
| `frontend/Sources/HomeView.swift` | The first page: every meeting with the start of its summary |
| `frontend/Sources/CapsuleBar.swift` | The control over every page: record, ask, notes, job progress |
| `frontend/Sources/MiniRecorder.swift` | The small recorder that floats over other apps |
| `frontend/Sources/StatusItems.swift`, `BrandMark.swift` | Menu bar icon, Dock menu and badge, discreet mode; the mark |
| `frontend/Sources/Theme.swift`, `Components.swift` | The design system ([docs/design-system.md](docs/design-system.md)): colors, type, motion, buttons and small pieces |
| `frontend/Sources/LiveWave.swift`, `VoiceStrip.swift` | The live levels, and who spoke when in a saved meeting |
| `frontend/Sources/JobProgress.swift` | A job's STATUS lines as steps |
| `frontend/Sources/RecorderView.swift` | The meeting being recorded: title, language, sources, notes |
| `frontend/Sources/MeetingDetailView.swift`, `SummaryView.swift`, `Transcript.swift` | Summary, transcript and notes tabs, meeting actions |
| `frontend/Sources/MarkdownView.swift` | Renders the Markdown summary and notes |
| `frontend/Sources/MeetingSession.swift` | The meeting being recorded, notes, capture checks |
| `frontend/Sources/EarlyTranscriber.swift` | Transcribes finished files during the recording, when the Mac has room (off by default) |
| `frontend/Sources/MeetingStore.swift` | Saved meetings, the transcription queue and the summarize jobs |
| `frontend/Sources/SearchUpdater.swift` | Updates the search index after a change in the app, and gets older meetings ready for questions |
| `frontend/Sources/ChatView.swift` | The list of chats, a conversation with its citations |
| `frontend/Sources/MeetingChatView.swift` | The chat next to a meeting, and its question field |
| `frontend/Sources/ChatStore.swift`, `frontend/Sources/Conversation.swift` | The conversations, read from their files, and the answers being written; their data and the lines of the stream |
| `frontend/Sources/ChatServer.swift` | Starts `minutes serve` and reads its answers |
| `frontend/Sources/Backend.swift` | Starts and stops the pinned backend's commands |
| `frontend/Sources/MicRecorder.swift` | Microphone capture |
| `frontend/Sources/SystemAudioRecorder.swift` | System audio via Core Audio process tap |
| `frontend/Sources/AudioWriter.swift` | 16 kHz conversion, 5-minute files and live levels |
| `frontend/Sources/SystemHealth.swift` | Thermal, memory, disk, uptime and Bluetooth checks |
| `frontend/build.sh`, `frontend/Info.plist` | Builds and installs the app with its pinned copy of the committed `backend/` (in `~/Library/Application Support/Minutes/pipeline/`); the bundle's base `Info.plist` |
| `frontend/tools/make-icon.swift`, `frontend/Resources/AppIcon.icns` | Draws the app icon (`cd frontend && swift tools/make-icon.swift`) and the result |
| `check.sh` | Fast checks: Swift typecheck (app and icon generator), shell syntax, backend `ruff` and `pytest` |
| `backend/` | Python 3.12 backend package (`uv`, Typer `minutes` CLI, `pytest`, `ruff`); `domain/` types and `formats/` codecs for today's meeting files, `ports/` interfaces and their `adapters/` (meeting folders, `claude -p`, macOS `say`) |
| `backend/src/minutes/fixtures/`, `fixtures/meetings/*/script.json`, `fixtures/library/` | Synthetic meeting scripts with ground-truth decisions and action items (`minutes fixtures generate`, `minutes fixtures check`), rendered to audio by `minutes fixtures render` into the gitignored `fixtures/rendered/`; the question dataset for Phase 5's evals, a text-only library of 17 connected meetings with 48 questions, their answers and the passages that hold them (`library.py`, format in [docs/contracts.md](docs/contracts.md#question-dataset), also validated by `minutes fixtures check`); `ports/llm.py` and `adapters/claude_cli.py` are the LLM interface and its `claude -p` implementation (every call logged with its purpose, model, tokens, cost and latency), `ports/speech.py` and `adapters/macos_say.py` the text-to-speech interface and its macOS `say` implementation |
| `backend/src/minutes/summary/`, `scripts/summary-prompt.md` | `minutes summarize <folder>`: the summary job the app runs, through the meeting-folder repository and `LLMProvider`, with its prompt: one structured call (`summarizer.py`, schema in `formats/summary_json.py`), the quote check (`evidence.py`) and the Markdown rendering (`render.py`) |
| `backend/src/minutes/rag/` | Search and questions over meetings: a meeting split into chunks of speech, notes, summary topics and action items, each with its metadata (`chunking.py`, `domain/chunk.py`); the meeting's type (`meeting_type.py`) and `minutes enrich` (`enrich_cli.py`), which `minutes summarize` ends with, and `minutes prepare`, which does it for every meeting; `minutes index` (`indexing.py`) and `minutes search` (`search.py`, `domain/search.py`), both in `cli.py`; `ports/embedder.py` and `adapters/llama_server.py` run the local embedding model, `ports/search_index.py` and `adapters/sqlite_index.py` are the index file; `minutes ask` (`chat_cli.py`): the LangGraph agent (`agent.py`), its prompts (`prompts.py`), its read-only tools and their scope (`tools.py`), the citation check (`citations.py`) and the wiring (`chat.py`), with `domain/chat.py` and `formats/agent_json.py`; the saved conversations (`conversations.py`, `domain/conversation.py`, `formats/conversation_json.py`, `ports/conversations.py`, `adapters/chats_folder.py`) and what the model reads of a long one (`memory.py`) |
| `backend/src/minutes/api.py` | `minutes serve`: the same agent over a local HTTP stream, for the app, in conversations it saves (`formats/chat_json.py` is what goes over it) |
| `backend/src/minutes/evals/`, `evals/baselines/`, `evals/thresholds.toml` | `minutes eval`: transcription, summary, search and the chat's answers, gated on `evals/thresholds.toml` (`all_cli.py`, `thresholds.py`, `gate.py`), with a Markdown report and a results file (`eval_report.py`); the CI gate's critical paths, fingerprint and recorded Mac run, and their history (`critical.py`, `recorded.py`, `ci_cli.py`, `history.py`, committed as `evals/results/latest.json`, with the transcripts it made in `evals/transcripts/`); `minutes run <fixture>`: one fixture rendered, transcribed, summarized and scored next to both baselines (`end_to_end.py`, `run_cli.py`; opt-in end-to-end tests with `pytest -m e2e`); `minutes eval summary`: `minutes summarize`'s summary scored against the fixtures, gated on the match by quote and owner over repeated runs (`summary_gate.py`), with an LLM judge reported next to it; `minutes eval transcription`: a copy of every rendered fixture transcribed with `minutes transcribe`'s pipeline (`ported_pipeline.py`), several runs each, scored on word error rate per channel, speaker attribution and processing time, and compared with its baseline within the measured run-to-run spread; `minutes eval retrieval`: search scored on the question dataset, with no LLM call (`retrieval.py`, `retrieval_cli.py`, `retrieval_json.py`); `minutes eval answers`: the real chat asked the question dataset (`answers_run.py`), judged (`answer_judge.py`) and scored (`answers.py`, `answers_cli.py`, `answers_json.py`); `minutes eval memory`: questions about the start of a long conversation (`memory.py`), without a baseline. Each of the others has its committed baseline; `ports/summarizer.py` and `ports/transcriber.py` are the interfaces a Phase 2 pipeline plugs into |
| `backend/src/minutes/audio_prep/` | Audio preparation: WAV header repair, echo removal and the RMS that replaces `audioop`; `ports/echo_canceller.py` and `adapters/speexdsp.py` wrap speexdsp |
| `backend/src/minutes/transcription/` | `minutes transcribe <folder>`: the transcription job the app runs (`pipeline.py`, `cli.py`), and `minutes transcribe-ahead`, part of it done during the recording (`ahead.py`); speech to text: VAD clips and language sample (`clips.py`) and the stage that saves each chunk's `.json` (`stage.py`); the merge of both channels (`merge.py`); `ports/chunk_transcriber.py` and `adapters/whisper_cpp.py` wrap whisper.cpp's tools, `ports/audio_converter.py` and `adapters/ffmpeg.py` convert legacy `.caf` audio |
| `backend/src/minutes/voices/` | Voice separation: the stage with its per-file cache (`stage.py`), the same work started while Whisper runs (`ahead.py`), the voice embeddings, a few at a time (`embedding.py`), the clustering of voices across files (`linking.py`) and the second look at each line's voice (`check.py`); `ports/voice_engine.py` and `adapters/speech_cli.py` wrap the `speech` tool, which `adapters/hub_mirror.py` keeps from asking Hugging Face at every start |
| `docs/granola-research.md` | How Granola works, from inspecting the installed app |
| `docs/ideas.md` | Feature ideas and the decisions taken on each (Portuguese) |
| `docs/stack.md` | Stack choices for the Python backend (`uv`, `pytest`, `ruff`, dataclasses/Pydantic, Typer) |
| `CLAUDE.md` (= `AGENTS.md`) | Agent entry point: the rules for every task and an index of the docs to read per task |
| `frontend/Sources/`, `backend/` `CLAUDE.md` | Agent rules for that folder, loaded when an agent works there |
| `docs/contracts.md` | File formats, the job protocol and the backend copy shared by the app and the backend |
| `docs/workflow.md` | Roadmap rounds, shipping rules, commit and code conventions |
| `ROADMAP.md` | Phases (linked to GitHub PRD issues), current state and the Decision Log |
| `.cursor/rules/model-selection.mdc` | Cursor model defaults for this repo (always applied) |
| `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md` | MIT license, how to contribute, how to report a vulnerability |

## License

[MIT](LICENSE). Contributions are accepted under the same license; see
[CONTRIBUTING.md](CONTRIBUTING.md).

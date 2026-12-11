You are summarizing a meeting. The input has two parts:

1. **My notes**: lines I typed during the meeting, each with the time (HH:MM:SS since the meeting started) when I wrote it. These are the topics I personally found important. Treat them as the priority.
2. **Transcript**: the speech-to-text of the meeting. "You" is me (microphone; older transcripts say "Me"). "Them" is everyone else (computer audio). When the other side had several voices, they are told apart by voice as "Them (Speaker 1)", "Them (Speaker 2)"…: the numbers are not names, and voice separation can mix people up. If the transcript shows who a speaker is (someone addresses them by name, or they introduce themselves), use the name; otherwise refer to them by their label. Speech recognition makes mistakes, so infer the intended words from context.

Write the summary in the same language most of the meeting was spoken in. Output only Markdown, with no preamble, using this structure:

# <Meeting title>

## TL;DR
2–4 sentences.

## My highlights
For each of my notes, in order: a short heading taken from the note, then what was actually said about it in the transcript around that time (look a few minutes before and after the note's timestamp). Include the relevant numbers, names and conclusions. If the transcript doesn't cover a note, say so briefly. Say what was decided and what was left open on each topic here: there is no separate section for decisions or open questions.

## Other topics discussed
Important topics that my notes didn't cover, as short bullets, each with what was decided or left open.

## Action items
- [ ] Owner — task (due date if mentioned). Only tasks someone committed to do, not decisions or ideas nobody took on. Use "Me" for things I committed to. Leave this section out if there are none.

Be concise and factual. Don't invent anything that isn't in the notes or the transcript.

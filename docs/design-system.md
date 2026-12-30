# Design system

How Minutes looks and moves. Read it before changing a screen in `frontend/Sources/`. The values are in `Theme.swift` and the pieces in `Components.swift`: use them instead of a number or a color of your own, and change them there when the look has to change.

## The idea

A native Mac app with one thing of its own: **the capsule** (`CapsuleBar.swift`). It floats at the bottom of every page, centered under it, and changes shape with what is going on:

| When | The capsule is |
|---|---|
| Nothing is running | Record, and a field to ask the meetings. On a meeting's page, it asks that meeting |
| Recording | Stop, the clock, both channels live, and the note field |
| The open meeting has a job | The step, how far it is, and Cancel |
| A chat is open in Ask, or covers a meeting's page | The question, also in the two cases above. Not for a meeting that can't be asked yet |
| A meeting's chat is open next to its page | As in the first three rows, centered under the page, without a question: the chat has its own field. While recording it drops the levels, then the note field, as the page gets narrower |

So the main action is never looked for, and pages have no big buttons of their own. Everything else stays quiet: the system's sidebar, toolbar, text and separators, and white (or dark) pages.

## Color

| Token | Used for |
|---|---|
| `Theme.accent` (blue) | You, links, the selection, the one primary button of a page |
| `Theme.them` (orange) | The other side, when its voices are not told apart |
| `Theme.color(forSpeaker:)` | A voice, the same everywhere: transcript, voice strip, to-do owners |
| `Theme.recording` (red) | Record, Stop, and a critical problem. Nothing else is red |
| `Theme.warning`, `Theme.success` | A failure to act on, a step done |
| `Theme.fill`, `fillStrong` | Chips, fields and cards on the page |

- Each token has a light and a dark value. Dark speaker colors are light, so text on them uses `Theme.onFill`, never white.
- Color never speaks alone: a voice also has its name or number, a state its symbol or text.

## Type

The system font. `pageTitle` (28 bold), `sectionTitle` (17 bold), `lead` (17, the start of a summary), `reading` (15, whatever is read or typed), `rowTitle` (15 semibold), the default 13 for controls, and `detail` (12) for dates and hints. Times use `.monospacedDigit()`. Text is at most `Theme.pageWidth` wide.

## Motion

Always through `.motion(_:value:)`, which turns it off with Reduce Motion.

- `Motion.hover`, 0.12 s: feedback under the pointer.
- `Motion.swap`, 0.18 s: one thing replacing another in place.
- `Motion.morph`, a spring: only the capsule changing shape.

Nothing moves to decorate. What moves by itself shows something real: sound, the clock, a job. While the Mac is throttling, the live wave redraws less.

## Pieces

- `PillButtonStyle` (`.recording`, `.primary`, `.quiet`) and `IconButtonStyle`, which needs a `.help`. One `.primary` where something is offered, next to `.quiet` ones.
- `RowButtonStyle`: a row or card that opens something and lights up under the pointer. `HoverReader` is for the rest.
- `TimeChip`, `Avatar`, `ProgressRing`, `EmptyState`, `.notice()`.
- `VoiceStrip`: who spoke when, you above the line and everyone else below it. The audio is deleted after transcribing, so its heights come from the transcript's words, not from sound.
- `.glass(cornerRadius:)`: Liquid Glass on macOS 26 and later, a frosted material before it. Only for what floats: the capsule and the small recorder.

Every page scrolls under the capsule and ends with `Theme.capsuleClearance`.

## Icon

An "m" of two arches that share a leg: two sides of a conversation, blue and orange. `frontend/tools/make-icon.swift` draws the app icon, `BrandMark.swift` the menu bar's. While recording, the menu bar shows it white on red.

## Checking a screen

Look at it in light and dark, at the smallest window (760 × 480), with an empty and a long list, with Reduce Motion and Reduce Transparency on, and with the keyboard only.

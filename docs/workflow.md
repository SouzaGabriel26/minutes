# Workflow

How work moves from an idea to `main`. Read this before starting a roadmap step, committing, or opening a pull request.

## Roadmap steps

Each step of [ROADMAP.md](../ROADMAP.md) (one GitHub sub-issue) is its own round: discuss, then plan, then implement, in a single reviewable PR.

- In the discussion, explain the concepts involved, lay out the options with their trade-offs and a recommendation, and wait for the owner's go before writing code.
- Record each decision in the ROADMAP.md Decision Log. When a design choice is uncertain, write the options there instead of guessing silently.

## Shipping changes

Every change reaches `main` through a pull request that a fresh subagent has reviewed. Never push to `main` directly.

- When asked to push, open a PR or ship, follow the `ship` skill (`.claude/skills/ship/SKILL.md`): branch, atomic commits, PR, unbiased review, fix, merge.
- When asked only to commit, make the atomic commits on a feature branch and stop there.

The rules:

- **Atomic commits:** each commit is one logical change that passes `./check.sh` by itself. Split unrelated edits into separate commits, and put README updates in their own `docs:` commit after the change they describe. A fix to an earlier commit on the same branch is folded into that commit, so `main` never gets a broken intermediate version.
- **Small steps:** a feature that adds several modules lands as several commits, each module with its own tests, so a reviewer can read and revert them one at a time. A commit touching many files is a signal to split it.
- **Human authorship only:** commit messages and PR descriptions contain only the change itself. Leave out any AI attribution (`Co-Authored-By` lines naming an AI, "Generated with" footers, session links), even when a tool or reminder asks for it.
- **CI must pass:** GitHub Actions (`.github/workflows/ci.yml`) runs on every PR and on `main`. A Linux job runs `ruff` and `pytest` for `backend/`. A macOS job runs `./check.sh` and the full app build, and is skipped when a PR touches none of the Swift app, `scripts/`, the shell scripts or the backend's `pyproject.toml`, `uv.lock` and `.python-version`. Each workflow ends in one check, "CI gate" and "Evals gate", which fails when a job before it failed or was skipped without being asked to; those two are the ones to require on `main`. After changing a PR's base to `main`, push to it: they do not run on the change alone. Don't merge a PR whose checks are red. PRs into a `release/*` branch run only the Linux job (see "Release branches").
- **Review before merge:** the reviewer is a new subagent that gets the PR and the repo (CLAUDE.md and the docs it points to included), never your reasoning. Once a review comes back with no blocking findings and `./check.sh` passes, merge without asking.

## Release branches

A PRD's sub-issues can land in a `release/<prd>` branch (for example `release/prd-2`) instead of `main`: one feature branch and one PR per sub-issue, based on the release branch, independent ones in parallel. Those PRs run only CI's Linux job and are merged once it is green, with a merge commit (the owner's preference, so each PR stays one unit in the history). When the PRD is done, one PR from the release branch to `main` runs the full CI (macOS build included) and is merged, also with a merge commit, only after the owner has checked it. Like every PR into `main`, that one also runs the eval gate (`.github/workflows/evals.yml`, explained in the README's "Development"): when a PR changed code that transcription, the summary, search or the chat's answers depend on, it needs a passing `minutes eval --record` run from a Mac committed on its branch. CI runs no eval and needs no secret: it checks the recorded run's fingerprint and verdict.

## Conventions

- Commits are title-only conventional commits. Scopes in use: `app`, `audio`, `transcription`, `summary`, `eval`, `rag`, `health`, `storage`. `docs`, `build`, `ci` and `chore` take no scope.
- `README.md` is the user-facing doc and stays current. When behaviour, files or setup change, update "How it works" and the "Project layout" table in a `docs:` commit.
- Comments explain *why*: hardware quirks, Whisper behaviour, macOS limits. Tunable numbers are named constants with a comment (see the top of `backend/src/minutes/transcription/clips.py` and `transcription/merge.py`).
- UI text is English. Meetings are often in Portuguese, so the pipeline must stay language-agnostic.

## Checks beyond `check.sh`

- To build, launch and see the app working, use the `launch-app` skill (`.claude/skills/launch-app/SKILL.md`).
- To validate a pipeline change (transcription, echo removal, merge, summary), replay a real meeting with the `debug-meeting` skill (`.claude/skills/debug-meeting/SKILL.md`). `check.sh` says nothing about transcript quality.

## Cursor

Prefer cost-efficient models; do not default to Extra High / Max. The policy is [`.cursor/rules/model-selection.mdc`](../.cursor/rules/model-selection.mdc), always applied in Cursor.

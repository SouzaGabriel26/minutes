---
name: ship
description: Ship finished work through atomic commits, a pull request, an unbiased subagent review and an automatic merge. Use when asked to push, open a PR, or ship a change.
---

# Ship a change

When asked to push, open a PR or ship, the user has authorized this whole flow: pushing the branch, opening the PR and merging it once the review is clean. When asked only to commit, do steps 1–2 and stop. Each step ends on its completion criterion. Move on only when it holds.

## 1. Branch

From an up-to-date `main`: `git switch main && git pull --ff-only && git switch -c <type>/<short-slug>` (for example `fix/merge-echo-window`). If the work is already on a feature branch, stay on it.

Done when `git branch --show-current` is not `main`.

## 2. Atomic commits

Group the diff (`git status`, `git diff`) into logical changes: one feature, one fix, one refactor, one docs update. Commit only the files your task changed: untracked files you didn't create belong to the user and stay out. For each group:

1. Stage only its files or hunks. Use `git add <paths>`. When one file holds two changes, write the hunk you want to a patch file and run `git apply --cached <patch>`, because `git add -p` needs an interactive terminal.
2. Commit with a title-only conventional message: `type(scope): description`. The message is only that title. It has no AI attribution: no `Co-Authored-By` line naming an AI, no "Generated with" footer, no session link.

README updates go in a separate `docs:` commit after the change they describe.

Then check every commit by itself, not only the working tree, which can hide a broken middle commit:

```bash
git rebase -q --exec ./check.sh main
```

Done when `git status --porcelain --untracked-files=no` is empty, the files you created are committed, the rebase finishes without stopping, and every commit in `git log main..HEAD` is one change that a reader can revert on its own.

## 3. Open the PR

```bash
git push -u origin HEAD
gh pr create --base main --title "<type(scope): summary>" --body "<what changed and why; how it was verified>"
```

The body describes only the change, with no AI attribution or "Generated with" footer. The same goes for review comments posted in step 4.

Done when `gh pr view --json url` returns the PR.

## 4. Unbiased review

Spawn a **new** `general-purpose` subagent for every review round. Never reuse a previous reviewer: it would be anchored on its earlier read. Give it only the PR and the repo rules, not your reasoning, your doubts, or what you think is correct:

> Review pull request #<n> in this repo as a skeptical senior reviewer. Read `CLAUDE.md` first, then the docs it points to for the files the change touches (`docs/contracts.md` and the `CLAUDE.md` in each touched folder): its toolchain constraints and app↔backend contracts are the rules. Get the change with `gh pr diff <n>` and read the surrounding code it touches. Check each commit with `git log -p main..origin/<branch>`, too. Look for: correctness bugs, broken app↔backend contracts (file formats, `STATUS` lines, exit codes, cancel behaviour), code that won't build with the Command Line Tools (macros, `@State`), Python that won't run on the Python pinned in `backend/.python-version`, a dependency added without `uv add` (so `uv.lock` is stale), data loss (audio deletion, overwriting meetings), private meeting content in the diff, commits that aren't atomic, AI attribution in any commit message or the PR body (`gh pr view <n> --json body`), and a README left out of date. Verify every factual claim in changed docs against the code. Run `./check.sh`, and run any other command the change tells people to run, as long as it is safe. Do not run `./frontend/build.sh`, quit the Minutes app, or touch `recordings/`: use synthetic copies in a temp dir. Do not modify files, commit, push or comment. Report each finding as **blocking** or **nit**, with file:line, the concrete failure scenario, and a suggested fix. If nothing is blocking, say "NO BLOCKING FINDINGS" on its own line.

Post the reviewer's report on the PR for the record: `gh pr comment <n> --body-file <scratchpad>/review-<round>.md`.

Done when the report is posted.

## 5. Fix and re-review

- For each **blocking** finding, verify it in the code. If it's wrong, write a one-line rebuttal in a PR comment.
- Apply a nit when it's cheap and clearly right. Skip it otherwise, and say why in a PR comment.
- Fold each fix into the branch commit it corrects, so `main` never gets the broken version:
  - `git commit --fixup=<sha>` for each fix;
  - `GIT_SEQUENCE_EDITOR=: git rebase -q -i --autosquash --exec ./check.sh main`;
  - `git push --force-with-lease`.

  A fix for something that was already broken on `main` is a new commit instead.
- After any push, go back to step 4 with a fresh reviewer.

Stop after 3 rounds that still have blocking findings. Summarize the disagreement for the user and let them decide.

Done when the latest reviewer reports **NO BLOCKING FINDINGS** and `./check.sh` passes on every branch commit.

## 6. Merge

Wait for **CI gate** and **Evals gate** to pass. When Evals gate asks for a recorded run, make it on a Mac as its log says (about an hour for the transcription), or stop and ask the user when you are not on one.

Merge with a merge commit (the owner's preference): the atomic commits land as they are, and the merge commit keeps the PR together in the history:

```bash
gh pr merge <n> --merge --delete-branch
git switch main && git pull --ff-only
```

Done when `gh pr view <n> --json state` is `MERGED` and local `main` contains the commits. Report the PR URL and the commits that landed.

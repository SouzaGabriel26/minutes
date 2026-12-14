# Contributing

Thanks for your interest in Minutes. Issues and pull requests are welcome.

## Before you start

- For anything larger than a small fix, open an issue first so the approach can be discussed.
- Read [README.md](README.md) for how the app works and its "Development" section to set up, run
  a fixture and build the app, [ROADMAP.md](ROADMAP.md) for the plan,
  and [docs/workflow.md](docs/workflow.md) for the commit and pull request conventions.
- The app and the backend share file formats that no compiler checks. If you change
  what one of them reads or writes, read [docs/contracts.md](docs/contracts.md) first.

## Making a change

1. Fork the repository and create a branch from `main`.
2. Keep each commit to one logical change, with a title-only
   [conventional commit](https://www.conventionalcommits.org/) message, for example
   `fix(transcription): keep audio when Whisper fails`.
3. Run `./check.sh` and make sure it passes. It runs on macOS only (Swift typecheck) and needs [`uv`](https://docs.astral.sh/uv/) for the backend checks.
4. Open a pull request that explains what changed and how you verified it. CI must be green
   before it can be merged.

## Privacy

Never include real recordings, transcripts, notes or summaries in an issue, a commit or a test
fixture. Use synthetic data (see `fixtures/`) or describe the problem in your own words.

## License

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).

# Python Backend Stack

Why each tool and library was chosen for `backend/`.

## Package and environment: `uv` + `src/` layout

- **`uv`** manages the Python interpreter (3.12, pinned in `backend/.python-version`, which `check.sh`, CI and the app's backend copy all use), virtual environment (`backend/.venv`), dependency resolution, and lockfile (`backend/uv.lock`) in one fast tool. `uv run` executes commands (`uv run minutes --help`, `uv run ruff check .`, `uv run pytest`) inside the locked environment without manual activation.
- **`src/` layout (`backend/src/minutes/`)** keeps the importable package separate from `backend/tests/` and the repo root. `uv run` installs `minutes` in editable mode from `src/`, keeping imports explicit rather than relying on the working directory on `PYTHONPATH`.
- **Entrypoints separate from core:** `cli.py` (and later `api.py` for FastAPI in Phase 5, `mcp.py` in Phase 7) is a thin adapter. Domain types and pipeline stages live in separate modules so every entrypoint calls the same core.

## CLI: Typer

- **Typer** builds the `minutes` console entrypoint (`minutes = "minutes.cli:app"`) from Python type annotations on top of Click.
- Chosen over `argparse` for cleaner subcommand definitions, automatic `--help` output, built-in testability with `typer.testing.CliRunner`, and alignment with Pydantic and FastAPI later in the roadmap.

## Data modeling: `dataclasses` and Pydantic

- **`dataclasses`** (standard library) for internal domain types and value objects where data is already trusted and zero runtime overhead is wanted.
- **Pydantic** at system boundaries — structured LLM outputs, external JSON payloads, configuration, and FastAPI request/response models — where runtime validation and JSON Schema generation are needed.
- **Where each applies:** `minutes.domain` holds frozen, slotted dataclasses and nothing else. Pydantic models live only in `minutes.formats` (`meta.json`, Whisper JSON, `turns.json`), validate the file at the boundary in strict mode (no `"5"` -> 5 coercion) and are mapped to domain dataclasses; `transcript.md` and `notes.md` use regex. Every codec raises `ValueError` (Pydantic's `ValidationError` subclasses it).

## Testing: `pytest`

- **`pytest`** is the standard Python test runner: plain `assert` statements with detailed failure diffs, composable fixtures, and parametrization.
- Configured in `backend/pyproject.toml` with `testpaths = ["tests"]` and executed on every change by `./check.sh`.

## Linting: `ruff`

- **`ruff`** is a single fast linter (and formatter) written in Rust that replaces flake8, isort, and pyupgrade.
- Configured in `backend/pyproject.toml` targeting `py312` with rule sets `E`, `F`, `I`, `UP`, and `B`, and enforced on every change by `./check.sh`.

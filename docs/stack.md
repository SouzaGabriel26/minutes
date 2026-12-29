# Python Backend Stack

Why each tool and library was chosen for `backend/`.

## Package and environment: `uv` + `src/` layout

- **`uv`** manages the Python interpreter (3.12, pinned in `backend/.python-version`, which `check.sh`, CI and the app's backend copy all use), virtual environment (`backend/.venv`), dependency resolution, and lockfile (`backend/uv.lock`) in one fast tool. `uv run` executes commands (`uv run minutes --help`, `uv run ruff check .`, `uv run pytest`) inside the locked environment without manual activation.
- **`src/` layout (`backend/src/minutes/`)** keeps the importable package separate from `backend/tests/` and the repo root. `uv run` installs `minutes` in editable mode from `src/`, keeping imports explicit rather than relying on the working directory on `PYTHONPATH`.
- **Entrypoints separate from core:** `cli.py` and `api.py` (and `mcp.py` in Phase 7) are thin adapters. Domain types and pipeline stages live in separate modules so every entrypoint calls the same core.

## CLI: Typer

- **Typer** builds the `minutes` console entrypoint (`minutes = "minutes.cli:app"`) from Python type annotations on top of Click.
- Chosen over `argparse` for cleaner subcommand definitions, automatic `--help` output, built-in testability with `typer.testing.CliRunner`, and alignment with Pydantic and FastAPI later in the roadmap.

## Data modeling: `dataclasses` and Pydantic

- **`dataclasses`** (standard library) for internal domain types and value objects where data is already trusted and zero runtime overhead is wanted.
- **Pydantic** at system boundaries — structured LLM outputs, external JSON payloads, configuration, and FastAPI request/response models — where runtime validation and JSON Schema generation are needed.
- **Where each applies:** `minutes.domain` holds frozen, slotted dataclasses and nothing else. Pydantic models live only in `minutes.formats` (`meta.json`, Whisper JSON, `turns.json`), validate the file at the boundary in strict mode (no `"5"` -> 5 coercion) and are mapped to domain dataclasses; `transcript.md` and `notes.md` use regex. Every codec raises `ValueError` (Pydantic's `ValidationError` subclasses it).

## Search: `sqlite-vec`, FTS5 and `llama-server`

- **SQLite** (standard library) keeps the search index in one file inside the recordings folder: the chunks, an FTS5 full-text index and the vectors. It runs inside the Python process, so whoever clones the repo installs no Docker and starts no database.
- **`sqlite-vec`** adds the vector table. It compares a question with every vector, with no approximate index: exact, and enough for one person's meetings. It is a loadable SQLite extension, so Python must be built with extension loading: the Pythons `uv` manages are, python.org's and macOS's own are not.
- **`llama-server`** (llama.cpp, from Homebrew) runs the embedding model, a GGUF file `setup.sh` downloads next to the Whisper one. Like whisper.cpp, it is a tool outside the Python environment, so no PyTorch and nothing to compile. `adapters/llama_server.py` starts and stops it.
- LangChain's own pieces are not used at this layer: its `llama-cpp-python` embeddings compile llama.cpp on each Mac, and its SQLite vector store has neither the full-text index nor these filters. The agent calls search as a plain function.

## Chat: LangGraph and FastAPI

- **LangGraph** drives the agent (`rag/agent.py`): the steps are nodes of a graph, the limits are its edges, and what the user sees while it works is its custom stream. The LLM stays behind the `LLMProvider` port, one `claude -p` call per step, so it runs on the user's subscription; LangChain's own chat models need an API key.
- **LangSmith** comes with LangGraph and would send every step, meeting text included, to a cloud service if an environment variable asked for it. `langsmith.configure(enabled=False)` turns it off in code, which wins over the variable. It is a direct dependency only for that call.
- **FastAPI** on **uvicorn** (`api.py`) gives the app the same agent over a local HTTP stream. The answer is one JSON object per line and not server-sent events: the client is our own app, which reads lines, and a question is a POST.
- The commands that use them import them, so the transcription and summary jobs do not wait for them to load (about 0.6 s).

## Testing: `pytest`

- **`pytest`** is the standard Python test runner: plain `assert` statements with detailed failure diffs, composable fixtures, and parametrization.
- Configured in `backend/pyproject.toml` with `testpaths = ["tests"]` and executed on every change by `./check.sh`.

## Linting: `ruff`

- **`ruff`** is a single fast linter (and formatter) written in Rust that replaces flake8, isort, and pyupgrade.
- Configured in `backend/pyproject.toml` targeting `py312` with rule sets `E`, `F`, `I`, `UP`, and `B`, and enforced on every change by `./check.sh`.

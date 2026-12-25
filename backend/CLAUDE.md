# Python backend (`backend/`)

The `minutes` package: the transcription and summary jobs the app runs, the search index and the chat agent (Phase 5), the fixtures and the evals. Why each tool was chosen: [docs/stack.md](../docs/stack.md). Decisions and their alternatives: the Decision Log in [ROADMAP.md](../ROADMAP.md).

- Python 3.12+, managed by `uv` (`uv run --directory backend ...`; `uv add` to add a dependency so `uv.lock` updates). Pydantic for every LLM output and JSON boundary, pytest, ruff. LangGraph for the chat agent, FastAPI for its local server.
- **Layers** in `src/minutes/`:
  - `domain/`: frozen dataclasses with no knowledge of disk, Markdown or JSON;
  - `formats/`: pure `str` ↔ domain codecs for today's meeting files, pinned by tests (strict Pydantic for JSON, regex for Markdown);
  - `ports/`: `Protocol` interfaces; `adapters/`: their implementations (disk, whisper, Claude);
  - entrypoints (`cli.py`, `api.py`, later `mcp.py`) stay thin and only wire the core together.
- Style: typed domain objects, `Protocol` interfaces, composition and dependency injection, plain functions for pure calculations. No inheritance layers.
- LangSmith tracing stays off in code (`rag/agent.py`): it would send meeting text to another company. The LLM of the chat never gets a tool of its own; the graph runs ours, which hold the scope.
- Every LLM call goes through the `LLMProvider` interface and is logged (model, tokens, cost, latency).
- No secrets in code: `.env` locally, a secrets manager in the cloud.
- The file formats the codecs reproduce, and the job contract the CLI must keep, are in [docs/contracts.md](../docs/contracts.md).

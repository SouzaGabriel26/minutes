"""The embedding adapter against a fake llama-server: a real process, no model."""

import os
import stat
import sys
import time
from pathlib import Path

import pytest

from minutes.adapters.llama_server import MAX_TOKENS, EmbeddingModel, LlamaServer
from minutes.ports.embedder import Document, Embedder, EmbedderError

MODEL = EmbeddingModel("fake", "fake.gguf", 2, "mean", "ask {text}", "{title}: {text}")

# Tokens are the text's characters. A vector is (length, 0). Answers come in reverse order.
FAKE = """#!{python}
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
args = sys.argv[1:]
with open({log!r}, "a") as f:
    f.write(json.dumps([os.getpid(), args]) + "\\n")
if os.environ.get("FAKE_FAIL"):
    sys.exit("error: unknown model architecture")
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def answer(self, status, data):
        self.send_response(status); self.end_headers(); self.wfile.write(json.dumps(data).encode())
    def do_GET(self): self.answer(200, {{"status": "ok"}})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers["Authorization"] != "Bearer " + os.environ["LLAMA_API_KEY"]:
            return self.answer(401, {{}})
        if self.path == "/tokenize":
            return self.answer(200, {{"tokens": [ord(c) for c in body["content"]]}})
        if "boom" in body["input"]: return self.answer(500, {{"error": "boom"}})
        data = [{{"index": i, "embedding": [len(t), 0]}} for i, t in enumerate(body["input"])]
        self.answer(200, {{"data": data[::-1]}})
HTTPServer(("127.0.0.1", int(args[args.index("--port") + 1])), Handler).serve_forever()
"""


@pytest.fixture
def server(tmp_path: Path) -> LlamaServer:
    tool = tmp_path / "llama-server"
    tool.write_text(FAKE.format(python=sys.executable, log=str(tmp_path / "log")))
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    (tmp_path / MODEL.file).touch()
    return LlamaServer(MODEL, tmp_path, str(tool))


def runs(tmp_path: Path) -> int:
    log = tmp_path / "log"
    return len(log.read_text().splitlines()) if log.exists() else 0


def test_texts_are_prompted_and_come_back_in_order(tmp_path: Path, server: LlamaServer) -> None:
    embedder: Embedder = server
    with server:
        assert runs(tmp_path) == 0  # opening it does not load a model
        # "T: a", "none: abc"
        found = embedder.embed_documents([Document("a", "T"), Document("abc")])
        assert found == [[4, 0], [9, 0]]
        assert embedder.embed_query("{x}") == [7, 0]  # braces are text, not a template
        assert len(embedder.embed_documents([Document("a")] * 70)) == 70
    assert runs(tmp_path) == 1


def test_a_text_over_the_limit_is_cut(server: LlamaServer) -> None:
    with server:
        assert server.embed_documents([Document("x" * 9_000)]) == [[MAX_TOKENS, 0]]
        # Many bytes, few tokens: sent whole.
        assert server.embed_documents([Document("é" * 1_500)]) == [[1_506, 0]]


def test_closing_stops_the_process_and_the_next_text_starts_another(
    tmp_path: Path, server: LlamaServer
) -> None:
    server.embed_query("a")
    pid = int((tmp_path / "log").read_text().split(",")[0].strip("["))
    server.close()
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    with server:
        server.embed_query("a")
    assert runs(tmp_path) == 2


def test_the_reason_it_did_not_start_is_the_error(
    server: LlamaServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_FAIL", "1")
    started = time.monotonic()
    with pytest.raises(EmbedderError, match="unknown model architecture.*brew upgrade"):
        server.embed_query("a")
    assert time.monotonic() - started < 10


def test_a_missing_tool_or_model_says_to_run_setup(tmp_path: Path, server: LlamaServer) -> None:
    with pytest.raises(EmbedderError, match="Missing llama-server"):
        LlamaServer(MODEL, tmp_path, "llama-server").embed_query("a")
    (tmp_path / MODEL.file).unlink()
    with pytest.raises(EmbedderError, match="run setup.sh"):
        server.embed_query("a")


def test_an_error_answer_and_a_wrong_model_are_errors(tmp_path: Path, server: LlamaServer) -> None:
    template = EmbeddingModel("fake", "fake.gguf", 3, "mean", "{text}", "{text}")
    with LlamaServer(template, tmp_path, str(tmp_path / "llama-server")) as other:
        with pytest.raises(EmbedderError, match="500"):
            other.embed_query("boom")
        with pytest.raises(EmbedderError, match="right model"):
            other.embed_query("a")

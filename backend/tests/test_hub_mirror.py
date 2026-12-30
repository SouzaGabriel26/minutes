"""The local stand-in for the Hugging Face Hub, against a fake Hub."""

import json
import os
import subprocess
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from minutes.adapters.hub_mirror import HUB, HubMirror, hub_endpoint
from minutes.adapters.speech_cli import SpeechCLI

LISTING = "/api/models/someone/a-model/tree/main?recursive=true&expand=true"
FILE = "/someone/a-model/resolve/main/config.json"
FILES = json.dumps([{"type": "file", "path": "config.json", "size": 2}]).encode()


class FakeHub:
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.status = 200
        self.listing = FILES
        self.headers: dict[str, str] = {}
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                hub.asked.append(self.path)
                body = b"{}" if self.path == FILE else hub.listing
                self.send_response(hub.status)
                for name, value in hub.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeHub]:
    fake = FakeHub()
    monkeypatch.setenv("HF_ENDPOINT", fake.url + "/")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield fake
    fake.close()


def get(mirror: HubMirror, path: str) -> bytes:
    with urllib.request.urlopen(mirror.url() + path, timeout=10) as answer:
        body: bytes = answer.read()
    return body


def test_the_hub_is_asked_once_however_often_speech_starts(hub: FakeHub, tmp_path: Path) -> None:
    mirror = HubMirror(tmp_path)
    assert {get(mirror, LISTING) for _ in range(20)} == {FILES}
    assert hub.asked == [LISTING]


def test_each_run_asks_again_so_a_new_model_version_arrives(hub: FakeHub, tmp_path: Path) -> None:
    get(HubMirror(tmp_path), LISTING)
    hub.listing = newer = FILES.replace(b"2", b"3")
    assert get(HubMirror(tmp_path), LISTING) == newer


def test_a_refusal_is_answered_from_the_last_run(hub: FakeHub, tmp_path: Path) -> None:
    get(HubMirror(tmp_path), LISTING)
    hub.status = 429
    mirror = HubMirror(tmp_path)
    assert [get(mirror, LISTING) for _ in range(3)] == [FILES] * 3
    assert len(hub.asked) == 2  # one per run: a refusal is not asked again and again


def test_offline_is_answered_from_the_last_run(hub: FakeHub, tmp_path: Path) -> None:
    assert not HubMirror(tmp_path).has_listings()
    get(HubMirror(tmp_path), LISTING)
    hub.close()
    mirror = HubMirror(tmp_path)
    assert mirror.has_listings()
    assert get(mirror, LISTING) == FILES


def test_a_damaged_copy_is_not_used(hub: FakeHub, tmp_path: Path) -> None:
    get(HubMirror(tmp_path), LISTING)
    (saved,) = tmp_path.glob("*.json")
    saved.write_bytes(FILES[:10])
    hub.status = 429
    with pytest.raises(urllib.error.HTTPError):
        get(HubMirror(tmp_path), LISTING)


def test_with_no_copy_speech_gets_the_hub_s_own_answer(hub: FakeHub, tmp_path: Path) -> None:
    hub.status = 429
    with pytest.raises(urllib.error.HTTPError) as error:
        get(HubMirror(tmp_path), LISTING)
    assert error.value.code == 429
    assert not HubMirror(tmp_path).has_listings()


def test_a_wifi_sign_in_page_is_not_kept(hub: FakeHub, tmp_path: Path) -> None:
    get(HubMirror(tmp_path), LISTING)
    hub.listing = b"<html>Sign in</html>"
    assert get(HubMirror(tmp_path), LISTING) == FILES


def test_a_listing_in_pages_is_left_to_the_hub(hub: FakeHub, tmp_path: Path) -> None:
    hub.headers = {"Link": '<https://hub/next>; rel="next"'}
    mirror = HubMirror(tmp_path)
    assert get(mirror, LISTING) == FILES  # through the redirect
    assert not mirror.has_listings()


def test_model_files_come_from_the_hub(hub: FakeHub, tmp_path: Path) -> None:
    assert get(HubMirror(tmp_path), FILE) == b"{}"
    assert hub.asked == [FILE]


def test_a_folder_that_cannot_be_written_does_not_matter(hub: FakeHub, tmp_path: Path) -> None:
    (tmp_path / "file").touch()
    mirror = HubMirror(tmp_path / "file" / "folder")
    assert get(mirror, LISTING) == FILES


def test_speech_talks_to_the_mirror_and_starts_offline_with_a_copy(
    hub: FakeHub, tmp_path: Path
) -> None:
    get(HubMirror(tmp_path), LISTING)
    mirror = HubMirror(tmp_path)
    endpoints: list[str] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        endpoints.append(kwargs["env"]["HF_ENDPOINT"])
        assert kwargs["env"]["PATH"] == os.environ["PATH"]
        return subprocess.CompletedProcess(cmd, 0, '{"embedding": [1.0]}', "")

    engine = SpeechCLI("/bin/speech", run, reachable=lambda: False, hub=mirror)
    assert engine.embed(Path("a.wav")) == [1.0]
    assert endpoints == [mirror.url()]
    assert os.environ["HF_ENDPOINT"] == hub.url + "/"  # only speech's is changed


@pytest.mark.parametrize("value", ["", " ", "hf-mirror.com", "https://", "http://[x"])
def test_an_endpoint_speech_would_ignore_is_ignored(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("HF_ENDPOINT", value)
    assert hub_endpoint() == HUB

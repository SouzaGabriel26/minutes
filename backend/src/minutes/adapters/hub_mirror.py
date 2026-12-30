"""A local stand-in for the Hugging Face Hub, for `speech`.

`speech` asks the Hub for each model's file listing every time it starts, even with
the model cached, and a long meeting starts it hundreds of times (once per file, per
speaker and per line). The Hub allows an anonymous address 500 of those requests in
5 minutes, then answers 429, which `speech` treats as a failure: it never falls back
to its cache. Its commands take no offline flag, but they do follow HF_ENDPOINT.

So `speech` is pointed here instead. Each listing is fetched from the Hub once per
run and answered from memory after that. It is also saved, for the runs where the
Hub refuses or cannot be reached: with the models downloaded, those need no network.
Anything else, such as a model file to download, is redirected to the Hub, and so is
a listing we have no copy of, so `speech` then gets the Hub's own answer.
"""

import http.client
import http.server
import json
import os
import socketserver
import threading
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlparse

from minutes.adapters.local_folder import write_atomically

HUB = "https://huggingface.co"
LISTINGS = Path.home() / "Library" / "Caches" / "Minutes" / "hub-listings"
FETCH_TIMEOUT_S = 5.0  # for each address and each read, so a silent network takes a few of these


def hub_endpoint() -> str:
    """Where the models really come from: the Hub, or the mirror set in HF_ENDPOINT."""
    endpoint = os.environ.get("HF_ENDPOINT", "").strip().rstrip("/")
    try:
        url = urlparse(endpoint)
    except ValueError:
        return HUB
    # Anything else is ignored, as `speech` does.
    return endpoint if url.scheme in ("http", "https") and url.hostname else HUB


class HubMirror:
    """Starts at the first `url()`, on 127.0.0.1, and ends with the process."""

    def __init__(self, folder: Path = LISTINGS, timeout_s: float = FETCH_TIMEOUT_S) -> None:
        self._folder = folder
        self._timeout_s = timeout_s
        self._upstream = hub_endpoint()
        self._listings: dict[str, bytes] = {}  # this run's, by request path
        self._lock = threading.Lock()
        self._starting = threading.Lock()
        self._server: socketserver.TCPServer | None = None

    def has_listings(self) -> bool:
        """Whether an earlier run saved any, so `speech` may start without the network."""
        return any(self._folder.glob("*.json"))

    def url(self) -> str:
        with self._starting:  # several `speech` start at once
            if self._server is None:
                self._server = _Server(("127.0.0.1", 0), _handler(self))
                threading.Thread(target=self._server.serve_forever, daemon=True).start()
            return f"http://127.0.0.1:{self._server.server_address[1]}"

    def redirect(self, path: str) -> str:
        return self._upstream + path

    def listing(self, path: str) -> bytes | None:
        """The answer to a listing request, or None when there is no copy of it."""
        with self._lock:
            if path not in self._listings:
                saved = self._folder / f"{quote(path, safe='')}.json"
                body = self._fetch(path)
                if body is not None:
                    _save(saved, body)
                else:
                    body = _read(saved)
                if body is None:
                    return None
                self._listings[path] = body
            return self._listings[path]

    def _fetch(self, path: str) -> bytes | None:
        try:
            with urllib.request.urlopen(self._upstream + path, timeout=self._timeout_s) as answer:
                # A listing in pages (over 1,000 files) is left to the Hub.
                body = None if answer.headers.get("Link") else answer.read()
        except (OSError, ValueError, http.client.HTTPException):
            return None  # refused (429), offline, too slow
        return body if body and _is_listing(body) else None


class _Server(socketserver.ThreadingTCPServer):
    # Not http.server.HTTPServer: it looks its own host name up when it starts, which
    # can take seconds on a Mac without a network.
    daemon_threads = True

    def handle_error(self, request: object, client_address: object) -> None:
        pass  # `speech` was stopped halfway through an answer


def _handler(mirror: HubMirror) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = mirror.listing(self.path) if self.path.startswith("/api/models/") else None
            if body is None:
                self.send_response(307)
                self.send_header("Location", mirror.redirect(self.path))
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, format: str, *args: object) -> None:
            pass  # stderr belongs to the job

    return Handler


def _is_listing(body: bytes) -> bool:
    """Not, for example, the sign-in page of a hotel's Wi-Fi."""
    try:
        files = json.loads(body)
    except ValueError:
        return False
    return isinstance(files, list) and bool(files)


def _save(file: Path, body: bytes) -> None:
    """Best effort: without the copy, only a run the Hub refuses is worse off."""
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        write_atomically(file, body.decode())
    except OSError:
        pass


def _read(file: Path) -> bytes | None:
    try:
        body = file.read_bytes()
    except OSError:
        return None
    return body if _is_listing(body) else None  # a crash can leave half a file

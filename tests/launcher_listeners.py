"""Real listeners on a free port, for the tests of the launcher's probe and of ``smc tool`` (m5 section 32, #949).

What the probe must tell apart is what a port can really do: a program that answers, one that
accepts and says nothing, one that hangs up, one that speaks another protocol, nothing at all.
A stub of ``http.client`` would show none of it, so every test of the probe and of the command
that reads it uses one of these. Short polls everywhere (``shutdown`` waits for the server's
poll, 0.5 s by default, at the end of every test).
"""

from __future__ import annotations

import contextlib
import json
import socket
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def free_port() -> int:
    """A port nothing listens on, as the OS has just offered it."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class _Answers(BaseHTTPRequestHandler):
    """One canned HTTP answer for every GET; ``status``, ``body`` and ``kind`` are the test's."""

    status = 200
    body = b""
    kind = "application/json"

    def do_GET(self) -> None:
        self.send_response(self.status)
        self.send_header("Content-Type", self.kind)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, format: str, *args: object) -> None:
        return None


@contextlib.contextmanager
def http_server(
    status: int = 200,
    body: bytes = b"",
    kind: str = "application/json",
    port: int = 0,
) -> Iterator[int]:
    """A real HTTP server that answers every GET with this; yields its port (a free one, or ``port``)."""
    handler = type(
        "Canned", (_Answers,), {"status": status, "body": body, "kind": kind}
    )
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    # The default poll of 0.5 s is what ``shutdown`` waits for, at the end of every test.
    thread = threading.Thread(
        target=lambda: server.serve_forever(poll_interval=0.02), daemon=True
    )
    thread.start()
    try:
        yield int(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def identity_body(
    stand: object = "demo-stand", version: object = "1.2.3", app: object = "smc-ui"
) -> bytes:
    """What the tool's ``/smc-ui.json`` says, with any of its three values changed."""
    return json.dumps({"app": app, "stand": stand, "version": version}).encode("utf-8")


@contextlib.contextmanager
def raw_listener(
    behaviour: Callable[[socket.socket], None] | None, port: int = 0
) -> Iterator[int]:
    """A listener that is not an HTTP server: ``behaviour`` is run on each connection it accepts.

    ``None`` accepts nothing at all: the connection completes in the kernel's queue and nobody
    ever reads it, which is a program that holds the port and does not answer. ``port`` is a
    free one, or the one a test needs the listener to take over.
    """
    listener = socket.create_server(("127.0.0.1", port))
    stop = threading.Event()
    accepted: list[socket.socket] = []

    def loop() -> None:
        listener.settimeout(0.1)
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            accepted.append(conn)
            assert behaviour is not None
            behaviour(conn)

    thread = threading.Thread(target=loop, daemon=True)
    if behaviour is not None:
        thread.start()
    try:
        yield int(listener.getsockname()[1])
    finally:
        stop.set()
        if behaviour is not None:
            thread.join(5)
        for conn in accepted:
            conn.close()
        listener.close()

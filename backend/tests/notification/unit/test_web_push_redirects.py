"""The real Web Push adapter never follows a redirect (SCRUM-257).

The endpoint allowlist decides which host the worker POSTs to; a redirect from
that host would decide the NEXT one. Push services answer 201 or an error, never
a redirect, so one is treated as a failed send instead of being followed.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from unittest.mock import patch

import pytest

from maiplot.notification.adapters.web_push import (
    NoRedirectSession,
    PushSubscriptionInfo,
    PyWebPushClient,
)


@pytest.fixture
def redirecting_server() -> Iterator[tuple[str, list[str]]]:
    """POST /start answers 307 -> /target; every path requested is recorded."""
    hits: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 (http.server's naming)
            hits.append(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            if self.path == "/start":
                self.send_response(307)
                self.send_header("Location", "/target")
            else:
                self.send_response(201)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", hits
    finally:
        server.shutdown()
        server.server_close()


def test_the_session_returns_a_redirect_instead_of_following_it(
    redirecting_server: tuple[str, list[str]],
) -> None:
    base, hits = redirecting_server
    with NoRedirectSession() as session:
        response = session.post(f"{base}/start", data=b"payload")

    assert response.status_code == 307
    assert hits == ["/start"]


def test_the_real_client_hands_pywebpush_a_no_redirect_session() -> None:
    captured: dict[str, Any] = {}

    def fake_webpush(**kwargs: Any) -> None:
        captured.update(kwargs)

    client = PyWebPushClient(vapid_private_key="k", vapid_subject="mailto:ops@example.com", ttl=60)
    info = PushSubscriptionInfo(
        endpoint="https://fcm.googleapis.com/fcm/send/abc", p256dh="p", auth="a"
    )
    with patch("pywebpush.webpush", fake_webpush):
        client._send_sync(info, "{}")

    assert isinstance(captured["requests_session"], NoRedirectSession)

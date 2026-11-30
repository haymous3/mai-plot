"""Which Web Push endpoints the notification worker may POST to (SCRUM-257).

The endpoint is chosen by the browser, but it reaches us as a string in a
request body, so anyone signed in could register any URL and have the worker
POST to it (blind SSRF): cloud metadata, other services on the private network.
Only the browsers' own push services are real endpoints.
"""

from __future__ import annotations

import pytest
import requests
from urllib3.util import parse_url

from maiplot.notification.push_endpoints import is_allowed_push_endpoint

BACKSLASH = "\\"

ALLOWED = {
    "chrome / opera / samsung (FCM)": "https://fcm.googleapis.com/fcm/send/cXk:APA91b",
    "firefox": "https://updates.push.services.mozilla.com/wpush/v2/gAAAAABk",
    "safari": "https://web.push.apple.com/QGm8yR3oFhEw",
    "edge (WNS)": "https://wns2-par02p.notify.windows.com/w/?token=BQYAAAB",
    "host is case-insensitive": "https://FCM.GoogleAPIs.com/fcm/send/x",
    "fully-qualified trailing dot": "https://fcm.googleapis.com./fcm/send/x",
    "explicit default port": "https://fcm.googleapis.com:443/fcm/send/x",
}

REFUSED = {
    "plain http": "http://fcm.googleapis.com/fcm/send/x",
    "cloud metadata": "https://169.254.169.254/latest/meta-data/",
    "loopback name": "https://localhost/x",
    "loopback ip": "https://127.0.0.1/x",
    "ipv6 loopback": "https://[::1]/x",
    "private network ip": "https://10.0.0.5/x",
    "internal service hostname": "https://transaction-service:8000/x",
    "allowlisted name as a prefix": "https://fcm.googleapis.com.evil.example/x",
    "suffix without a dot boundary": "https://evilnotify.windows.com/x",
    "bare suffix domain": "https://notify.windows.com/x",
    "userinfo pointing elsewhere": "https://fcm.googleapis.com@evil.example/x",
    "userinfo on a real host": "https://user:pass@fcm.googleapis.com/x",
    "non-default port": "https://fcm.googleapis.com:8443/x",
    "unparseable port": "https://fcm.googleapis.com:abc/x",
    "no scheme": "fcm.googleapis.com/fcm/send/x",
    "no host": "https:///x",
    "empty": "",
    # Parser differentials: urlsplit (the check) and urllib3 (what requests
    # actually connects to) disagree on these. urlsplit reads the host as
    # `...notify.windows.com`; urllib3 treats the backslash as the start of the
    # path and connects to 169.254.169.254.
    "backslash before an allowed suffix": (
        "https://169.254.169.254" + BACKSLASH + ".notify.windows.com/x"
    ),
    "backslash before an apple suffix": (
        "https://transaction-service:8000" + BACKSLASH + "x.push.apple.com/"
    ),
    "tab in the host": "https://evil.exa\tmple.notify.windows.com/x",
    "newline in the host": "https://evil.example\n.notify.windows.com/x",
    "space in the host": "https://evil.example .notify.windows.com/x",
    "percent-encoding in the host": "https://evil.example%2f.notify.windows.com/x",
    "semicolon in the host": "https://evil.example;.notify.windows.com/x",
    "non-ascii lookalike host": "https://ｆｃｍ.googleapis.com/x",
    "leading space": " https://fcm.googleapis.com/x",
}


@pytest.mark.parametrize("endpoint", ALLOWED.values(), ids=ALLOWED.keys())
def test_browser_push_services_are_allowed(endpoint: str) -> None:
    assert is_allowed_push_endpoint(endpoint) is True


@pytest.mark.parametrize("endpoint", REFUSED.values(), ids=REFUSED.keys())
def test_anything_else_is_refused(endpoint: str) -> None:
    assert is_allowed_push_endpoint(endpoint) is False


def _host_requests_connects_to(endpoint: str) -> str:
    """The host the SENDER will actually contact (pywebpush posts with requests)."""
    prepared = requests.Request("POST", endpoint).prepare().url or ""
    return (parse_url(prepared).host or "").rstrip(".").lower()


@pytest.mark.parametrize(
    "endpoint",
    [*ALLOWED.values(), *REFUSED.values()],
    ids=[*ALLOWED.keys(), *REFUSED.keys()],
)
def test_an_allowed_endpoint_is_sent_to_the_host_that_was_checked(endpoint: str) -> None:
    """Whatever the check accepts, requests must connect to an allowed push
    host. This is what catches a disagreement between the two URL parsers."""
    if not is_allowed_push_endpoint(endpoint):
        return
    host = _host_requests_connects_to(endpoint)
    assert is_allowed_push_endpoint(f"https://{host}/"), host

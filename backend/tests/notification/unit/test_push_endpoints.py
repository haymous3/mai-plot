"""Which Web Push endpoints the notification worker may POST to (SCRUM-257).

The endpoint is chosen by the browser, but it reaches us as a string in a
request body, so anyone signed in could register any URL and have the worker
POST to it (blind SSRF): cloud metadata, other services on the private network.
Only the browsers' own push services are real endpoints.
"""

from __future__ import annotations

import pytest

from maiplot.notification.push_endpoints import is_allowed_push_endpoint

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
}


@pytest.mark.parametrize("endpoint", ALLOWED.values(), ids=ALLOWED.keys())
def test_browser_push_services_are_allowed(endpoint: str) -> None:
    assert is_allowed_push_endpoint(endpoint) is True


@pytest.mark.parametrize("endpoint", REFUSED.values(), ids=REFUSED.keys())
def test_anything_else_is_refused(endpoint: str) -> None:
    assert is_allowed_push_endpoint(endpoint) is False

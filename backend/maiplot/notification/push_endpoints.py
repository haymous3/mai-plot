"""Which Web Push endpoints the notification worker may contact (SCRUM-257).

A push endpoint is minted by the browser's push service, but it reaches us as a
string in a request body. Without this check any signed-in user could register
any URL and have the worker POST to it (blind SSRF): cloud metadata, Redis,
other services on the private network.

Checked twice: at registration (`schemas/push.py`), and again before every send
(`services/push_send.py`), because rows stored before this check existed, or
written straight to the table, never went through the first one.
"""

from __future__ import annotations

from urllib.parse import urlsplit

# Hosts that ARE a browser push service.
_PUSH_HOSTS = frozenset(
    {
        "fcm.googleapis.com",  # Chrome, Opera, Samsung Internet, other Chromium browsers
        "updates.push.services.mozilla.com",  # Firefox
        "web.push.apple.com",  # Safari (macOS 13+, iOS/iPadOS 16.4+)
    }
)

# Push services that hand out per-region subdomains. Dot-anchored, so
# `evilnotify.windows.com` and `notify.windows.com.evil.example` do not match.
_PUSH_HOST_SUFFIXES = (
    ".notify.windows.com",  # Edge on Windows (WNS), e.g. wns2-par02p.notify.windows.com
    ".push.apple.com",  # Apple documents *.push.apple.com for web push
)


def is_allowed_push_endpoint(endpoint: str) -> bool:
    """True only for an https URL on a browser push service's own host."""
    try:
        parts = urlsplit(endpoint)
        port = parts.port  # raises ValueError for a non-numeric/out-of-range port
    except ValueError:
        return False
    if parts.scheme != "https" or port not in (None, 443):
        return False
    # Push endpoints never carry credentials; a userinfo part is only ever a
    # way to make the URL read as one host while it goes to another.
    if parts.username is not None or parts.password is not None:
        return False
    host = (parts.hostname or "").rstrip(".").lower()
    return host in _PUSH_HOSTS or host.endswith(_PUSH_HOST_SUFFIXES)

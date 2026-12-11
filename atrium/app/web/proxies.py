"""A warning when proxy headers arrive from a peer the server does not believe (issue 199).

`serve` takes X-Forwarded-For only from `[server] trusted_proxies` (issue 177; empty = 127.0.0.1 and
::1). A proxy on another address that is not listed reaches the console as itself: every visitor
then has the proxy's address, and five failed sign-ins from anyone lock everyone out for ten
minutes (ADR-006 ①). The console cannot tell such a proxy from a client that sends the header
itself, so it changes nothing — it says so in the server log, once per address, naming the setting.

The check is on what uvicorn did, not on the setting: when the peer is believed, the request's
client is the address taken from X-Forwarded-For, so it is one of the header's hops; when it is
not, the client is the peer and the header is ignored. A `Forwarded` or `X-Real-IP` header without
X-Forwarded-For is ignored by uvicorn whoever sends it, so it is reported too.
"""

import logging
from collections.abc import Mapping

FORWARDED_FOR = "x-forwarded-for"
PROXY_HEADERS = (FORWARDED_FOR, "forwarded", "x-real-ip")
WARNED_ADDRESSES = 16  # at most this many addresses are reported, so the log cannot be flooded
# the server's own log stream, next to uvicorn's start-up lines
LOGGER = logging.getLogger("uvicorn.error")
WARNING = (
    "requests from %s carry proxy headers that are not used, so every visitor behind it looks "
    "like %s to the sign-in limit and five failed sign-ins lock everyone out. If a proxy at that "
    "address forwards to Atrium, add it to [server] trusted_proxies and have it send "
    "X-Forwarded-For. If nothing sits in front, a client is sending the header itself and it is "
    "ignored."
)


def forwarding_ignored(headers: Mapping[str, str], client: str | None) -> bool:
    """True when the request carries proxy headers but its address did not come from them."""
    if client is None or not any(name in headers for name in PROXY_HEADERS):
        return False
    hops = [hop.strip() for hop in headers.get(FORWARDED_FOR, "").split(",")]
    return client not in hops


class ForwardingWatch:
    """Logs `WARNING` the first time each address sends proxy headers that are not used."""

    def __init__(self) -> None:
        self._warned: set[str] = set()

    def check(self, headers: Mapping[str, str], client: str | None) -> None:
        if client is None or client in self._warned or len(self._warned) >= WARNED_ADDRESSES:
            return
        if forwarding_ignored(headers, client):
            self._warned.add(client)
            LOGGER.warning(WARNING, client, client)

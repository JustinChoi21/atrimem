"""Which redirect URIs an OAuth client may register and use (ADR-006 ⑤ · REQ-082).

Only three kinds: the Claude web connector's callback, the ChatGPT connector's callbacks, and a
loopback address on any port (native clients such as Claude Code listen on a port they pick at run
time — RFC 8252 §7.3). Anything else is refused at registration, so a code can never be sent to a
third site.

ChatGPT sends its stable callback when the authorization server supports RFC 9207 issuer
identification, and otherwise a per-connector `…/connector/oauth/{callback_id}` (OpenAI Apps SDK,
"Authentication"). Atrium does not advertise RFC 9207, so the per-connector form is the one in use;
both are allowed so the connection survives either choice (#63).
"""

import re
from collections.abc import Iterable
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit, urlunsplit

CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
CHATGPT_CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"
WEB_REDIRECT_URIS = frozenset({CLAUDE_CALLBACK, CHATGPT_CALLBACK})
# One opaque path segment after the fixed prefix — no query, fragment, port or user info.
CHATGPT_CONNECTOR_CALLBACK = re.compile(
    r"https://chatgpt\.com/connector/oauth/[A-Za-z0-9_-]{1,128}"
)
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
LOOPBACK_SCHEME = "http"  # RFC 8252 §7.3 — a loopback listener has no certificate


def _split(uri: str) -> SplitResult | None:
    try:
        parts = urlsplit(uri)
        parts.port  # noqa: B018 — raises ValueError on a malformed port
    except ValueError:
        return None
    return parts


def is_loopback(uri: str) -> bool:
    """`http://127.0.0.1` · `[::1]` · `localhost` on any port, without user info or fragment."""
    parts = _split(uri)
    if parts is None or parts.scheme != LOOPBACK_SCHEME or parts.fragment:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    return parts.hostname in LOOPBACK_HOSTS


def is_chatgpt_connector(uri: str) -> bool:
    """ChatGPT's per-connector callback `https://chatgpt.com/connector/oauth/{callback_id}`."""
    return CHATGPT_CONNECTOR_CALLBACK.fullmatch(uri) is not None


def redirect_allowed(uri: str) -> bool:
    """May a client register this redirect URI?"""
    return uri in WEB_REDIRECT_URIS or is_chatgpt_connector(uri) or is_loopback(uri)


def redirect_origin(uri: str) -> str | None:
    """`scheme://host[:port]` of a redirect URI a client may use, else None. Built from the parsed
    parts — a fixed host and a numeric port — never copied from the URI text (issue #37)."""
    if not redirect_allowed(uri):
        return None
    parts = urlsplit(uri)
    host = parts.hostname
    if host is None:
        return None
    if ":" in host:  # IPv6 loopback
        host = f"[{host}]"
    port = "" if parts.port is None else f":{parts.port}"
    return f"{parts.scheme}://{host}{port}"


def _portless(uri: str) -> tuple[str, str | None, str, str] | None:
    parts = _split(uri)
    if parts is None:
        return None
    return parts.scheme, parts.hostname, parts.path or "/", parts.query


def redirect_matches(registered: Iterable[str], requested: str) -> bool:
    """Is `requested` one of the registered URIs? Loopback URIs match on everything but the port."""
    listed = tuple(registered)
    if requested in listed:
        return True
    if not is_loopback(requested):
        return False
    wanted = _portless(requested)
    return any(is_loopback(uri) and _portless(uri) == wanted for uri in listed)


def same_resource(given: str, expected: str) -> bool:
    """Does an RFC 8707 `resource` name this server's MCP endpoint? Case of scheme and host and a
    trailing slash do not matter."""
    a, b = _split(given), _split(expected)
    if a is None or b is None or a.query or a.fragment:
        return False
    return (a.scheme.lower(), a.netloc.lower(), a.path.rstrip("/")) == (
        b.scheme.lower(),
        b.netloc.lower(),
        b.path.rstrip("/"),
    )


def with_query(uri: str, params: dict[str, str | None]) -> str:
    """`uri` with `params` added to its query (RFC 6749 §4.1.2), leaving out the None ones."""
    parts = urlsplit(uri)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query += [(k, v) for k, v in params.items() if v is not None]
    return urlunsplit(parts._replace(query=urlencode(query)))

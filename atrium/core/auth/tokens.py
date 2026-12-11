"""Random tokens and hashes (REQ-009): the holder keeps the token, the table its SHA-256."""

import hashlib
import secrets

TOKEN_BYTES = 32


def new_token() -> str:
    """32 random bytes, URL-safe — for session cookies and one-time links."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

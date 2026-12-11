"""Password hashing with `hashlib.scrypt` (ADR-006 ① — n=2^14 · r=8 · p=1, 16-byte salt).

The stored form names its own parameters (`scrypt$n$r$p$salt$hash`), so a later change of cost can
still verify old hashes. Comparison is constant-time.
"""

import hashlib
import hmac
import secrets

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
HASH_BYTES = 32
SCHEME = "scrypt"
_FIELDS = 6
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 256  # bounds the work an attacker can make one request cost
# Memory scrypt needs is 128·n·r bytes; give it headroom over OpenSSL's 32 MiB default.
_MAXMEM = 64 * 1024 * 1024


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=_MAXMEM, dklen=HASH_BYTES
    )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(SALT_BYTES)
    digest = _derive(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"{SCHEME}${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Whether `password` matches `stored`. A malformed stored value never matches."""
    parts = stored.split("$")
    if len(parts) != _FIELDS or parts[0] != SCHEME:
        return False
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt, expected = bytes.fromhex(parts[4]), bytes.fromhex(parts[5])
    except ValueError:
        return False
    if len(password) > MAX_PASSWORD_LENGTH:
        return False
    return hmac.compare_digest(_derive(password, salt, n, r, p), expected)


# A hash of nothing anyone knows: sign-in checks it when the email is unknown, so a wrong email
# takes as long as a wrong password and does not reveal who has an account.
DECOY_HASH = hash_password(secrets.token_urlsafe(SALT_BYTES))


def password_problem(password: str) -> str | None:
    """None when `password` is acceptable, else a short reason code."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return "too_short"
    if len(password) > MAX_PASSWORD_LENGTH:
        return "too_long"
    if not password.strip():
        return "too_short"
    return None

"""Password hashing (ADR-006 ① · REQ-009): scrypt n=2^14 · r=8 · p=1 with a 16-byte salt."""

from auth_samples import synthetic_password

from atrium.core.auth.passwords import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    hash_password,
    password_problem,
    verify_password,
)
from atrium.core.auth.tokens import new_token, token_hash


def test_the_stored_form_names_scrypt_and_the_design_parameters() -> None:
    scheme, n, r, p, salt, digest = hash_password(synthetic_password()).split("$")
    assert (scheme, n, r, p) == ("scrypt", "16384", "8", "1")
    assert len(bytes.fromhex(salt)) == 16
    assert len(bytes.fromhex(digest)) == 32


def test_the_right_password_verifies_and_a_wrong_one_does_not() -> None:
    stored = hash_password(synthetic_password("right"))
    assert verify_password(synthetic_password("right"), stored)
    assert not verify_password(synthetic_password("wrong"), stored)


def test_the_same_password_hashes_differently_each_time() -> None:
    password = synthetic_password()
    assert hash_password(password) != hash_password(password)


def test_a_malformed_stored_value_never_verifies() -> None:
    for stored in ("", "plain", "scrypt$1$2$3$zz$zz", "md5$1$1$1$00$00"):
        assert not verify_password(synthetic_password(), stored)


def test_password_length_rules() -> None:
    assert password_problem("x" * (MIN_PASSWORD_LENGTH - 1)) == "too_short"
    assert password_problem(" " * MIN_PASSWORD_LENGTH) == "too_short"
    assert password_problem("x" * (MAX_PASSWORD_LENGTH + 1)) == "too_long"
    assert password_problem(synthetic_password()) is None


def test_tokens_are_random_and_stored_as_sha256() -> None:
    first, second = new_token(), new_token()
    assert first != second and len(first) >= 43  # 32 bytes, URL-safe base64
    assert len(token_hash(first)) == 64 and token_hash(first) != first

"""Refusals name i18n keys only (ADR-008 ①) — every field error code in the code is declared.

The en catalog (I-04) must hold `ui_keys(registry)` and `message_keys()`; this test keeps the
declared code lists equal to what `atrium/core/service` and `atrium/core/domain` actually raise.
"""

import re
from pathlib import Path

from atrium.core.registry.keys import VALIDATION_CODES
from atrium.core.service.errors import SERVICE_VALIDATION_CODES, RejectCode, message_keys

REPO_ROOT = Path(__file__).resolve().parent.parent
_FIELD_ERROR = re.compile(r'FieldError\(\s*[^,]+,\s*"(?P<code>[a-z_]+)"')
_SCANNED = ("atrium/core/service", "atrium/core/domain")


def _raised_codes() -> set[str]:
    codes: set[str] = set()
    for directory in _SCANNED:
        for path in (REPO_ROOT / directory).rglob("*.py"):
            codes |= {m["code"] for m in _FIELD_ERROR.finditer(path.read_text(encoding="utf-8"))}
    return codes


def test_every_raised_field_error_code_is_declared() -> None:
    declared = set(VALIDATION_CODES) | set(SERVICE_VALIDATION_CODES)
    raised = _raised_codes()
    assert {"sensitive", "duplicate", "required"} <= raised  # the scan sees the code
    assert raised - declared == set()


def test_every_rejection_code_has_a_message_key() -> None:
    assert {f"rejection.{code.value}" for code in RejectCode} <= message_keys()

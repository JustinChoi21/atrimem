"""Typed, problem-collecting access to one TOML table.

Every lookup records what is wrong (`section.key: reason`) instead of stopping at the first error,
so a bad config file is reported in one go. Keys the reader was never asked about are unknown keys.
"""

import re
from collections.abc import Callable, Mapping
from typing import TypeVar, cast

T = TypeVar("T")


class _Required:
    """Sentinel default: the key must be present."""


REQUIRED = _Required()


class SectionReader:
    def __init__(self, section: str, data: Mapping[str, object], problems: list[str]) -> None:
        self._section = section
        self._data = data
        self._problems = problems
        self._seen: set[str] = set()

    @property
    def problems(self) -> list[str]:
        return self._problems

    def raw(self, key: str) -> object | None:
        """The value as written (None when absent), for shapes the typed getters do not cover."""
        self._seen.add(key)
        return self._data.get(key)

    def problem(self, key: str, reason: str) -> None:
        self._problems.append(f"{self._section}.{key}: {reason}")

    def _get(self, key: str, default: T | _Required, kind: type, fallback: T) -> T:
        self._seen.add(key)
        if key not in self._data:
            if isinstance(default, _Required):
                self.problem(key, "is required")
                return fallback
            return default
        value = self._data[key]
        # bool is a subclass of int — a number field must not accept true/false.
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            self.problem(key, f"must be a {kind.__name__}, got {type(value).__name__}")
            return fallback
        return cast(T, value)  # isinstance-checked against `kind` above

    def string(
        self,
        key: str,
        default: str | _Required = REQUIRED,
        *,
        choices: tuple[str, ...] = (),
        pattern: re.Pattern[str] | None = None,
        check: Callable[[str], str | None] | None = None,
    ) -> str:
        value = self._get(key, default, str, "")
        if key not in self._data:
            return value
        if choices and value not in choices:
            self.problem(key, f"must be one of {', '.join(choices)}; got {value!r}")
        elif pattern is not None and not pattern.fullmatch(value):
            self.problem(key, f"has the wrong form: {value!r}")
        elif check is not None and (reason := check(value)) is not None:
            self.problem(key, reason)
        return value

    def boolean(self, key: str, default: bool) -> bool:
        return self._get(key, default, bool, default)

    def integer(self, key: str, default: int, *, minimum: int, maximum: int) -> int:
        value = self._get(key, default, int, default)
        if not minimum <= value <= maximum:
            self.problem(key, f"must be between {minimum} and {maximum}; got {value}")
        return value

    def number(self, key: str, default: float, *, minimum: float, maximum: float) -> float:
        """An integer or a decimal (`4` or `2.5`) — not true/false — within the bounds."""
        self._seen.add(key)
        if key not in self._data:
            return default
        value = self._data[key]
        if not isinstance(value, int | float) or isinstance(value, bool):
            self.problem(key, f"must be a number, got {type(value).__name__}")
            return default
        if not minimum <= value <= maximum:  # also refuses nan; inf is beyond any maximum
            self.problem(key, f"must be between {minimum:g} and {maximum:g}; got {value}")
            return default
        return float(value)

    def string_list(self, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
        value = self._get(key, list(default), list, list(default))
        if not all(isinstance(item, str) for item in value):
            self.problem(key, "must be a list of strings")
            return default
        if len(set(value)) != len(value):
            self.problem(key, "has duplicate entries")
        return tuple(value)

    def finish(self) -> None:
        """Report keys this section does not define (typos would otherwise be silently ignored)."""
        for key in sorted(set(self._data) - self._seen):
            self.problem(key, "is not a known setting")

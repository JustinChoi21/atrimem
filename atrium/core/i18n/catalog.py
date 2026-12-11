"""Key → text catalogs per locale (ADR-008 ①~④).

`en` is canonical and holds every key. A key missing from another locale falls back to `en`, so a
screen never breaks; a key missing from `en` renders as the key itself and the catalog tests fail.
Placeholders are `{name}`; plurals are `.one` / `.other` sub-keys chosen by the `count` parameter.
User-entered data is never passed through the catalog (ADR-008 ⑥).
"""

import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_LOCALE = "en"
LOCALES = ("en", "ko")
PLURAL_ONE = "one"
PLURAL_OTHER = "other"
_COUNT = "count"


class CatalogError(ValueError):
    """A catalog file is missing, not valid TOML or holds a non-text value."""


def flatten(table: Mapping[str, object], prefix: str = "") -> dict[str, str]:
    """Nested TOML tables → dotted keys. Every leaf must be a string."""
    flat: dict[str, str] = {}
    for name, value in table.items():
        key = f"{prefix}{name}"
        if isinstance(value, Mapping):
            flat |= flatten(value, f"{key}.")
        elif isinstance(value, str):
            flat[key] = value
        else:
            raise CatalogError(f"{key}: must be text, got {type(value).__name__}")
    return flat


class _Params(dict[str, object]):
    """Leaves an unknown `{name}` as it is instead of failing the whole page."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


@dataclass(frozen=True, slots=True)
class Catalog:
    messages: Mapping[str, Mapping[str, str]]  # locale → key → text

    def keys(self, locale: str = DEFAULT_LOCALE) -> frozenset[str]:
        return frozenset(self.messages.get(locale, {}))

    def _lookup(self, locale: str, key: str) -> str | None:
        for candidate in (locale, DEFAULT_LOCALE):
            text = self.messages.get(candidate, {}).get(key)
            if text is not None:
                return text
        return None

    def text(self, locale: str, key: str, params: Mapping[str, object] | None = None) -> str:
        """The message for `key` in `locale` (falling back to en), with `{name}` filled in."""
        values = _Params(params or {})
        found = None
        if _COUNT in values:
            form = PLURAL_ONE if values[_COUNT] == 1 else PLURAL_OTHER
            found = self._lookup(locale, f"{key}.{form}")
        if found is None:
            found = self._lookup(locale, key)
        if found is None:
            return key
        return found.format_map(values)


def load_catalog(directory: Path, locales: Iterable[str] = LOCALES) -> Catalog:
    """Read `<locale>.toml` for each locale from `directory`."""
    messages: dict[str, dict[str, str]] = {}
    for locale in locales:
        path = directory / f"{locale}.toml"
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise CatalogError(f"{path}: file not found") from None
        except tomllib.TOMLDecodeError as exc:
            raise CatalogError(f"{path}: not valid TOML: {exc}") from exc
        messages[locale] = flatten(raw)
    return Catalog(messages)


def parse_accept_language(header: str | None) -> tuple[str, ...]:
    """Primary language tags of an `Accept-Language` header, most preferred first."""
    if not header:
        return ()
    weighted: list[tuple[float, int, str]] = []
    for index, part in enumerate(header.split(",")):
        tag, _, rest = part.strip().partition(";")
        weight = 1.0
        if rest.strip().startswith("q="):
            try:
                weight = float(rest.strip()[2:])
            except ValueError:
                weight = 0.0
        if tag and weight > 0:
            weighted.append((-weight, index, tag.split("-")[0].lower()))
    return tuple(tag for _, _, tag in sorted(weighted))


def choose_locale(
    user: str | None = None,
    company: str | None = None,
    accepted: Iterable[str] = (),
) -> str:
    """Signed in: user preference > company default > en (ADR-008 ③).

    Before sign-in there is no user; pass the browser's `Accept-Language` tags instead, and they
    come before the company default.
    """
    for candidate in (user, *accepted, company):
        if candidate in LOCALES:
            return candidate
    return DEFAULT_LOCALE

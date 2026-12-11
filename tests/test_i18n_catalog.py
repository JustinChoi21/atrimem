"""atrium/core/i18n — catalog lookup, English fallback, plurals and locale choice (ADR-008)."""

from pathlib import Path

import pytest

from atrium.core.i18n import (
    Catalog,
    CatalogError,
    choose_locale,
    flatten,
    load_catalog,
    parse_accept_language,
)

CATALOG = Catalog(
    {
        "en": {
            "greet": "Hello {name}",
            "only_en": "English only",
            "items.one": "{count} item",
            "items.other": "{count} items",
        },
        "ko": {"greet": "안녕하세요 {name}", "items.one": "{count}개", "items.other": "{count}개"},
    }
)


def test_text_fills_placeholders_in_the_chosen_locale() -> None:
    assert CATALOG.text("ko", "greet", {"name": "Dana"}) == "안녕하세요 Dana"


def test_a_key_missing_in_korean_falls_back_to_english() -> None:
    assert CATALOG.text("ko", "only_en") == "English only"


def test_a_key_missing_everywhere_renders_as_the_key() -> None:
    assert CATALOG.text("en", "no.such.key") == "no.such.key"


def test_count_picks_the_plural_form() -> None:
    assert CATALOG.text("en", "items", {"count": 1}) == "1 item"
    assert CATALOG.text("en", "items", {"count": 3}) == "3 items"


def test_an_unknown_placeholder_is_left_as_written() -> None:
    assert CATALOG.text("en", "greet") == "Hello {name}"


def test_flatten_turns_tables_into_dotted_keys_and_rejects_non_text() -> None:
    assert flatten({"a": {"b": "x", "c": {"d": "y"}}}) == {"a.b": "x", "a.c.d": "y"}
    with pytest.raises(CatalogError, match=r"a\.n"):
        flatten({"a": {"n": 3}})


def test_load_catalog_reports_a_missing_file(tmp_path: Path) -> None:
    (tmp_path / "en.toml").write_text('k = "v"\n', encoding="utf-8")
    with pytest.raises(CatalogError, match=r"ko\.toml"):
        load_catalog(tmp_path)


def test_signed_in_locale_is_user_then_company_then_english() -> None:
    assert choose_locale("ko", "en") == "ko"
    assert choose_locale(None, "ko") == "ko"
    assert choose_locale("fr", None) == "en"


def test_before_sign_in_the_browser_language_comes_before_the_company_default() -> None:
    accepted = parse_accept_language("fr-FR;q=0.9, ko-KR, en;q=0.5")
    assert accepted == ("ko", "fr", "en")
    assert choose_locale(None, "en", accepted) == "ko"
    assert choose_locale(None, "ko", parse_accept_language("de, fr;q=0.8")) == "ko"


def test_accept_language_ignores_zero_weight_and_garbage() -> None:
    assert parse_accept_language("ko;q=0, en;q=abc") == ()
    assert parse_accept_language(None) == ()

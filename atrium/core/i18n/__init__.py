"""Message catalogs and locale choice (ADR-008). stdlib only (`tomllib`)."""

from atrium.core.i18n.catalog import (
    DEFAULT_LOCALE,
    LOCALES,
    Catalog,
    CatalogError,
    choose_locale,
    flatten,
    load_catalog,
    parse_accept_language,
)

__all__ = [
    "DEFAULT_LOCALE",
    "LOCALES",
    "Catalog",
    "CatalogError",
    "choose_locale",
    "flatten",
    "load_catalog",
    "parse_accept_language",
]

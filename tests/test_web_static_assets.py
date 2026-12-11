"""Versioned static files (issue 137): every link carries the file's content version, a versioned
request is cached for good, anything else revalidates — no deploy serves stale CSS or JS."""

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from web_samples import DANA

from atrium.app.web.assets import (
    IMMUTABLE,
    REVALIDATE,
    STATIC_DIR,
    VERSION_LENGTH,
    StaticAssets,
    static_assets,
)
from atrium.app.web.templates import Renderer
from atrium.core.i18n import Catalog

MakeClient = Callable[..., TestClient]
_LINK = re.compile(r'(?:href|src)="(/static/[^"]*)"')
_VERSIONED = re.compile(rf"/static/(?P<name>[^?\"]+)\?v=(?P<v>[0-9a-f]{{{VERSION_LENGTH}}})")


def _static_links(html: str) -> list[str]:
    return _LINK.findall(html)


def test_a_static_url_carries_a_short_hash_of_the_file(tmp_path: Path) -> None:
    (tmp_path / "app.css").write_text("body { margin: 0; }", encoding="utf-8")
    url = StaticAssets(tmp_path).url("app.css")
    assert _VERSIONED.fullmatch(url), url


def test_the_version_changes_when_the_file_changes(tmp_path: Path) -> None:
    css = tmp_path / "app.css"
    css.write_text("body { margin: 0; }", encoding="utf-8")
    before = StaticAssets(tmp_path).url("app.css")
    assert StaticAssets(tmp_path).url("app.css") == before  # same bytes, same URL
    css.write_text("body { margin: 1px; }", encoding="utf-8")
    assert StaticAssets(tmp_path).url("app.css") != before


def test_a_name_with_no_file_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(LookupError):
        StaticAssets(tmp_path).url("missing.css")


def test_templates_link_through_the_renderers_versions(tmp_path: Path, catalog: Catalog) -> None:
    (tmp_path / "app.css").write_text("a {}", encoding="utf-8")
    assets = StaticAssets(tmp_path)
    renderer = Renderer(catalog, assets=assets)
    html = renderer.env.from_string("<link href=\"{{ static_url('app.css') }}\">").render()
    assert html == f'<link href="{assets.url("app.css")}">'


def test_every_static_file_has_a_version_and_the_server_shares_them() -> None:
    files = {p.name for p in STATIC_DIR.iterdir() if p.is_file()}
    assert set(static_assets().versions) == files
    assert static_assets() is static_assets()  # computed once per process


@pytest.mark.integration
@pytest.mark.parametrize("path", ["/", "/login", "/no/such/page"])
def test_every_static_link_in_rendered_html_is_versioned(
    make_client: MakeClient, path: str
) -> None:
    signed_in = None if path == "/login" else DANA
    html = make_client(signed_in).get(path).text
    links = _static_links(html)
    assert links, path
    for link in links:
        match = _VERSIONED.fullmatch(link)
        assert match, link
        assert static_assets().versions[match["name"]] == match["v"]


@pytest.mark.integration
def test_a_versioned_request_is_cached_for_good(make_client: MakeClient) -> None:
    response = make_client().get(static_assets().url("app.css"))
    assert response.status_code == 200
    assert response.headers["cache-control"] == IMMUTABLE == "public, max-age=31536000, immutable"


@pytest.mark.integration
@pytest.mark.parametrize("query", ["", "?v=0123456789ab", "?v="])
def test_an_unversioned_or_stale_request_revalidates(make_client: MakeClient, query: str) -> None:
    response = make_client().get(f"/static/app.css{query}")
    assert response.status_code == 200
    assert response.headers["cache-control"] == REVALIDATE == "no-cache"
    assert response.headers["etag"]  # what the browser revalidates with


@pytest.mark.integration
def test_a_revalidation_keeps_the_cache_header(make_client: MakeClient) -> None:
    client = make_client()
    etag = client.get("/static/tokens.css").headers["etag"]
    again = client.get("/static/tokens.css", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.headers["cache-control"] == REVALIDATE


@pytest.mark.integration
def test_the_manifests_icons_are_served_and_revalidate(make_client: MakeClient) -> None:
    client = make_client()
    for icon in ("capture-icon-192.png", "capture-icon-512.png"):
        response = client.get(f"/static/{icon}")
        assert response.status_code == 200
        assert response.headers["cache-control"] == REVALIDATE

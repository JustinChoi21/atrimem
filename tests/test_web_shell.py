"""The console shell page (SCREENS §2 · ADR-007 ⑤ · ADR-008): sidebar, locale, theme, rail."""

from collections.abc import Callable

import pytest
from starlette.testclient import TestClient
from web_samples import DANA, SAM

from atrium.app.web.assets import static_assets

pytestmark = pytest.mark.integration
MakeClient = Callable[..., TestClient]


def test_the_shell_draws_only_built_screens_with_home_active(make_client: MakeClient) -> None:
    html = make_client(DANA).get("/").text
    assert '<a class="nav-link" href="/" aria-current="page"' in html
    assert 'href="/people"' not in html  # People is on, but its screen comes with I-06
    assert "nav-group" not in html
    assert "Dana Example" in html and "Example Co" in html


def test_the_shell_has_the_mobile_top_bar_drawer_and_collapse_form(make_client: MakeClient) -> None:
    html = make_client(DANA).get("/").text
    assert 'data-drawer-toggle aria-controls="sidebar"' in html
    assert 'class="scrim" data-drawer-close' in html
    assert 'action="/nav/collapse" data-nav-collapse' in html
    assert f'<script src="{static_assets().url("console.js")}" defer></script>' in html
    assert "<script>" not in html and "style=" not in html  # CSP: no inline script or style


def test_help_opens_three_lines_from_the_catalog(make_client: MakeClient) -> None:
    html = make_client(DANA).get("/").text
    assert '<details class="help">' in html
    assert html.count("<p>", html.index("help-body")) >= 3


def test_a_korean_member_sees_korean_with_the_lang_attribute(make_client: MakeClient) -> None:
    html = make_client(SAM).get("/").text
    assert '<html lang="ko"' in html
    assert "아직 아무것도 없습니다" in html


def test_the_company_default_language_applies_without_a_profile_choice(
    make_client: MakeClient,
) -> None:
    html = make_client(DANA, default_locale="ko").get("/").text
    assert '<html lang="ko"' in html


def test_before_sign_in_the_error_screen_follows_the_browser_language(
    make_client: MakeClient,
) -> None:
    response = make_client().get("/", headers={"Accept-Language": "ko-KR,ko;q=0.9"})
    assert response.status_code == 401
    assert "로그인이 필요합니다" in response.text


def test_pages_are_not_cached_and_light_is_the_default_theme(make_client: MakeClient) -> None:
    response = make_client(DANA).get("/")
    assert response.headers["cache-control"] == "no-store"
    assert 'data-theme="light"' in response.text


# -- the build line (issue 174) -------------------------------------------------------------------
BUILD_COMMIT = "311bca6" + "0" * 33


def test_signed_in_pages_show_the_version_and_short_commit_with_the_full_one_as_title(
    make_client: MakeClient,
) -> None:
    html = make_client(DANA, commit=BUILD_COMMIT).get("/").text
    assert '<span class="build-text" title="Commit ' + BUILD_COMMIT + '">' in html
    assert '<span class="visually-hidden">Build: </span>v0.0.0-test · 311bca6</span></p>' in html
    korean = make_client(SAM, commit=BUILD_COMMIT).get("/").text
    assert 'title="커밋 ' + BUILD_COMMIT + '"' in korean and ">빌드: </span>" in korean


def test_without_a_known_commit_the_line_shows_the_version_alone(make_client: MakeClient) -> None:
    html = make_client(DANA).get("/").text
    line = '<span class="build-text"><span class="visually-hidden">Build: </span>v0.0.0-test</span>'
    assert line in html


def test_an_unknown_version_shows_the_commit_alone_and_nothing_known_draws_no_line(
    make_client: MakeClient,
) -> None:
    html = make_client(DANA, version="unknown", commit=BUILD_COMMIT).get("/").text
    assert '<span class="visually-hidden">Build: </span>311bca6</span>' in html
    assert "vunknown" not in html and "unknown ·" not in html
    assert "build-line" not in make_client(DANA, version="unknown").get("/").text


@pytest.mark.parametrize("path", ["/", "/login", "/invite/abc", "/no-such-page"])
def test_signed_out_pages_never_carry_the_version_or_commit(
    make_client: MakeClient, path: str
) -> None:
    html = make_client(commit=BUILD_COMMIT).get(path).text
    assert "0.0.0-test" not in html and "311bca6" not in html and "build-line" not in html

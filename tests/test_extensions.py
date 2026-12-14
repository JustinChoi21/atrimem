"""Extensions (ADR-017 addendum · #146): found through `atrium.extensions`, checked at start with
every reason at once, and adding a type, a config section and a command without core edits."""

import importlib
import sys
from collections.abc import Iterator
from dataclasses import replace
from importlib import metadata
from pathlib import Path

import pytest
from registry_samples import ORGANIZATION_TOML
from starlette.testclient import TestClient
from web_samples import SESSION_COOKIE, cookie_auth

import atrium.cli.main as cli
from atrium.app.extensions import ExtensionError, core_tables
from atrium.app.web.routes import REQ_010_PUBLIC, ROUTES, Access
from atrium.app.web.viewer import Viewer
from atrium.app.wiring import Assembled, assemble, discover_extensions, prepare, read_config
from atrium.core.config.datafolder import prepare_data_folder, write_example_config
from atrium.core.config.loader import ConfigError
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.extension import (
    EXTENSION_API,
    EXTENSION_GROUP,
    Command,
    ConfigSection,
    Extension,
    MenuItem,
    Route,
    RouteRequest,
    core_range,
    core_range_problem,
    version_tuple,
)
from atrium.core.registry import load_registry
from atrium.core.registry.keys import ui_keys
from atrium.core.registry.mcp import describe_schema

FIXTURES = Path(__file__).resolve().parent / "fixtures"
VERSION = "0.1.0"  # the core version the refusal tests check against


def _sample() -> Extension:
    sys.path.insert(0, str(FIXTURES))
    try:
        module = importlib.import_module("sample_extension")
    finally:
        sys.path.remove(str(FIXTURES))
    extension = module.EXTENSION
    assert isinstance(extension, Extension)
    return extension


SAMPLE = _sample()


def _without_screens(extension: Extension) -> Extension:
    """The sample without its screens — for refusal tests about its other parts."""
    return replace(extension, templates_dir=None, locales_dir=None, menu=(), routes=())


@pytest.fixture
def installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The sample extension as if installed: a dist-info folder with its entry point, no install."""
    site = tmp_path / "site"
    info = site / "sample_extension-0.1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: sample-extension\nVersion: 0.1.0\n", encoding="utf-8"
    )
    (info / "entry_points.txt").write_text(
        f"[{EXTENSION_GROUP}]\nsample = sample_extension:EXTENSION\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(FIXTURES))
    monkeypatch.syspath_prepend(str(site))
    yield site


def _workspace(root: Path, config_extra: str = "") -> DataFolder:
    folder = DataFolder(root)
    prepare_data_folder(folder)
    write_example_config(folder)
    if config_extra:
        with folder.config_file.open("a", encoding="utf-8") as config:
            config.write(config_extra)
    return folder


def _set_types(folder: DataFolder, enabled: str) -> None:
    text = folder.config_file.read_text(encoding="utf-8")
    text = text.replace('enabled = ["page"]', f"enabled = {enabled}")
    folder.config_file.write_text(text, encoding="utf-8")


def _refusal(*extensions: Extension) -> list[str]:
    with pytest.raises(ExtensionError) as caught:
        prepare(extensions, cli.core_commands(), version=VERSION)
    return caught.value.problems


def _types_dir(tmp_path: Path, name: str, **files: str) -> Path:
    folder = tmp_path / name
    folder.mkdir()
    for stem, text in files.items():
        (folder / f"{stem}.toml").write_text(text, encoding="utf-8")
    return folder


# -- discovery -----------------------------------------------------------------------------------


def test_the_sample_is_found_through_the_real_entry_point_path(installed: Path) -> None:
    found = discover_extensions()
    assert [e.name for e in found] == ["sample"]
    assert found[0] is SAMPLE or found[0].types_dir == SAMPLE.types_dir


def test_without_extensions_nothing_is_found_and_the_platform_is_the_core() -> None:
    assert discover_extensions(lambda group: ()) == ()
    platform = prepare()
    assert platform.registry.names() == ("event", "page", "person", "task")
    assert (platform.extensions, platform.sections, platform.commands) == ((), (), ())
    assert platform.catalog is None  # the core's own, loaded at assembly


def _entry(name: str, value: str) -> metadata.EntryPoint:
    return metadata.EntryPoint(name, value, EXTENSION_GROUP)


FINE = Extension(name="fine")


def make_unnamed() -> Extension:
    return Extension(version="2.0")


def test_discovery_names_every_entry_point_it_cannot_use() -> None:
    entries = [
        _entry("broken", "no_such_extension_module:EXTENSION"),
        _entry("wrong", "string:ascii_lowercase"),
        _entry("fine", "test_extensions:FINE"),
    ]
    with pytest.raises(ExtensionError) as caught:
        discover_extensions(lambda group: entries if group == EXTENSION_GROUP else [])
    assert caught.value.problems == [
        "entry point 'broken' (no_such_extension_module:EXTENSION): cannot be loaded: "
        "ModuleNotFoundError: No module named 'no_such_extension_module'",
        "entry point 'wrong' (string:ascii_lowercase): gives str, not an atrium Extension",
    ]


def test_an_entry_point_may_give_a_factory_and_an_unnamed_extension_takes_its_name() -> None:
    entries = [_entry("made", "test_extensions:make_unnamed")]
    assert discover_extensions(lambda group: entries) == (Extension(name="made", version="2.0"),)


# -- what the sample adds, with no core edits -----------------------------------------------------


def test_the_sample_adds_its_type_section_and_command(tmp_path: Path) -> None:
    platform = prepare([SAMPLE], cli.core_commands(), version=VERSION)
    assert "organization" in platform.registry.names()
    assert platform.types.switchable == {"event", "page", "organization"}
    assert [s.name for s in platform.sections] == ["sample"]
    assert [c.name for c in platform.commands] == ["sample-hello"]
    folder = _workspace(tmp_path / "data", '\n[sample]\ngreeting = "Howdy"\n')
    _set_types(folder, '["page", "organization"]')
    config = read_config(folder.config_file, platform)
    assert config.types == {"page", "organization"}
    assert config.extensions["sample"].greeting == "Howdy"  # type: ignore[attr-defined]


def test_the_sample_type_is_served_and_described(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    _set_types(folder, '["page", "organization"]')
    platform = prepare([SAMPLE], cli.core_commands(), version=VERSION)
    assembled = assemble(folder, platform=platform)
    try:
        assert assembled.console.settings.type_routes["organization"] == "/organizations"
        described = describe_schema(assembled.service.active)
        assert "organization" in str(described)
        assert assembled.warnings == ()
    finally:
        assembled.service.conn.close()


def test_an_extension_section_problem_is_listed_with_the_cores(tmp_path: Path) -> None:
    platform = prepare([SAMPLE], cli.core_commands(), version=VERSION)
    folder = _workspace(tmp_path / "data", "\n[sample]\ngreting = 1\ngreeting = 2\n")
    with pytest.raises(ConfigError) as caught:
        read_config(folder.config_file, platform)
    assert caught.value.problems == [
        "sample: greting: is not a known setting",
        "sample: greeting: must be a non-empty string",
    ]


def test_without_the_extension_its_section_is_still_unknown(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data", '\n[sample]\ngreeting = "Hi"\n')
    with pytest.raises(ConfigError) as caught:
        read_config(folder.config_file, prepare())
    assert caught.value.problems == ["sample: is not a known section"]


def test_the_cli_runs_the_installed_extensions_command(
    installed: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _workspace(tmp_path / "data", '\n[sample]\ngreeting = "Howdy"\n')
    assert cli.main(["--data", str(folder.root), "sample-hello", "Ada"]) == cli.EXIT_OK
    assert capsys.readouterr().out == "Howdy, Ada (from data)\n"


def test_the_cli_reads_the_config_before_an_extension_command(
    installed: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _workspace(tmp_path / "data", "\n[sample]\nloud = true\n")
    assert cli.main(["--data", str(folder.root), "sample-hello", "Ada"]) == cli.EXIT_FAILED
    assert "sample: loud: is not a known setting" in capsys.readouterr().err


def test_without_extensions_the_cli_has_only_its_own_commands() -> None:
    assert "sample-hello" not in cli.core_commands()
    assert {"init", "serve", "backup", "lint", "import"} <= cli.core_commands()
    with pytest.raises(SystemExit):
        cli.main(["sample-hello", "Ada"], extensions=())


# -- refusals: every reason, at once --------------------------------------------------------------


def test_two_extensions_with_one_name_are_refused() -> None:
    assert _refusal(Extension(name="crm"), Extension(name="crm")) == [
        "extension 'crm': two installed extensions have this name"
    ]


def test_an_unusable_name_is_refused() -> None:
    assert _refusal(Extension(name="My-CRM")) == [
        "extension 'My-CRM': the name must match [a-z][a-z0-9_]*"
    ]


@pytest.mark.parametrize("api", [0, EXTENSION_API + 1])
def test_an_api_outside_the_cores_range_is_refused(api: int) -> None:
    assert _refusal(Extension(name="crm", version="3.0", api=api)) == [
        f"extension 'crm 3.0': written for extension API {api}; this core reads 1..{EXTENSION_API}"
    ]


@pytest.mark.parametrize(
    ("spec", "why"),
    [
        (">=0.2,<0.3", "requires_core '>=0.2,<0.3' does not include this core (0.1.0)"),
        (">=0.1", "requires_core '>=0.1' must be written as '>=X.Y,<X.Z'"),
        ("~=0.1", "requires_core '~=0.1' must be written as '>=X.Y,<X.Z'"),
        (">=0.2,<0.1", "requires_core '>=0.2,<0.1' is an empty range"),
    ],
)
def test_a_core_range_that_does_not_hold_is_refused(spec: str, why: str) -> None:
    assert _refusal(Extension(name="crm", requires_core=spec)) == [f"extension 'crm': {why}"]


def test_the_core_range_compares_numbers() -> None:
    assert core_range(">=0.1, <0.10") == ((0, 1), (0, 10))
    assert core_range_problem(">=0.1,<0.10", "0.9.3") is None
    assert core_range_problem(">=0.1,<0.2", "unknown") == (
        "requires_core '>=0.1,<0.2' cannot be checked: the core version is 'unknown'"
    )
    assert version_tuple("1.2") == (1, 2, 0)


def test_a_type_the_core_defines_is_refused(tmp_path: Path) -> None:
    person = (FIXTURES.parent.parent / "atrium/core/registry/types/person.toml").read_text()
    types = _types_dir(tmp_path, "crm", person=person)
    assert _refusal(Extension(name="crm", types_dir=types)) == [
        "extension 'crm': type 'person' is already defined by the core — an extension may define "
        "only reserved types nothing else defines"
    ]


def test_a_type_two_extensions_define_is_refused() -> None:
    other = replace(_without_screens(SAMPLE), name="crm", config_sections=(), commands=())
    assert _refusal(SAMPLE, other) == [
        "extension 'crm': type 'organization' is already defined by extension 'sample' — an "
        "extension may define only reserved types nothing else defines"
    ]


def test_an_unreserved_type_name_is_refused(tmp_path: Path) -> None:
    client = ORGANIZATION_TOML.replace('name = "organization"', 'name = "client"', 1)
    problems = _refusal(Extension(name="crm", types_dir=_types_dir(tmp_path, "crm", client=client)))
    assert problems == [
        "extension 'crm': client.toml: type.name: 'client' is not one of the thirteen types "
        "(ADR-013 ③)"
    ]


def test_a_type_on_a_core_table_or_path_is_refused(tmp_path: Path) -> None:
    clash = ORGANIZATION_TOML.replace('table = "organizations"', 'table = "commits"').replace(
        'route = "orgs"', 'route = "settings"'
    )
    types = _types_dir(tmp_path, "crm", organization=clash)
    assert _refusal(Extension(name="crm", types_dir=types)) == [
        "type 'organization': table 'commits' is a core table",
        "type 'organization': route '/settings' is a core path",
    ]


def test_two_extension_types_on_one_table_are_refused(tmp_path: Path) -> None:
    line = ORGANIZATION_TOML.replace('name = "organization"', 'name = "business_line"', 1)
    line = line.replace('prefix = "O"', 'prefix = "B"').replace('route = "orgs"', 'route = "lines"')
    types = _types_dir(tmp_path, "crm", organization=ORGANIZATION_TOML, business_line=line)
    assert _refusal(Extension(name="crm", types_dir=types)) == [
        "registry: table 'organizations' is used by more than one type (business_line, "
        "organization)"
    ]


def test_a_missing_types_folder_is_refused(tmp_path: Path) -> None:
    missing = tmp_path / "nowhere"
    assert _refusal(Extension(name="crm", types_dir=missing)) == [
        f"extension 'crm': types_dir {missing} is not a folder"
    ]


def _ignore(table: object) -> object:
    return table


def test_config_sections_taken_by_the_core_or_another_extension_are_refused() -> None:
    mine = Extension(name="crm", config_sections=(ConfigSection("mcp", _ignore),))
    twice = replace(_without_screens(SAMPLE), name="crm2", types_dir=None, commands=())
    assert _refusal(mine, SAMPLE, twice) == [
        "extension 'crm': config section 'mcp' is the core's",
        "extension 'crm2': config section 'sample' is also extension 'sample''s",
    ]


def _no_arguments(parser: object) -> None:
    del parser


def test_commands_taken_by_the_core_or_another_extension_are_refused() -> None:
    serve = Command("serve", _no_arguments, lambda context: 0)
    again = replace(_without_screens(SAMPLE), name="crm2", types_dir=None, config_sections=())
    assert _refusal(Extension(name="crm", commands=(serve,)), SAMPLE, again) == [
        "extension 'crm': command 'serve' is the core's",
        "extension 'crm2': command 'sample-hello' is also extension 'sample''s",
    ]


def _endpoint(request: RouteRequest) -> object:
    return request.not_found()


def test_routes_taken_by_the_core_or_another_extension_are_refused() -> None:
    login = Route("/login", "crm_login", _endpoint)
    named = Route("/crm/home", "home", _endpoint)
    mine = Route("/crm", "crm", _endpoint)
    problems = _refusal(
        Extension(name="crm", routes=(login, named, mine)), Extension(name="crm2", routes=(mine,))
    )
    assert problems == [
        "extension 'crm': route '/login' is the core's",
        "extension 'crm2': route '/crm' is also extension 'crm''s",
        "extension 'crm': route name 'home' is the core's",
        "extension 'crm2': route name 'crm' is also extension 'crm''s",
    ]


def test_every_reason_is_listed_at_once() -> None:
    bad = Extension(
        name="crm",
        api=EXTENSION_API + 1,
        requires_core=">=9.0,<9.1",
        commands=(Command("init", _no_arguments, lambda context: 0),),
    )
    assert _refusal(bad, Extension(name="crm")) == [
        "extension 'crm': written for extension API 2; this core reads 1..1",
        "extension 'crm': requires_core '>=9.0,<9.1' does not include this core (0.1.0)",
        "extension 'crm': two installed extensions have this name",
        "extension 'crm': command 'init' is the core's",
    ]


def test_the_cli_refuses_every_command_and_names_the_reasons(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broken = (Extension(name="crm", api=0), Extension(name="crm"))
    assert cli.main(["--version"], extensions=broken) == cli.EXIT_FAILED
    err = capsys.readouterr().err
    assert err.startswith("atrium: cannot start with these extensions:\n")
    assert "written for extension API 0" in err and "two installed extensions" in err


def test_every_contract_field_is_loaded_and_none_warns(tmp_path: Path) -> None:
    """Since #147 · #148 the core reads every field: the sample fills them all and starts quiet."""
    filled = {f for f in Extension.__dataclass_fields__ if getattr(SAMPLE, f) not in (None, ())}
    assert {"migrations_dir", "templates_dir", "locales_dir", "menu", "routes"} <= filled
    folder = _initialized(tmp_path / "data")
    assembled = assemble(folder, platform=prepare([SAMPLE], cli.core_commands(), version=VERSION))
    try:
        assert assembled.warnings == ()
    finally:
        assembled.service.conn.close()


# -- reserved types nothing defines ----------------------------------------------------------------


def test_an_undefined_reserved_type_warns_and_starts(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    _set_types(folder, '["page", "organization", "finance"]')
    assembled = assemble(folder)
    try:
        assert assembled.service.active.names() == ("page", "person", "task")
        assert assembled.warnings == (
            "types.enabled: finance, organization — reserved type(s) that no installed extension "
            "defines; ignored",
        )
    finally:
        assembled.service.conn.close()


def test_serve_prints_the_start_up_warnings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _workspace(tmp_path / "data")
    _set_types(folder, '["page", "meeting"]')
    monkeypatch.setattr(cli, "serve", lambda app, host, port, proxies: None)
    assert cli.main(["--data", str(folder.root), "serve", "--port", "8799"], extensions=()) == 0
    assert "WARNING: types.enabled: meeting — reserved type(s)" in capsys.readouterr().err


def test_an_unreserved_type_in_the_config_stays_an_error(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    _set_types(folder, '["page", "wiki"]')
    with pytest.raises(ConfigError) as caught:
        assemble(folder)
    assert caught.value.problems == ["types.enabled: unknown type 'wiki'"]


def test_the_core_tables_are_read_from_its_migrations() -> None:
    tables = core_tables()
    assert {"commits", "persons", "tasks", "pages", "links"} <= tables
    assert "organizations" not in tables


def test_metadata_is_the_only_discovery_source(installed: Path) -> None:
    group = metadata.entry_points(group=EXTENSION_GROUP)
    assert [entry.name for entry in group] == ["sample"]


# -- screens: templates, messages, menu and routes (#148) ------------------------------------------

ALEX = Viewer(id="P-1", name="Alex Admin", role="admin")  # the example config's bootstrap admin
SAMPLE_PATH = "/sample/hello"


def _initialized(root: Path, types: str = '["page"]', extra: str = "") -> DataFolder:
    """`atrium init` with the example config — its bootstrap admin is P-1."""
    assert cli.main(["--data", str(root), "init"], extensions=()) == 0
    folder = DataFolder(root)
    _set_types(folder, types)
    if extra:
        with folder.config_file.open("a", encoding="utf-8") as config:
            config.write(extra)
    return folder


def _client(assembled: Assembled, viewer: Viewer | None = ALEX) -> TestClient:
    console = assembled.console
    console.auth = cookie_auth({ALEX.id: ALEX})
    client = TestClient(console.app(), base_url="https://atrium.example.com")
    if viewer is not None:
        client.cookies.set(SESSION_COOKIE, viewer.id)
    return client


def _sidebar(html: str) -> str:
    return html.split("<main", 1)[0]


def test_the_sample_screen_menu_template_and_messages_appear(tmp_path: Path) -> None:
    folder = _initialized(tmp_path / "data", '["page", "organization"]')
    assembled = assemble(folder, platform=prepare([SAMPLE], cli.core_commands(), version=VERSION))
    try:
        client = _client(assembled)
        page = client.get(SAMPLE_PATH, params={"name": "Robin"})
        assert page.status_code == 200
        assert "<h1>Sample hello</h1>" in page.text  # its template, its message
        assert "Hello, Robin — 1 people in this brain." in page.text  # a read as the viewer
        nav = _sidebar(page.text)
        assert ">Sample</span>" in nav  # its group, labelled from its catalog
        assert f'href="{SAMPLE_PATH}" aria-current="page"' in nav
        assert 'href="/organizations"' in nav  # its type's entry, the type being on
        assert "<title>Hello · Example Co</title>" in page.text
        console = assembled.console
        console.auth = cookie_auth({ALEX.id: replace(ALEX, locale="ko")})
        korean = TestClient(console.app(), base_url="https://atrium.example.com")
        korean.cookies.set(SESSION_COOKIE, ALEX.id)
        text = korean.get(SAMPLE_PATH).text
        assert "<h1>샘플 인사</h1>" in text and ">샘플</span>" in text
    finally:
        assembled.service.conn.close()


def test_the_sample_catalog_labels_its_type() -> None:
    """Its messages come after the core's and cover its type's labels (the registry's keys)."""
    platform = prepare([SAMPLE], cli.core_commands(), version=VERSION)
    assert platform.catalog is not None
    added = ui_keys(platform.registry) - ui_keys(load_registry())
    assert added and added <= platform.catalog.keys("en")
    assert platform.catalog.keys("ko") == platform.catalog.keys("en")
    assert platform.catalog.text("ko", "types.organization.plural") == "조직"


def test_the_sample_route_refuses_a_stranger(tmp_path: Path) -> None:
    folder = _initialized(tmp_path / "data")
    assembled = assemble(folder, platform=prepare([SAMPLE], cli.core_commands(), version=VERSION))
    try:
        response = _client(assembled, viewer=None).get(SAMPLE_PATH, follow_redirects=False)
        assert response.status_code == 401
        assert "Sign in required" in response.text and "nav-link" not in response.text
    finally:
        assembled.service.conn.close()


def test_req_010_holds_on_the_merged_ledger(tmp_path: Path) -> None:
    """The app serves exactly the core's routes and the sample's; none of theirs is public."""
    folder = _initialized(tmp_path / "data")
    assembled = assemble(folder, platform=prepare([SAMPLE], cli.core_commands(), version=VERSION))
    try:
        console = assembled.console
        merged = console.ledger
        assert [s.path for s in merged if s not in ROUTES] == [SAMPLE_PATH]
        assert merged[-1] == ROUTES[-1]  # the type screens' catch-all paths stay last
        served = {getattr(route, "path", "") for route in console.app().routes}  # Mount · Route
        assert served == {s.path for s in merged}
        public = {s.path for s in merged if s.access is Access.PUBLIC}
        assert public <= set(REQ_010_PUBLIC)
        extension = next(s for s in merged if s.path == SAMPLE_PATH)
        assert extension.access is Access.SESSION and extension.methods == {"GET"}
    finally:
        assembled.service.conn.close()


def test_without_extensions_the_ledger_and_sidebar_are_the_cores(tmp_path: Path) -> None:
    folder = _initialized(tmp_path / "data")
    assembled = assemble(folder)
    try:
        assert assembled.console.ledger == ROUTES
        nav = _sidebar(_client(assembled).get("/").text)
        assert "Sample" not in nav and "Organizations" not in nav and "Finance" not in nav
        assert _client(assembled).get(SAMPLE_PATH).status_code == 404
    finally:
        assembled.service.conn.close()


def test_a_public_route_from_an_extension_is_refused() -> None:
    open_door = Route("/crm/open", "crm_open", _endpoint, access="public")
    bearer = Route("/crm/api", "crm_api", _endpoint, access="bearer")
    posting = Route("/crm/save", "crm_save", _endpoint, methods=frozenset({"GET", "POST"}))
    loose = Route("/{anything}", "crm_any", _endpoint)
    assert _refusal(Extension(name="crm", routes=(open_door, bearer, posting, loose))) == [
        "extension 'crm': route '/crm/open' asks for public access — only the core adds REQ-010 "
        "paths",
        "extension 'crm': route '/crm/api': access 'bearer' — extension routes are 'session'",
        "extension 'crm': route '/crm/save': only GET routes are taken from extensions",
        "extension 'crm': route '/{anything}': must start with '/' and a fixed segment",
    ]


def test_a_route_under_a_type_path_is_refused() -> None:
    assert _refusal(Extension(name="crm", routes=(Route("/pages/stats", "crm", _endpoint),))) == [
        "extension 'crm': route '/pages/stats' is under the type route '/pages'"
    ]


def _screen_files(root: Path, template: str, en: str) -> Extension:
    (root / "templates" / template).parent.mkdir(parents=True)
    (root / "templates" / template).write_text("mine", encoding="utf-8")
    (root / "locales").mkdir()
    (root / "locales" / "en.toml").write_text(en, encoding="utf-8")
    (root / "locales" / "ko.toml").write_text('[crm]\nhello = "안녕"\n', encoding="utf-8")
    return Extension(name=root.name, templates_dir=root / "templates", locales_dir=root / "locales")


def test_a_template_or_message_key_the_core_has_is_refused(tmp_path: Path) -> None:
    mine = _screen_files(tmp_path / "mine", "base.html", '[nav]\nhome = "Start"\n')
    crm = _screen_files(tmp_path / "crm", "sample/hello.html", '[sample.nav]\nhello = "Hi"\n')
    assert _refusal(mine, SAMPLE, crm) == [
        "extension 'mine': message key 'nav.home' is the core's",
        "extension 'crm': message key 'crm.hello' is also extension 'mine''s",
        "extension 'crm': message key 'sample.nav.hello' is also extension 'sample''s",
        "extension 'mine': template 'base.html' is the core's",
        "extension 'crm': template 'sample/hello.html' is also extension 'sample''s",
    ]


def test_a_menu_entry_needs_known_labels_and_one_target() -> None:
    menu = (
        MenuItem("nav.home", "/crm", group="deals"),
        MenuItem("crm.nav.none"),
        MenuItem("nav.people", "/crm/x", type_name="person", group="Bad Group"),
        MenuItem("nav.tasks", type_name="finance"),
        MenuItem("nav.pages", "crm"),
    )
    assert _refusal(Extension(name="crm", menu=menu)) == [
        "extension 'crm': menu entry 'nav.home': group label 'nav.group.deals' is not in en",
        "extension 'crm': menu entry 'crm.nav.none': give a path or a type_name, not both or "
        "neither",
        "extension 'crm': menu entry 'crm.nav.none': the label is not in the en catalog",
        "extension 'crm': menu entry 'nav.people': give a path or a type_name, not both or neither",
        "extension 'crm': menu entry 'nav.people': group 'Bad Group' must match [a-z][a-z0-9_]*",
        "extension 'crm': menu entry 'nav.tasks': type 'finance' is not defined",
        "extension 'crm': menu entry 'nav.pages': path 'crm' must start with '/'",
    ]


# -- sections moved to extensions (#148) -----------------------------------------------------------


def test_a_config_with_finance_starts_with_a_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    extra = '\n[finance]\nvisible_to = "admin"\ncategories = ["Office"]\n'
    folder = _initialized(tmp_path / "data", extra=extra)
    assembled = assemble(folder)
    try:
        assert assembled.warnings == (
            "finance: moved to an extension that is not installed; ignored",
        )
    finally:
        assembled.service.conn.close()
    monkeypatch.setattr(cli, "serve", lambda app, host, port, proxies: None)
    assert cli.main(["--data", str(folder.root), "serve", "--port", "8799"], extensions=()) == 0
    assert "WARNING: finance: moved to an extension" in capsys.readouterr().err


def test_an_unknown_section_is_still_refused(tmp_path: Path) -> None:
    folder = _initialized(tmp_path / "data", extra="\n[finance]\n\n[billing]\nplan = 1\n")
    with pytest.raises(ConfigError) as caught:
        assemble(folder)
    assert caught.value.problems == ["billing: is not a known section"]

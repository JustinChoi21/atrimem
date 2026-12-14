"""Config package loading and validation (ARCHITECTURE §8 · REQ-011)."""

from pathlib import Path

import pytest

from atrium.app.wiring import prepare, read_config, type_catalog
from atrium.core.config.datafolder import EXAMPLE_CONFIG
from atrium.core.config.loader import ConfigError, load_config, parse_config
from atrium.core.config.schema import AtriumConfig
from atrium.core.config.types import TypeCatalog
from atrium.core.contracts.extension import ConfigSection
from atrium.core.registry import load_registry

CORE = type_catalog(load_registry())  # the core's types: person · task (always on) · page
MINIMAL = {"company": {"name": "Example Co"}, "server": {"base_url": "http://localhost:8000"}}


def _problems(raw: dict[str, object], types: TypeCatalog = CORE) -> list[str]:
    with pytest.raises(ConfigError) as caught:
        parse_config(raw, types=types)
    return caught.value.problems


def _with(section: str, **values: object) -> dict[str, object]:
    raw: dict[str, object] = {name: dict(body) for name, body in MINIMAL.items()}
    body = raw.setdefault(section, {})
    assert isinstance(body, dict)
    body.update(values)
    return raw


def test_the_example_config_is_valid_and_synthetic() -> None:
    config = load_config(EXAMPLE_CONFIG, CORE)
    assert config.company.name == "Example Co"
    assert config.server.base_url == "https://atrium.example.com"
    assert config.types == frozenset({"page"})
    assert config.warnings == ()
    assert [u.email for u in config.bootstrap_users] == ["alex@example.com"]
    assert all(u.email.endswith("@example.com") for u in config.bootstrap_users)


def test_minimal_config_takes_documented_defaults() -> None:
    config = parse_config(MINIMAL, types=CORE)
    assert isinstance(config, AtriumConfig)
    assert config.company.timezone == "UTC"
    assert config.meetings.agenda_limit == 3
    assert config.backup.slots == 7
    assert config.enabled_types == frozenset(
        {"person", "task", "page", "event"}
    )  # every defined type
    assert config.extensions == {}
    assert config.warnings == ()
    assert config.bootstrap_users == ()


def test_missing_required_keys_are_all_reported_at_once() -> None:
    problems = _problems({})
    assert "company.name: is required" in problems
    assert "server.base_url: is required" in problems


def test_unknown_sections_and_keys_are_reported() -> None:
    raw = _with("company", nmae="typo")
    raw["extras"] = {}
    problems = _problems(raw)
    assert "company.nmae: is not a known setting" in problems
    assert "extras: is not a known section" in problems


def test_a_section_moved_to_an_extension_warns_and_is_ignored() -> None:
    """`[finance]` left the core (#148): an existing config still starts, with a warning."""
    raw = _with("finance", visible_to="admin", categories=["Office"])
    config = parse_config(raw, types=CORE)
    assert config.warnings == ("finance: moved to an extension that is not installed; ignored",)
    raw["extras"] = {}
    assert _problems(raw) == ["extras: is not a known section"]


def test_an_extension_that_claims_a_moved_section_reads_it() -> None:
    raw = _with("finance", visible_to="admin")
    finance = ConfigSection("finance", lambda table: dict(table))
    config = parse_config(raw, types=CORE, sections=(finance,))
    assert config.warnings == ()
    assert config.extensions["finance"] == {"visible_to": "admin"}


# Engagement as the registry would describe it once an extension defines it (ARCHITECTURE §4.3).
BUSINESS = TypeCatalog(
    defined=CORE.defined | {"organization", "business_line", "engagement"},
    always_on=CORE.always_on,
    requires={"engagement": (frozenset({"organization"}), frozenset({"business_line"}))},
)


def test_type_that_needs_a_switched_off_type_is_refused() -> None:
    raw = _with("types", enabled=["engagement", "organization"])
    problems = _problems(raw, BUSINESS)
    assert problems == ["types.enabled: 'engagement' needs business_line switched on as well"]


def test_dependencies_come_from_the_catalog_and_hold_when_met() -> None:
    raw = _with("types", enabled=["engagement", "organization", "business_line"])
    config = parse_config(raw, types=BUSINESS)
    assert config.types == frozenset({"engagement", "organization", "business_line"})
    either = TypeCatalog(
        BUSINESS.defined, CORE.always_on, {"engagement": (frozenset({"organization", "page"}),)}
    )
    assert parse_config(_with("types", enabled=["engagement", "page"]), types=either).warnings == ()
    problems = _problems(_with("types", enabled=["engagement"]), either)
    assert problems == [
        "types.enabled: 'engagement' needs organization or page switched on as well"
    ]


def test_personal_brain_type_set_is_accepted() -> None:
    config = parse_config(_with("types", enabled=["page"]), types=CORE)
    assert config.enabled_types == frozenset({"person", "task", "page"})


def test_a_reserved_type_nothing_defines_is_ignored_with_a_warning() -> None:
    raw = _with("types", enabled=["page", "organization", "engagement"])
    config = parse_config(raw, types=CORE)  # no business_line: nothing is checked for engagement
    assert config.types == frozenset({"page"})
    assert config.warnings == (
        "types.enabled: engagement, organization — reserved type(s) that no installed extension "
        "defines; ignored",
    )


def test_without_a_catalog_every_reserved_type_counts_as_defined() -> None:
    config = parse_config(_with("types", enabled=["organization", "page"]))
    assert config.types == frozenset({"organization", "page"})
    assert config.warnings == ()


def test_unknown_type_is_refused() -> None:
    assert _problems(_with("types", enabled=["wiki"])) == ["types.enabled: unknown type 'wiki'"]


@pytest.mark.parametrize(
    ("section", "key", "value", "fragment"),
    [
        ("company", "timezone", "Mars/Olympus", "IANA time zone"),
        ("company", "currency", "usd", "wrong form"),
        ("company", "default_locale", "fr", "one of en, ko"),
        ("server", "base_url", "atrium.example.com", "wrong form"),
        ("meetings", "agenda_limit", 0, "between 1 and"),
        ("meetings", "agenda_limit", True, "must be a int"),
        ("backup", "daily_at", "24:00", "wrong form"),
        ("mcp", "enabled", "yes", "must be a bool"),
    ],
)
def test_bad_values_name_the_key_and_reason(
    section: str, key: str, value: object, fragment: str
) -> None:
    problems = _problems(_with(section, **{key: value}))
    assert len(problems) == 1
    assert problems[0].startswith(f"{section}.{key}: ")
    assert fragment in problems[0]


def test_google_login_needs_a_client_id() -> None:
    problems = _problems(_with("auth", google_login=True))
    assert problems == ["auth.google_client_id: is required when google_login is true"]


def test_a_session_lasts_thirty_days_unless_set() -> None:
    """Issue #199: an existing install needs no change to get the session lifetime."""
    assert parse_config(MINIMAL).auth.session_max_days == 30
    assert parse_config(_with("auth", session_max_days=7)).auth.session_max_days == 7


@pytest.mark.parametrize("value", [0, 366])
def test_a_session_lifetime_out_of_range_is_refused(value: int) -> None:
    problems = _problems(_with("auth", session_max_days=value))
    assert problems == [f"auth.session_max_days: must be between 1 and 365; got {value}"]


def test_some_login_method_must_stay_on() -> None:
    problems = _problems(_with("auth", local_login=False))
    assert problems == [
        "auth.local_login: at least one of local_login and google_login must be true"
    ]


def test_bootstrap_emails_are_normalized_and_must_be_unique() -> None:
    users = [
        {"name": "Alex Admin", "email": "Alex@Example.com", "role": "admin"},
        {"name": "Sam Sample", "email": "alex@example.com"},
    ]
    assert _problems(_with("bootstrap", users=users)) == ["bootstrap.users: emails must be unique"]
    config = parse_config(_with("bootstrap", users=users[:1]))
    assert config.bootstrap_users[0].email == "alex@example.com"


def test_bootstrap_user_problems_point_at_the_entry() -> None:
    users = [{"name": "Sam Sample", "email": "not-an-email", "role": "owner", "age": 3}]
    problems = _problems(_with("bootstrap", users=users))
    assert any(p.startswith("bootstrap.users[0].email:") for p in problems)
    assert any(p.startswith("bootstrap.users[0].role:") for p in problems)
    assert "bootstrap.users[0].age: is not a known setting" in problems


def test_unreadable_files_are_config_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="file not found"):
        load_config(tmp_path / "missing.toml")
    broken = tmp_path / "broken.toml"
    broken.write_text("[company\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_config(broken)


SYNTHETIC_RECIPIENT = "age1" + "qpzry9x8gf2tvdw0s3jn54khce6mua7l" + "q" * 26  # shape only


def test_backup_recipients_default_to_none_and_accept_age_public_keys() -> None:
    assert parse_config(MINIMAL).backup.recipients == ()
    config = parse_config(_with("backup", recipients=[SYNTHETIC_RECIPIENT]))
    assert config.backup.recipients == (SYNTHETIC_RECIPIENT,)


@pytest.mark.parametrize(
    ("value", "fragment"),
    [
        (["AGE-SECRET-KEY-1QQQQSYNTHETIC"], "recipients[0]: is a secret key"),
        (["age1short"], "recipients[0]: is not an age public key"),
        ("age1notalist", "must be a list"),
        ([SYNTHETIC_RECIPIENT, SYNTHETIC_RECIPIENT], "duplicate"),
    ],
)
def test_bad_backup_recipients_are_refused(value: object, fragment: str) -> None:
    problems = _problems(_with("backup", recipients=value))
    assert len(problems) == 1
    assert problems[0].startswith("backup.recipients")
    assert fragment in problems[0]
    assert "SYNTHETIC" not in problems[0]  # a pasted secret key is never echoed


# -- [server] trusted_proxies (issue 177) --------------------------------------------------------


def test_trusted_proxies_default_to_none() -> None:
    assert parse_config(MINIMAL).server.trusted_proxies == ()  # an existing install needs no change


@pytest.mark.parametrize(
    "value",
    [
        "10.20.0.0/16",  # RFC 1918
        "172.18.0.0/16",
        "192.168.1.0/24",
        "127.0.0.0/8",  # loopback
        "::1",
        "169.254.0.0/16",  # link-local
        "fe80::/64",
        "100.64.0.0/10",  # CGNAT — tailnet addresses
        "fd12:3456:789a::/48",  # unique-local
        "203.0.113.7",  # one public address
        "203.0.113.7/32",
        "2001:db8::7/128",
    ],
)
def test_trusted_proxies_accept_local_networks_and_single_addresses(value: str) -> None:
    config = parse_config(_with("server", trusted_proxies=[value]))
    assert config.server.trusted_proxies == (value,)


@pytest.mark.parametrize(
    ("value", "fragment"),
    [
        (["*"], "trusted_proxies[0]: is not an IP address or network"),
        (["proxy.example.com"], "trusted_proxies[0]: is not an IP address or network"),
        (["172.18.0.1/16"], "host bits clear"),  # uvicorn would quietly never match it
        (["127.0.0.1", "0.0.0.0/0"], "trusted_proxies[1]: is a network outside the private"),
        (["::/0"], "outside the private and local ranges"),
        (["0.0.0.0/1", "128.0.0.0/1"], "trusted_proxies[0]: is a network outside the private"),
        (["8.0.0.0/8"], "'8.0.0.0/8'"),
        (["::/1"], "outside the private and local ranges"),
        (["::ffff:0:0/96"], "is an IPv4-mapped IPv6 network"),
        (["::ffff:10.0.0.0/104"], "is an IPv4-mapped IPv6 network"),
        (["10.0.0.0/7"], "outside the private and local ranges"),  # wider than 10/8
        ("172.17.0.1", "must be a list"),
        (["172.17.0.1", "172.17.0.1"], "duplicate"),
    ],
)
def test_bad_trusted_proxies_are_refused(value: object, fragment: str) -> None:
    problems = _problems(_with("server", trusted_proxies=value))
    assert problems[0].startswith("server.trusted_proxies")
    assert fragment in problems[0]


def test_every_wide_entry_is_named() -> None:
    problems = _problems(_with("server", trusted_proxies=["0.0.0.0/1", "128.0.0.0/1"]))
    assert [p.split(":")[0] for p in problems] == [
        "server.trusted_proxies[0]",
        "server.trusted_proxies[1]",
    ]


# -- [review] (#155) -------------------------------------------------------------------------------


def test_review_leaves_nothing_out_by_default() -> None:
    assert parse_config(MINIMAL, types=CORE).review.skip_page_kinds == ()


def test_review_reads_the_page_kinds_to_skip() -> None:
    config = parse_config(_with("review", skip_page_kinds=["status", "log"]), types=CORE)
    assert config.review.skip_page_kinds == ("status", "log")


def test_the_page_kinds_come_from_the_registry() -> None:
    assert CORE.page_kinds == frozenset(
        {"note", "guide", "policy", "reference", "goal", "log", "status"}
    )


@pytest.mark.parametrize(
    ("value", "fragment"),
    [
        (["status", "diary"], "review.skip_page_kinds: unknown page kind(s) 'diary'; the page "
         "kinds are goal, guide, log, note, policy, reference, status"),
        ("status", "review.skip_page_kinds: must be a list"),
        (["log", "log"], "review.skip_page_kinds: has duplicate entries"),
    ],
)  # fmt: skip
def test_bad_review_kinds_are_refused_at_start(value: object, fragment: str) -> None:
    problems = _problems(_with("review", skip_page_kinds=value))
    assert any(fragment in p for p in problems), problems


def test_an_unknown_review_key_is_refused() -> None:
    assert "review.skip_kinds: is not a known setting" in _problems(_with("review", skip_kinds=[]))


def test_start_up_refuses_an_unknown_review_kind(tmp_path: Path) -> None:
    path = tmp_path / "atrium.toml"
    path.write_text(
        '[company]\nname = "Example Co"\n[server]\nbase_url = "http://localhost:8000"\n'
        '[review]\nskip_page_kinds = ["status", "diary"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as caught:
        read_config(path, prepare())
    assert caught.value.problems == [
        "review.skip_page_kinds: unknown page kind(s) 'diary'; the page kinds are goal, guide, "
        "log, note, policy, reference, status"
    ]

"""A synthetic Atrium extension (#146 · #147 · #148): the Organization type, a `[sample]` config
section, an `atrium sample-hello` command, and a screen — the route `/sample/hello` with its
template, its messages and a sidebar group (the screen and the Organizations list) — nothing in the
core is edited for it.

Tests make it installable without installing it: a temporary `sample_extension-0.1.0.dist-info`
whose `entry_points.txt` names `EXTENSION` under `atrium.extensions`, with that folder and
`tests/fixtures` on `sys.path`, so the core finds it through the real `importlib.metadata` path.
Its table (`organizations`) comes from its own migration, `migrations/0001_organizations.sql`,
counted under the namespace `sample` (#147).
"""

import argparse
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from atrium.core.contracts.extension import (
    Command,
    CommandContext,
    ConfigSection,
    Extension,
    MenuItem,
    Route,
    RouteRequest,
)

HERE = Path(__file__).resolve().parent
SECTION = "sample"
COMMAND = "sample-hello"
DEFAULT_GREETING = "Hello"


@dataclass(frozen=True, slots=True)
class SampleSettings:
    greeting: str = DEFAULT_GREETING


def parse_sample(table: Mapping[str, object]) -> SampleSettings:
    """`[sample] greeting = "…"` — every problem at once, one per line."""
    problems = [f"{key}: is not a known setting" for key in sorted(set(table) - {"greeting"})]
    greeting = table.get("greeting", DEFAULT_GREETING)
    if not isinstance(greeting, str) or not greeting:
        problems.append("greeting: must be a non-empty string")
    if problems:
        raise ValueError("\n".join(problems))
    assert isinstance(greeting, str)
    return SampleSettings(greeting)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("name")


def run(context: CommandContext) -> int:
    settings = context.settings[SECTION]
    assert isinstance(settings, SampleSettings)
    print(f"{settings.greeting}, {context.args.name} (from {context.folder.root.name})")
    return 0


def hello(request: RouteRequest) -> object:
    """`GET /sample/hello?name=…` — greets and counts the people the viewer can see."""
    people = request.read("person.list", {})
    count = len(people["items"]) if isinstance(people, dict) else 0
    name = request.query.get("name") or request.viewer_id
    return request.render("sample/hello.html", name=name, people=count)


EXTENSION = Extension(
    name="sample",
    version="0.1.0",
    requires_core=">=0.1,<1.0",
    types_dir=HERE / "types",
    migrations_dir=HERE / "migrations",
    config_sections=(ConfigSection(SECTION, parse_sample),),
    commands=(Command(COMMAND, add_arguments, run, help="greet from the sample extension"),),
    templates_dir=HERE / "templates",
    locales_dir=HERE / "locales",
    menu=(
        MenuItem("sample.nav.hello", "/sample/hello", group="sample"),
        MenuItem("sample.nav.organizations", type_name="organization", group="sample"),
    ),
    routes=(Route("/sample/hello", "sample_hello", hello),),
)

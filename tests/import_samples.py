"""Synthetic import bundles for `page.import` tests (#82 · ADR-019). Every page is made up
(REQ-001): no real wiki is read. `import_command` builds the command the CLI sends — the
manifest, the bodies and the digest of the writes the dry run would show.
"""

from collections.abc import Mapping

from service_samples import ADMIN, command

from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.domain.import_apply import ImportOps, build_ops
from atrium.core.domain.import_bundle import (
    BUNDLE_FORMAT,
    IMPORT_CLIENT,
    RECOMMENDATION_FORMAT,
    parse_manifest,
    parse_recommendation,
)
from atrium.core.service import Service
from atrium.core.service.import_writes import IMPORT_ACTION, existing_pages
from atrium.core.store.entities import peek_number

ROOT = "sample-wiki"
PAGES: dict[str, str] = {
    "Home": "Start here. See [Clients](atrium-import:Clients) and [notes](atrium-import:Notes).\n",
    "Clients": "Index: [Example Co](atrium-import:Example%20Co).\n",
    "Clients/Example Co": "A sample client. Back to [home](atrium-import:Home).\n",
    "Notes": "Loose notes.\n",
}
PARENTS: dict[str, str] = {"Clients": "Home", "Clients/Example Co": "Clients"}


def manifest_data(
    pages: Mapping[str, str] = PAGES, parents: Mapping[str, str] = PARENTS
) -> dict[str, JsonValue]:
    entries: list[JsonValue] = [
        {
            "key": key,
            "title": key.rsplit("/", 1)[-1],
            "origin": f"{key}.md",
            "parent": parents.get(key),
        }
        for key in pages
    ]
    return {
        "format": BUNDLE_FORMAT,
        "source": {"kind": "markdown", "root_label": ROOT},
        "pages": entries,
    }


def skipping(*keys: str) -> dict[str, JsonValue]:
    """A recommendation that skips `keys`."""
    entries: list[JsonValue] = [{"key": key, "skip": True} for key in keys]
    return {"format": RECOMMENDATION_FORMAT, "pages": {"map": entries}}


def import_ops(
    service: Service,
    pages: Mapping[str, str] = PAGES,
    parents: Mapping[str, str] = PARENTS,
    recommendation: JsonValue = None,
) -> ImportOps:
    """The writes importing `pages` would make into `service` now."""
    manifest = parse_manifest(manifest_data(pages, parents))
    chosen = None if recommendation is None else parse_recommendation(recommendation, manifest)
    existing = existing_pages(service.conn, ROOT)
    number = peek_number(service.conn, "W")
    return build_ops(manifest, dict(pages), existing, chosen, number)


def import_command(
    service: Service,
    pages: Mapping[str, str] = PAGES,
    parents: Mapping[str, str] = PARENTS,
    recommendation: JsonValue = None,
    actor: str = ADMIN,
    via: Via = Via.CLI,
) -> Command:
    """The `page.import` command for `pages` as the dry run shows them now."""
    ops = import_ops(service, pages, parents, recommendation)
    args: dict[str, JsonValue] = {
        "manifest": manifest_data(pages, parents),
        "bodies": dict(pages),
        "recommendation": recommendation,
        "plan": ops.digest,
    }
    return command(
        IMPORT_ACTION,
        actor=actor,
        via=via,
        client=IMPORT_CLIENT,
        cmd=f"import-{ops.digest}",
        args=args,
    )

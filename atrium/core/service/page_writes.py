"""Page actions — `page.revise` (`revise_page`) and the revisions every body change leaves.

A page's body is the latest of its revisions (`W-5.r4` — REQ-106). `page.create` (the common
create) writes r1; `page.revise` changes the title, the body, the kind, the summary and the parent —
any of them — as one commit and adds the next revision whenever the body changes. The common
`page.update` and the console's edit form run the same handler (`VERB_HANDLERS`), so no path changes
a body without leaving a revision. The event is `page.revised` when the body changes,
`page.moved` when the parent does (and the body does not — the title, kind or summary may change
with it, #67), `page.renamed` when the title does and `page.described` otherwise (the kind or the
summary). All four undo like a field change; undoing a body change adds one more revision with
the earlier body — revisions are never removed or edited, and they hold title and body only. A new
parent passes the tree rules (atrium/core/domain/page.py) and the relation `child_of` follows it
(`mirror_links`), as on create (#65). A move that makes the page sensitive or no longer sensitive —
into or out of a marked subtree — is human and admin (ADR-021 · #121): over MCP it is `human_only`.

`page.edit` (`edit_page`) and `page.append` (`append_page`) change part of the latest body (#54):
one section (`atrium/core/domain/sections.py`) or one exact string that appears once, or new text
after the end. They build the whole new body and save it through the same path as `page.revise` —
the same checks (length, sensitive values, `base_ver`), the next revision and a `page.revised`
event, so they undo the same way. `page.edit` needs `base_ver`: a partial change is only safe on the
version that was read; an append is safe on any version, so there it is optional.
"""

from collections.abc import Mapping

from atrium.core.contracts.records import JsonValue
from atrium.core.domain.page import PARENT, move_changes_sensitivity
from atrium.core.domain.rules import Change, check_rules
from atrium.core.domain.sections import headings, section_span, starts_with_heading
from atrium.core.registry.model import Grade, Role, TypeDef
from atrium.core.registry.validate import FieldError, build_validator
from atrium.core.service.context import WriteContext, mirror_links, summary
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.records import fields_of, index_row, text_values
from atrium.core.store import entities, page_revisions, search_index
from atrium.core.store.page_revisions import Revision

PAGE = "page"
REVISED_FIELDS = ("title", "body", "kind", "summary", "parent")
EDIT_BY_SECTION = ("section", "content")  # `page.edit`: replace one section …
EDIT_BY_STRING = ("old", "new")  # … or one exact string that appears once
APPEND_FIELDS = ("content",)
APPEND_GAP = "\n\n"  # an appended text starts after one blank line
MOVED = f"{PAGE}.moved"  # the parent changed, the body did not (#65 · #67)
# Every event a page update writes (`_event_type`) — what Review may leave out (#155)
UPDATE_EVENTS = frozenset({f"{PAGE}.revised", MOVED, f"{PAGE}.renamed", f"{PAGE}.described"})


def add_revision(ctx: WriteContext, page_id: str, title: str, body: str) -> Revision:
    """Add the page's next revision in the open commit (create, revise and undo use it)."""
    n = entities.next_number(ctx.conn, page_id)
    command, seq = ctx.command, ctx.seq if ctx.seq is not None else 0
    revision = Revision(
        id=f"{page_id}.r{n}",
        page_id=page_id,
        n=n,
        title=title,
        body=body,
        author=command.actor,
        via=command.via,
        client=command.client,
        at=ctx.now,
        created_seq=seq,
    )
    page_revisions.insert_revision(ctx.conn, revision)
    return revision


def first_revision(
    ctx: WriteContext, typedef: TypeDef, page_id: str, values: Mapping[str, JsonValue]
) -> None:
    """A new page's body is its first revision (called by the common create)."""
    if typedef.name == PAGE:
        add_revision(ctx, page_id, str(values.get("title") or ""), str(values.get("body") or ""))


def _asked(ctx: WriteContext) -> dict[str, JsonValue]:
    """The command's `title` · `body` · `kind` · `summary` · `parent` — at least one of them."""
    args = ctx.command.args
    unknown = sorted(set(args) - set(REVISED_FIELDS))
    if unknown:
        raise Rejected(RejectCode.INVALID, tuple(FieldError(n, "unknown_field") for n in unknown))
    asked = {name: args[name] for name in REVISED_FIELDS if name in args}
    if not asked:
        raise Rejected(RejectCode.INVALID, (FieldError("body", "required"),))
    return asked


def _page(
    ctx: WriteContext, hidden_ok: bool = False
) -> tuple[TypeDef, Mapping[str, object], dict[str, JsonValue]]:
    """The live page the command targets, with its current field values. A page the caller may not
    read is `not_found` like a missing one, unless `hidden_ok` (`append` — #123)."""
    ctx.authorize(ctx.entry.grade, ctx.entry.role)
    typedef, row = ctx.resolve(ctx.command.target, "target", hidden_page_ok=hidden_ok)
    if typedef.name != PAGE:
        raise Rejected(RejectCode.INVALID, (FieldError("target", "not_ref"),))
    if row["retracted"]:
        raise Rejected(RejectCode.RETRACTED, params={"id": str(row["id"])})
    return typedef, row, fields_of(typedef, row)


def revise(ctx: WriteContext) -> None:
    """`page.revise` — a new title, body, kind, summary or parent (`base_ver`: a stale form)."""
    typedef, row, current = _page(ctx)
    _save(ctx, typedef, row, current, _asked(ctx))


def _text_args(ctx: WriteContext, names: tuple[str, ...]) -> dict[str, str]:
    """The command's `names` — each one text — refusing any other argument."""
    args = ctx.command.args
    unknown = sorted(set(args) - set(names))
    if unknown:
        raise Rejected(RejectCode.INVALID, tuple(FieldError(n, "unknown_field") for n in unknown))
    missing = [FieldError(n, "required") for n in names if args.get(n) is None]
    wrong = [FieldError(n, "not_text") for n in names if not isinstance(args.get(n, ""), str)]
    if missing or wrong:
        raise Rejected(RejectCode.INVALID, (*missing, *wrong))
    return {n: str(args[n]) for n in names}


def _edit_mode(ctx: WriteContext) -> tuple[str, ...]:
    """`section` + `content` or `old` + `new` — exactly one of the two pairs."""
    args = ctx.command.args
    by_section = any(n in args for n in EDIT_BY_SECTION)
    by_string = any(n in args for n in EDIT_BY_STRING)
    if by_section and by_string:
        raise Rejected(RejectCode.INVALID, (FieldError("old", "not_applicable"),))
    if not by_section and not by_string:
        missing = (FieldError("section", "required"), FieldError("old", "required"))
        raise Rejected(RejectCode.INVALID, missing)
    return EDIT_BY_SECTION if by_section else EDIT_BY_STRING


def _replace_section(body: str, title: str, content: str) -> str:
    """Replace the one section headed `title` — refused when no heading or several read so, or
    when `content` is not a whole section: text whose first non-blank line is not a heading would
    leave the section without one (`''` removes the section)."""
    count = sum(h.text == title.strip() for h in headings(body))
    if count > 1:
        error = FieldError("section", "heading_count", {"count": count})
        raise Rejected(RejectCode.INVALID, (error,))
    span = section_span(body, title)
    if span is None:
        raise Rejected(RejectCode.NOT_FOUND, (FieldError("section", "not_found"),))
    if content and not starts_with_heading(content):
        raise Rejected(RejectCode.INVALID, (FieldError("content", "heading_required"),))
    start, end = span
    if end < len(body) and content and not content.endswith(("\n", "\r")):
        content += "\n"  # keep the next heading on a line of its own
    return body[:start] + content + body[end:]


def occurrences(text: str, part: str) -> int:
    """How many times `part` appears in `text`, overlapping ones included (`==` in `===` is 2)."""
    count, at = 0, text.find(part)
    while at != -1:
        count += 1
        at = text.find(part, at + 1)
    return count


def _replace_once(body: str, old: str, new: str) -> str:
    if not old:
        raise Rejected(RejectCode.INVALID, (FieldError("old", "not_text"),))
    count = occurrences(body, old)
    if count != 1:
        raise Rejected(RejectCode.INVALID, (FieldError("old", "match_count", {"count": count}),))
    return body.replace(old, new, 1)


def edit(ctx: WriteContext) -> None:
    """`page.edit` — one section (`section` + `content`) or one string (`old` + `new`) of the body.

    `base_ver` is required and checked first. `content` is the whole new section, heading line
    included; the heading must name exactly one section, as `old` must appear exactly once.
    """
    typedef, row, current = _page(ctx)
    if ctx.command.base_ver is None:
        raise Rejected(RejectCode.INVALID, (FieldError("base_ver", "required"),))
    ctx.check_version(int(str(row["ver"])))  # a stale read is always `conflict` — read again
    names = _edit_mode(ctx)
    given = _text_args(ctx, names)
    body = str(current.get("body") or "")
    if names == EDIT_BY_SECTION:
        new_body = _replace_section(body, given["section"], given["content"])
    else:
        new_body = _replace_once(body, given["old"], given["new"])
    _save(ctx, typedef, row, current, {"body": new_body})


def appended(body: str, content: str) -> str:
    """`content` after `body` with one blank line between — `body` stays exactly as it was."""
    if not body:
        return content
    gap = APPEND_GAP[len(body) - len(body.rstrip("\n")) :] if body.endswith("\n") else APPEND_GAP
    return body + gap + content


def append(ctx: WriteContext) -> None:
    """`page.append` — `content` after the latest body (`base_ver` optional).

    A caller that may not read the page may still append to it (owner's decision C — ADR-021 ⑧ ·
    #123). It cannot know the page's `ver`, so its `base_ver` is not checked: a conflict would
    tell it the ver."""
    typedef, row, current = _page(ctx, hidden_ok=True)
    content = _text_args(ctx, APPEND_FIELDS)["content"]
    if not content.strip():
        raise Rejected(RejectCode.INVALID, (FieldError("content", "required"),))
    body = str(current.get("body") or "")
    blind = str(row["id"]) in ctx.hidden
    _save(ctx, typedef, row, current, {"body": appended(body, content)}, versioned=not blind)


def checked_changes(
    ctx: WriteContext,
    typedef: TypeDef,
    row: Mapping[str, object],
    current: Mapping[str, JsonValue],
    asked: Mapping[str, JsonValue],
    versioned: bool = True,
) -> dict[str, JsonValue]:
    """The fields `asked` really changes — validated, ruled, boundary and version checked (not the
    version when `versioned` is False); nothing is written (`no_change` when there is nothing to
    change)."""
    validated = build_validator(typedef).update(current, asked)
    if validated.errors:
        raise Rejected(RejectCode.INVALID, tuple(validated.errors))
    merged = {**current, **validated.values}
    ruled = _rule_errors(ctx, Change(PAGE, str(row["id"]), current, merged))
    if ruled:
        raise Rejected(RejectCode.INVALID, tuple(ruled))
    changes = {k: v for k, v in validated.values.items() if current.get(k) != v}
    if not changes:
        raise Rejected(RejectCode.NO_CHANGE)
    if PARENT in changes and move_changes_sensitivity(str(row["id"]), changes[PARENT], ctx):
        ctx.authorize(Grade.HUMAN, Role.ADMIN)  # in or out of a marked subtree (ADR-021)
    ctx.check_boundary(text_values(typedef, changes))
    if versioned:
        ctx.check_version(int(str(row["ver"])))
    return changes


def _rule_errors(ctx: WriteContext, change: Change) -> list[FieldError]:
    """The page rules — and a new parent the caller may not read is the `not_found` a missing
    parent gets (ADR-021 ⑧ · #123), not the move rules' `human_only` that would tell it apart."""
    parent = change.merged.get(PARENT)
    before = None if change.current is None else change.current.get(PARENT)
    if isinstance(parent, str) and parent != before and parent in ctx.hidden:
        return [FieldError(PARENT, "not_found", {"id": parent})]
    return check_rules(change, ctx)


def _save(
    ctx: WriteContext,
    typedef: TypeDef,
    row: Mapping[str, object],
    current: Mapping[str, JsonValue],
    asked: Mapping[str, JsonValue],
    versioned: bool = True,
) -> None:
    """Validate, check and write — the one path every body change takes."""
    changes = checked_changes(ctx, typedef, row, current, asked, versioned)
    _write(ctx, typedef, row, current, changes)


def _write(
    ctx: WriteContext,
    typedef: TypeDef,
    row: Mapping[str, object],
    current: Mapping[str, JsonValue],
    changes: Mapping[str, JsonValue],
) -> None:
    page_id = str(row["id"])
    title = str({**current, **changes}["title"])
    n = entities.peek_number(ctx.conn, page_id) if "body" in changes else None
    event_type = _event_type(changes)
    args: dict[str, JsonValue] = {"target": page_id, "title": title}
    if n is not None:
        args["revision"] = f"{page_id}.r{n}"
    if "title" in changes:
        args["before"] = current.get("title")
    if event_type == MOVED:
        args["parent"] = changes["parent"]
    ctx.open_commit(summary(event_type, **args))
    write_change(ctx, typedef, row, current, changes)


def write_change(
    ctx: WriteContext,
    typedef: TypeDef,
    row: Mapping[str, object],
    current: Mapping[str, JsonValue],
    changes: Mapping[str, JsonValue],
) -> None:
    """Write checked `changes` to the page in the open commit: row, `links` mirror, search index,
    the next revision when the body changes, and the event (`revised` · `moved` · …)."""
    page_id, ver = str(row["id"]), int(str(row["ver"])) + 1
    merged = {**current, **changes}
    entities.update_entity(
        ctx.conn, typedef.table, page_id, {**changes, "ver": ver, "updated_at": ctx.now}
    )
    mirror_links(ctx, typedef, page_id, current, changes)
    search_index.put(ctx.conn, index_row(typedef, page_id, ctx.now, merged))
    if "body" in changes:
        add_revision(ctx, page_id, str(merged["title"]), str(merged["body"] or ""))
    ctx.event(
        _event_type(changes), page_id, ver, {k: current.get(k) for k in changes}, dict(changes)
    )


def _event_type(changes: Mapping[str, JsonValue]) -> str:
    """`revised` (the body) · `moved` (the parent, the title, kind or summary perhaps with it —
    a move shows in Activity before them, #67) · `renamed` (the title) · `described` (the kind or
    the summary)."""
    if "body" in changes:
        return f"{PAGE}.revised"
    if "parent" in changes:
        return MOVED
    if "title" in changes:
        return f"{PAGE}.renamed"
    return f"{PAGE}.described"


PAGE_HANDLERS = {"page.revise": revise, "page.edit": edit, "page.append": append}
# Common verbs a page answers with its own handler instead of `entity_writes` (type, verb).
VERB_HANDLERS = {(PAGE, "update"): revise}

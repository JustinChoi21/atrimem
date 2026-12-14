"""Atrium operations CLI (ARCHITECTURE §1 · §10 · REQ-084) — init · backup · restore ·
restore-check · serve · user · token · lint · links · import · index · eval.

`init` also creates the config's `[[bootstrap.users]]` as members through the write function, once:
each is a commit in the change log (ARCHITECTURE §8).

`serve` runs the console (one process, one worker — ADR-007 ①); it migrates the database first,
with a snapshot (REQ-013), and takes the daily backup while it runs (`[backup]` — REQ-084). Members
sign in at `/login`.

`restore-check` rehearses a restore into a scratch folder and compares it with the live folder; see
`atrium/cli/restore_check.py`. `restore-check --sealed` checks the sealed slots without a key.

With `[backup] recipients` the archives are sealed with age (ADR-020). `restore` and `restore-check`
take the age secret key only with `--identity-stdin`: typed without echo at a terminal, or piped in
(e.g. from a password manager's command-line tool). It is handed to `age` through a pipe and never
written to disk, the environment or a log.

`user invite` / `user reset` print a one-time link for a member's first or new password
(ADR-006 ① — Atrium sends no mail); see `atrium/cli/users.py`.

`token create` / `list` / `revoke` manage personal access tokens for MCP clients (ADR-006 ④) and
capture devices (`--scope capture` — ADR-022) and calendar subscriptions (`--scope feed` — ADR-023);
`list` and `revoke` also cover OAuth connections (`oauth-<n>` — ADR-006 ⑤); see
`atrium/cli/tokens.py`.

`links backfill-mentions` draws every page's `mentions` from its body once, as one `system` commit
(#66); running it again changes nothing. See `atrium/cli/links.py`.

`lint` prints the recording-rule report over pages (#55), with the backup line (#89), and only reads
the database; `lint --write W-<n>` saves it as that page's next revision as the acting admin. See
`atrium/cli/lint.py`.

`import plan <bundle> [--recommendation f.json]` previews importing a bundle (`atrium.import/1` —
ADR-019): what would be created, updated or left, and what to fix first. It only reads the database;
`import apply` writes it as one undoable commit (a dry run without `--yes`). See
`atrium/cli/imports.py`.
`import survey · convert --from obsidian <vault>` and `import todo <bundle>` come before them — a
vault into a bundle and the pages the user's AI fills; see `atrium/cli/import_obsidian.py`.

`index` prints the area index pages of `[index] areas` (#94) and only reads the database;
`index --write` saves each changed one as its page's next revision (`via=system`). See
`atrium/cli/index_pages.py`.

Extensions (#146): the commands of every installed extension (`atrium.extensions` entry points —
found by `atrium.app.wiring.discover_extensions`) are added after these. When an extension cannot be
loaded or clashes with the core or another one, every command refuses with all the reasons.
`init` and `serve` apply their migrations after the core's (#147); `backup` lists them in the
manifest; `restore` and `restore-check` refuse an archive whose database is newer than one of them
and warn about a namespace no installed extension owns (its rows are kept, not shown).

`eval recall <questions.toml>` measures whether `search` returns the expected pages, through the MCP
`search` tool with its defaults (#105), and only reads the database; `--json` keeps a report and
`--compare <previous.json>` shows what changed. See `atrium/cli/eval_recall.py`.

Run from the repo root: `uv run python -m atrium.cli <command> [--data DIR]` — or `atrium <command>`
where the package is installed (a wheel, or `uv run atrium` in the checkout — #145; `atrium
--version` prints the installed version). The data folder
defaults to `$ATRIUM_DATA`, else `./data`. Every command checks the SQLite library first and
refuses to run with the reason when it cannot hold Atrium's search index (ADR-014 ④).
"""

import argparse
import getpass
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeAlias

import atrium.cli.eval_recall as eval_recall
import atrium.cli.import_obsidian as import_obsidian
import atrium.cli.imports as imports
import atrium.cli.index_pages as index_pages
import atrium.cli.links as links
import atrium.cli.lint as lint
import atrium.cli.restore_check as restore_check
import atrium.cli.tokens as tokens
import atrium.cli.users as users
from atrium.app.extensions import ExtensionError
from atrium.app.web.server import serve
from atrium.app.wiring import (
    Platform,
    app_version,
    assemble,
    backup_plan,
    discover_extensions,
    prepare,
    read_config,
)
from atrium.core.config.datafolder import prepare_data_folder, write_example_config
from atrium.core.config.loader import ConfigError
from atrium.core.config.schema import AtriumConfig
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.extension import Command, CommandContext, Extension
from atrium.core.domain.import_bundle import BundleError
from atrium.core.i18n import CatalogError
from atrium.core.registry import RegistryError
from atrium.core.service import (
    BootstrapError,
    BootstrapMember,
    Rejected,
    Service,
    bootstrap_members,
)
from atrium.core.service.search_rebuild import rebuild_if_empty
from atrium.core.store.backup import BackupError, restore_archive
from atrium.core.store.compat import UnsupportedSQLiteError, check_sqlite
from atrium.core.store.connection import StoreError, open_db
from atrium.core.store.daily_backup import take_backup
from atrium.core.store.housekeeping import prune_pre_migration_snapshots
from atrium.core.store.migrate import MigrationError, migrate
from atrium.core.store.page_audit import open_read_only
from atrium.core.store.seal import SealError, check_identity

# The console scripts (pyproject `[project.scripts]`): the code name first, then the public name.
COMMAND_NAMES = ("atrium", "atrimem")
DATA_ENV = "ATRIUM_DATA"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DEFAULT_DATA = "data"
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
IDENTITY_PROMPT = "age secret key (AGE-SECRET-KEY-1…, not shown): "
Commands: TypeAlias = "argparse._SubParsersAction[argparse.ArgumentParser]"
_EXPECTED_ERRORS = (
    UnsupportedSQLiteError,
    ConfigError,
    MigrationError,
    BackupError,
    SealError,
    StoreError,
    RegistryError,
    CatalogError,
    BootstrapError,
    Rejected,
    users.UserCommandError,
    tokens.TokenCommandError,
    lint.LintCommandError,
    imports.ImportCommandError,
    index_pages.IndexCommandError,
    eval_recall.EvalCommandError,
    OSError,
)


def _now() -> datetime:
    return datetime.now(UTC)


def cmd_init(folder: DataFolder, platform: Platform) -> None:
    for path in prepare_data_folder(folder):
        print(f"created {path}")
    if write_example_config(folder):
        print(f"created {folder.config_file} from the Example Co template — edit it, then restart")
    config = read_config(folder.config_file, platform)
    registry = platform.registry
    conn = open_db(folder.db)
    try:
        result = migrate(conn, folder.backups_dir, namespaces=platform.namespaces)
        rebuilt = rebuild_if_empty(conn, registry)
        created = _bootstrap(Service(conn, registry, config.enabled_types), config)
    finally:
        conn.close()
    prune_pre_migration_snapshots(folder.backups_dir)
    if result.snapshot is not None:
        print(f"snapshot before migrating: {result.snapshot}")
    print(f"schema version {result.from_version} -> {result.to_version}")
    for name, (before, after) in result.namespaces.items():
        print(f"schema namespace {name} {before} -> {after}")
    for warning in result.warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    if rebuilt:
        print(f"search index rebuilt: {rebuilt} row(s)")
    for line in created:
        print(line)
    print(f"ready: {config.company.name} at {folder.root}")


def _bootstrap(service: Service, config: AtriumConfig) -> list[str]:
    members = [BootstrapMember(u.name, u.email, u.role) for u in config.bootstrap_users]
    applied = bootstrap_members(service, members)
    return [f"created member {a.target} (commit #{a.seq})" for a in applied]


def cmd_backup(folder: DataFolder, platform: Platform) -> None:
    config = read_config(folder.config_file, platform)
    path = take_backup(folder, backup_plan(config, platform), _now())
    print(f"backup written: {path}")


def read_identity(wanted: bool) -> str | None:
    """The age secret key from standard input when `--identity-stdin` was given (ADR-020 ④).

    At a terminal it is read without echo (getpass); otherwise standard input is read to its end.
    It stays in memory only.
    """
    if not wanted:
        return None
    text = getpass.getpass(IDENTITY_PROMPT) if sys.stdin.isatty() else sys.stdin.read()
    return check_identity(text)


def seals_backups(folder: DataFolder, platform: Platform) -> bool:
    """Whether the data folder's config lists `[backup] recipients` — its backups are sealed, so a
    plaintext archive is not one of its own (ADR-020 Amendment 2026-12-13). No config: False."""
    if not folder.config_file.exists():
        return False
    return bool(read_config(folder.config_file, platform).backup.recipients)


def cmd_restore(
    folder: DataFolder,
    archive: Path,
    force: bool,
    identity: str | None,
    platform: Platform,
    allow_plaintext: bool = False,
) -> None:
    sealed_only = not allow_plaintext and seals_backups(folder, platform)
    result = restore_archive(
        archive,
        folder,
        _now(),
        force=force,
        identity=identity,
        namespaces=platform.namespaces,
        require_sealed=sealed_only,
    )
    prepare_data_folder(folder)  # recreate missing folders and re-tighten secret permissions
    if result.pre_restore_snapshot is not None:
        print(f"previous database saved to {result.pre_restore_snapshot}")
    print(f"restored {archive} (made {result.created_at}, schema version {result.schema_version})")
    for ext in result.extensions:
        version = ext.version or "not installed"
        print(f"archive extension: {ext.name} {version} (schema {ext.schema})")
    for warning in result.warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    print("restart Atrium to apply any pending migrations")


def cmd_restore_check(
    folder: DataFolder, archive: Path | None, identity: str | None, platform: Platform
) -> bool:
    """Rehearse a restore; True when the restored folder matches the live one."""
    plan = backup_plan(read_config(folder.config_file, platform), platform)
    result = restore_check.rehearse(
        folder,
        archive,
        _now(),
        lambda: take_backup(folder, plan, _now()),
        identity,
        platform.namespaces,
    )
    for line in restore_check.report_lines(result):
        print(line)
    return not result.differences


def cmd_restore_check_sealed(folder: DataFolder, platform: Platform) -> bool:
    """Check the sealed slots without a key; True when all are sound and the newest is fresh."""
    plan = backup_plan(read_config(folder.config_file, platform))
    result = restore_check.check_sealed(folder.backups_dir, plan, _now())
    for line in restore_check.sealed_report_lines(result):
        print(line)
    return result.ok


SEAL_WARNING = (
    "WARNING: backups cannot be sealed: {problem}\n"
    "WARNING: Atrium is running, but every backup fails until age works — "
    "backups are never written unencrypted (ADR-020)"
)


def cmd_serve(folder: DataFolder, host: str, port: int, platform: Platform) -> None:
    assembled = assemble(folder, platform=platform)
    if assembled.backup_seal_problem is not None:
        print(
            SEAL_WARNING.format(problem=assembled.backup_seal_problem), file=sys.stderr, flush=True
        )
    if assembled.docs_problem is not None:
        print(f"WARNING: {assembled.docs_problem}", file=sys.stderr, flush=True)
    for warning in assembled.warnings:
        print(f"WARNING: {warning}", file=sys.stderr, flush=True)
    print(f"serving {folder.root} at http://{host}:{port}", flush=True)
    with assembled.backups:  # the daily backup runs alongside the server (REQ-084)
        serve(assembled.console.app(), host, port, assembled.trusted_proxies)


def cmd_user(folder: DataFolder, args: argparse.Namespace, platform: Platform) -> None:
    assembled = assemble(folder, platform=platform)
    try:
        if args.user_command == "invite":
            report = users.invite(assembled, args.email, args.name, args.role, args.by)
        else:
            report = users.reset(assembled, args.email, args.by)
    finally:
        assembled.service.conn.close()
    for line in users.report_lines(report):
        print(line)


def cmd_token(folder: DataFolder, args: argparse.Namespace, platform: Platform) -> None:
    assembled = assemble(folder, platform=platform)
    try:
        if args.token_command == "create":
            days = None if args.no_expiry else args.expires_in_days
            feed = tokens.feed_filter(
                args.scope, args.assignee, args.priority, args.agent_mail, args.mask_titles
            )
            issued = tokens.create(assembled, args.member, args.name, args.scope, days, feed)
            lines = tokens.created_lines(issued, assembled.console.settings.base_url)
        elif args.token_command == "revoke":
            tokens.revoke(assembled, args.id)
            lines = [f"token {args.id} revoked"]
        else:
            who = tokens.member_id(assembled, args.member) if args.member else None
            listed = assembled.tokens.listed(who)
            lines = tokens.listed_lines(listed, assembled.oauth.connections(who))
    finally:
        assembled.service.conn.close()
    for line in lines:
        print(line)


def cmd_lint(folder: DataFolder, target: str | None, by: str | None, platform: Platform) -> None:
    """Print the report; with `target`, save it as that page's next revision instead."""
    if target is None:
        conn = open_read_only(folder.db)
        try:
            config = read_config(folder.config_file, platform)
            report = lint.build_report(
                conn,
                platform.registry,
                _now(),
                base_url=config.server.base_url,
                backups_dir=folder.backups_dir,
                map_page=config.lint.map_page,
                speaker=config.lint.speaker,
                timezone=config.company.timezone,
            )
        finally:
            conn.close()
        print(report.markdown, end="")
        return
    config = read_config(folder.config_file, platform)
    target = lint.report_page(target, config.lint.map_page)
    assembled = assemble(folder, platform=platform)
    try:
        report = lint.build_report(
            assembled.service.conn,
            assembled.service.registry,
            _now(),
            exclude=target,
            base_url=config.server.base_url,
            backups_dir=folder.backups_dir,
            map_page=config.lint.map_page,
            speaker=config.lint.speaker,
            timezone=config.company.timezone,
        )
        revision, seq = lint.write_report(assembled, target, report.markdown, by)
    finally:
        assembled.service.conn.close()
    print(report.markdown.splitlines()[0])
    if seq is None:
        print(f"report unchanged: {target} already holds it ({revision})")
    else:
        print(f"report saved to {target} as {revision} (commit #{seq})")


def cmd_links(folder: DataFolder, by: str | None, platform: Platform) -> None:
    assembled = assemble(folder, platform=platform)
    try:
        filled = links.backfill_mentions(assembled, by)
    finally:
        assembled.service.conn.close()
    for line in links.report_lines(filled):
        print(line)


def cmd_import_plan(folder: DataFolder, bundle: str, recommendation: Path | None) -> bool:
    """Print the plan; False (with every problem on stderr) when the bundle is not valid."""
    try:
        read = imports.read_bundle(imports.bundle_folder(folder, bundle))
        chosen = (
            None
            if recommendation is None
            else imports.read_recommendation(recommendation, read.manifest)
        )
    except BundleError as invalid:
        for line in imports.issue_lines(invalid):
            print(f"atrium import plan: {line}", file=sys.stderr)
        return False
    plan = imports.plan_bundle(folder.db, read, chosen)
    for line in imports.report_lines(plan, read, recommendation):
        print(line)
    return True


def _import_parser(commands: Commands) -> None:
    group = commands.add_parser("import", help="bring a wiki in from an import bundle")
    actions = group.add_subparsers(dest="import_command", required=True)
    plan = actions.add_parser("plan", help="preview an import bundle (reads only)")
    plan.add_argument("bundle", help="the bundle folder, or a batch name under imports/")
    plan.add_argument(
        "--recommendation", type=Path, help="a structure recommendation (JSON) to follow"
    )
    imports.add_apply_parser(actions)
    import_obsidian.add_parsers(actions)


def _links_parser(commands: Commands) -> None:
    group = commands.add_parser("links", help="relations the server draws from text")
    actions = group.add_subparsers(dest="links_command", required=True)
    fill = actions.add_parser(
        "backfill-mentions", help="draw every page's mentions from its body (safe to rerun)"
    )
    fill.add_argument("--by", help="acting admin P-<n> (default: the only active admin)")


def _lint_parser(commands: Commands) -> None:
    check = commands.add_parser(
        "lint", help="recording-rule report over pages (reads only unless --write)"
    )
    check.add_argument(
        "--write", metavar="W-n", help="save the report as this page's next revision"
    )
    check.add_argument(
        "--by", help="acting admin P-<n> for --write (default: the only active admin)"
    )


def _token_parser(commands: Commands) -> None:
    token = commands.add_parser("token", help="MCP connections: personal access tokens · OAuth")
    actions = token.add_subparsers(dest="token_command", required=True)
    create = actions.add_parser("create", help="issue a token (printed once)")
    create.add_argument("member", help="the member's email or P-<n>")
    create.add_argument("--name", required=True, help="the client name, e.g. 'Claude Code laptop'")
    create.add_argument("--scope", choices=tokens.SCOPES, required=True)
    expiry = create.add_mutually_exclusive_group()
    expiry.add_argument("--expires-in-days", type=int, default=tokens.DEFAULT_EXPIRY_DAYS)
    # retired in issue #199: still parsed, so the command can say what to give instead
    expiry.add_argument("--no-expiry", action="store_true", help=argparse.SUPPRESS)
    # A task feed token's filters (ADR-023 ⑥ ⑦) — kept on the token; refused with another scope.
    feed = create.add_argument_group("task feed (--scope feed)")
    feed.add_argument("--assignee", choices=tokens.ASSIGNEES, help="default me_or_none")
    feed.add_argument("--priority", help="comma-separated, e.g. p1,p2 (default all)")
    feed.add_argument("--agent-mail", choices=tokens.AGENT_MAIL, help="default exclude")
    feed.add_argument("--mask-titles", action="store_true", help="events say only the task id")
    listing = actions.add_parser("list", help="tokens and OAuth connections, without secrets")
    listing.add_argument("member", nargs="?", help="only this member's (email or P-<n>)")
    revoke = actions.add_parser("revoke", help="stop a token or an OAuth connection at once")
    revoke.add_argument("id", help="<n> for a token, oauth-<n> for an OAuth connection")


def _user_parser(commands: Commands) -> None:
    user = commands.add_parser("user", help="one-time links for team members (before Settings)")
    actions = user.add_subparsers(dest="user_command", required=True)
    invite = actions.add_parser("invite", help="link to set the first password (adds the member)")
    invite.add_argument("email")
    invite.add_argument("--name", help="the new member's name (needed when the email is new)")
    invite.add_argument("--role", choices=users.ROLES, default=users.ROLES[0])
    invite.add_argument("--by", help="acting admin P-<n> (default: the only active admin)")
    reset = actions.add_parser("reset", help="link to choose a new password")
    reset.add_argument("email")
    reset.add_argument("--by", help="acting admin P-<n> (default: the only active admin)")


def _identity_flag(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--identity-stdin",
        action="store_true",
        help="read the age secret key from standard input (needed for an encrypted archive)",
    )


def _prog() -> str:
    """The command as invoked — `atrimem` or `atrium` (issue 210); `atrium` for `python -m`."""
    name = Path(sys.argv[0]).name
    return name if name in COMMAND_NAMES else COMMAND_NAMES[0]


def _core_parser() -> tuple[argparse.ArgumentParser, Commands]:
    prog = _prog()
    parser = argparse.ArgumentParser(prog=prog, description="Atrium operations")
    parser.add_argument("--version", action="version", version=f"{prog} {app_version()}")
    parser.add_argument(
        "--data",
        type=Path,
        default=Path(os.environ.get(DATA_ENV, DEFAULT_DATA)),
        help=f"data folder (default: ${DATA_ENV} or ./{DEFAULT_DATA})",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create the data folder, config and database")
    commands.add_parser("backup", help="write today's backup archive into backups/")
    restore = commands.add_parser("restore", help="restore a backup archive into the data folder")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--force", action="store_true", help="replace an existing database")
    restore.add_argument(
        "--allow-plaintext",
        action="store_true",
        help="restore an unencrypted archive although this install seals its backups",
    )
    _identity_flag(restore)
    check = commands.add_parser(
        "restore-check", help="restore a backup into a scratch folder and compare (rehearsal)"
    )
    check.add_argument("archive", type=Path, nargs="?", help="default: take a backup first")
    _identity_flag(check)
    check.add_argument(
        "--sealed", action="store_true", help="check the sealed slots without a key (reads only)"
    )
    serve_cmd = commands.add_parser("serve", help="run the console web server")
    serve_cmd.add_argument("--host", default=DEFAULT_HOST)
    serve_cmd.add_argument("--port", type=int, default=DEFAULT_PORT)
    _user_parser(commands)
    _token_parser(commands)
    _lint_parser(commands)
    _links_parser(commands)
    _import_parser(commands)
    index_pages.add_parser(commands)
    eval_recall.add_parser(commands)
    return parser, commands


def core_commands() -> frozenset[str]:
    """The core's own subcommand names — an extension command must not take one (#146)."""
    return frozenset(_core_parser()[1].choices)


def _parser(extra: Sequence[Command] = ()) -> argparse.ArgumentParser:
    """The core's commands, then each extension's (already checked not to clash)."""
    parser, commands = _core_parser()
    for command in extra:
        command.add_arguments(commands.add_parser(command.name, help=command.help))
    return parser


def run_extension_command(folder: DataFolder, args: argparse.Namespace, platform: Platform) -> int:
    """An extension's command, with the config read (and checked) first."""
    command = next(c for c in platform.commands if c.name == args.command)
    config = read_config(folder.config_file, platform)
    code = command.run(CommandContext(folder, args, config.extensions))
    return EXIT_OK if code is None else code


def _start(extensions: Sequence[Extension] | None) -> Platform:
    """The core with the installed extensions — or with `extensions`, when a test gives them."""
    found = discover_extensions() if extensions is None else tuple(extensions)
    return prepare(found, core_commands())


def main(argv: Sequence[str] | None = None, extensions: Sequence[Extension] | None = None) -> int:
    try:
        platform = _start(extensions)
    except (ExtensionError, RegistryError) as exc:
        print(f"atrium: {exc}", file=sys.stderr)
        return EXIT_FAILED
    args = _parser(platform.commands).parse_args(argv)
    folder = DataFolder(args.data.resolve())
    try:
        check_sqlite()
        return _dispatch(folder, args, platform)
    except _EXPECTED_ERRORS as exc:
        print(f"atrium {args.command}: {exc}", file=sys.stderr)
        return EXIT_FAILED


def _dispatch(folder: DataFolder, args: argparse.Namespace, platform: Platform) -> int:
    if args.command in {c.name for c in platform.commands}:
        return run_extension_command(folder, args, platform)
    if args.command == "init":
        cmd_init(folder, platform)
    elif args.command == "backup":
        cmd_backup(folder, platform)
    elif args.command == "restore-check" and args.sealed:
        if args.archive is not None or args.identity_stdin:
            print("atrium restore-check: --sealed takes no archive and no key", file=sys.stderr)
            return EXIT_USAGE
        if not cmd_restore_check_sealed(folder, platform):
            return EXIT_FAILED
    elif args.command == "restore-check":
        identity = read_identity(args.identity_stdin)
        if not cmd_restore_check(folder, args.archive, identity, platform):
            return EXIT_FAILED
    elif args.command == "serve":
        cmd_serve(folder, args.host, args.port, platform)
    elif args.command == "user":
        cmd_user(folder, args, platform)
    elif args.command == "token":
        cmd_token(folder, args, platform)
    elif args.command == "lint":
        cmd_lint(folder, args.write, args.by, platform)
    elif args.command == "links":
        cmd_links(folder, args.by, platform)
    elif args.command == eval_recall.COMMAND:
        if not eval_recall.run(folder, args, platform):
            return EXIT_FAILED
    elif args.command == index_pages.COMMAND:
        if not index_pages.run(folder, args, platform):
            return EXIT_FAILED
    elif args.command == "import" and args.import_command in import_obsidian.COMMANDS:
        if not import_obsidian.run(folder, args):  # before apply: its test is "not plan"
            return EXIT_FAILED
    elif args.command == "import" and args.import_command != "plan":
        if not imports.run(folder, args, platform):
            return EXIT_FAILED
    elif args.command == "import":
        if not cmd_import_plan(folder, args.bundle, args.recommendation):
            return EXIT_FAILED
    else:
        identity = read_identity(args.identity_stdin)
        cmd_restore(folder, args.archive, args.force, identity, platform, args.allow_plaintext)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

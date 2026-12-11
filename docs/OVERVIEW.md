# AtriMem overview (English)

> **유형**: 참고-입력 · **정본여부**: 비정본 · **갱신**: 2026-12-11

A one-page introduction for English readers. The design documents in this folder are written in Korean and
are the source of truth; this page only points into them. The code, its comments and the UI are English.

## What it is

AtriMem is a self-hosted memory for one person and the AI apps they use. It keeps wiki pages and tasks in a
small server that you run on your own machine or a cheap VM. You read and edit them in a web console; Claude,
ChatGPT, coding agents and other AI apps read and write the same data over MCP (Model Context Protocol).
Every change, by a person or an AI, is recorded with who made it and through which app, can be reviewed on
one screen and can be undone.

What it deliberately does not do: the server never calls an LLM (no API keys, no token costs), never pulls
data from mail, calendars or chat (AI apps push organised notes in), never sends mail, and never deletes on
request from the UI or an AI — "delete" is a retraction that can be restored. The full list of non-goals is
in `official/PRD.md` §3; the invariants that CI enforces are in `official/REQUIREMENTS.md` §1.

The project's code name is **Atrium**: the Python module, the config file and the deploy files keep it, and
`atrium` is a second name for the `atrimem` command.

## Architecture on one page

```
 browser (console)        AI apps (MCP: PAT or OAuth)        phone / scripts (capture token)
        │                            │                                  │
        └──────────── HTTPS front door (tunnel or reverse proxy) ──────┘
                                     │  HTTP on 127.0.0.1
 ┌──────────────── one Python process (Starlette + uvicorn, 1 worker) ──────────────┐
 │ app/web  server-rendered console (Jinja2)     app/mcp  MCP server (official SDK)  │
 │                      └──────────── core/service ────────────┘                     │
 │        reads · the single write function apply() · action catalog and grades     │
 │ core/registry  declarative type definitions (TOML) → validation, MCP schemas,     │
 │                console screens, search index                                      │
 │ core/store     SQLite: one table per type · links · external refs · change log    │
 │                (commits + commit_events) · FTS5 trigram search                    │
 └──────────────────────────────────────────────────────────────────────────────────┘
                                     │
                       data folder: atrium.sqlite · config/ · secrets/ · backups/
```

- **One write path.** The console, MCP tools and the CLI all call one write function. A command is one SQLite
  transaction that writes the rows and the change log together, so the history is complete and undo is exact
  (ADR-002, ADR-003).
- **Types from a registry.** Each type (today: Person, Task, Page) is a TOML file. Validation, MCP input
  schemas, console list/detail/edit screens and the search index are generated from it; type-specific rules
  live in `atrium/core/domain` (ADR-013).
- **AI is a guest.** An AI connection never has more rights than the person who connected it. Actions graded
  `human` (retract, restore, undo, permanent delete, settings, tokens) exist only in the console. Pages marked
  sensitive are hidden from a connection unless its sensitive-read switch is on (ADR-021). Writes that look
  like secrets or identity numbers are refused.
- **Auth.** Local accounts with one-time invite links; personal access tokens for coding agents; an OAuth
  authorization server (from the MCP SDK) for the Claude and ChatGPT apps (ADR-006, ADR-010).
- **Small to run.** One process, one SQLite file, no outside services. Daily backups in the data folder,
  optionally sealed with age (ADR-020). A container image and compose file for Linux, launchd agents for macOS
  (ADR-005, ADR-016).
- **Extensions.** Types, screens and commands beyond the core are added as extensions through documented
  extension points, without forking the core (ADR-017).

Code layout: `atrium/core/` (engine, no web or SDK imports outside adapter files) · `atrium/app/` (assembly:
web console, MCP server, `wiring.py`) · `atrium/cli/` (operations CLI) · `ops/` (generators, demo seed, deploy
files) · `tests/` (synthetic data only). Import direction is checked by `tests/test_import_rules.py`.

## Where the Korean documents are

| Document | What |
|---|---|
| `INDEX.md` | Map of every document and the ID schemes |
| `official/PRD.md` | Problem, goals, scenarios, non-goals, success metrics |
| `official/REQUIREMENTS.md` | Trust and safety invariants (§1) and functional requirements (§2) |
| `official/ARCHITECTURE.md` | Layers, data model, write path, auth, config, dependencies |
| `official/SCREENS.md` | Console screens and the MCP tool list |
| `official/RUNBOOK.md` | Install, update, rollback, backups, restores |
| `official/DEV-WORKFLOW.md` | Dev setup, branches, PRs, CI, merge gate (English summary: `CONTRIBUTING.md`) |
| `decisions/` | Architecture decision records (ADR index: `decisions/README.md`) |

Machine translation of these files works well enough to follow them; ask in an issue if a passage matters to
your change.

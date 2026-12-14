# AtriMem

**A self-hosted memory for you and your AI apps.** AtriMem keeps your wiki pages and tasks in one small
server that you run yourself. You read and edit them in a web console; Claude, ChatGPT and other AI apps read
and write the same pages over [MCP](https://modelcontextprotocol.io) (Model Context Protocol). Every change,
by a person or an AI, is recorded and can be reviewed and undone.

Website: [atrimem.com](https://atrimem.com)

> Status: early (v0.1). The command is `atrimem`. The project's code name is **Atrium**: the Python module
> (`atrium`), the config file and the deploy files keep that name, and `atrium` works as a second name for
> the same command.

Screenshots from the made-up demo workspace (see "Try the demo"):

| Today | Memory map |
|---|---|
| ![Today: changes to review, quick note, tasks handed to you and due today](docs/images/today.png) | ![Memory map: pages and tasks as a 3D cloud grouped by area](docs/images/memory-map.png) |
| **Pages** | **Tasks** |
| ![Pages: kinds, summaries and which AI app changed each page](docs/images/pages.png) | ![Tasks: status, priority, due date and who a task was promised to](docs/images/tasks.png) |

## What it does

- **Pages and tasks** in a tree of areas, with links between them, full-text search and Markdown bodies.
- **An MCP server** at `/mcp`: AI apps list, search, read, create and edit pages and tasks with the same rules
  as the console (`list`, `search`, `get`, `create`, `edit_page`, `append_page`, `set_task_status`, …).
- **Every change is recorded** — who or which AI client made it, the revision before and after, and an undo.
  A review screen shows what the AI apps changed.
- **Sensitive pages stay hidden from AI apps** unless you switch reading on for a connection. Writes that look
  like passwords or keys are refused.
- **Connections you control**: personal access tokens for coding agents, OAuth for the Claude and ChatGPT apps,
  each with its own scope (read, write or capture) and revocable at any time.
- **Backups**: a daily archive in the data folder (optionally sealed with [age](https://age-encryption.org)),
  restore and a restore rehearsal from the command line.
- **Small to run**: one Python process and one SQLite database, bound to `127.0.0.1` by default.

## Requirements

- Python 3.11 and [uv](https://docs.astral.sh/uv/)
- macOS or Linux (Docker image and compose files are in `ops/deploy/`)
- For the Claude or ChatGPT apps: a public HTTPS address in front of the server (a tunnel or reverse proxy)

## Quick start (on your own machine)

```bash
git clone https://github.com/JustinChoi21/atrimem.git
cd atrimem
uv sync --frozen

# 1. Create a data folder. It starts with an example config and one example admin (alex@example.com).
uv run atrimem --data ./data init

# 2. Edit ./data/config/atrium.toml: your name and time zone under [company], your email under
#    [[bootstrap.users]] (before the first init, or invite yourself in step 3), and for a local trial
#    base_url = "http://127.0.0.1:8000" under [server].

# 3. Get a one-time link to set the admin's password (AtriMem sends no email; the link is printed once).
uv run atrimem --data ./data user invite alex@example.com

# 4. Start the server and open the link from step 3, then http://127.0.0.1:8000
uv run atrimem --data ./data serve
```

`--data` can be left out when `$ATRIUM_DATA` is set or the folder is `./data`.

## Connect an AI app

**Claude Code and other coding agents** — a personal access token (shown once):

```bash
uv run atrimem --data ./data token create alex@example.com --name "Claude Code laptop" --scope write
claude mcp add --transport http atrimem http://127.0.0.1:8000/mcp --header "Authorization: Bearer <token>"
```

Revoke it any time with `atrimem token revoke <id>`; `atrimem token list` shows every connection.

**Claude app, Cowork and ChatGPT** — OAuth connectors. Put the server behind public HTTPS, set
`base_url` to that address and `oauth = true` under `[mcp]`, restart, then add a custom connector whose URL
is `https://<your-address>/mcp`. The app finds the OAuth settings itself; you sign in to AtriMem and choose
read-only or read-and-write on its consent screen.

## Try the demo

A made-up workspace (a small bakery's 90 days: about 150 pages, 60 tasks and 600 revisions) for screenshots
and demos — never your own data:

```bash
uv run python -m ops.demo.seed ./demo --lang en
uv run atrimem --data ./demo user invite owner@example.com
uv run atrimem --data ./demo serve --port 8791
```

## Run it for real

- **Docker / Linux host**: `ops/deploy/` (image, `compose.yaml`, `atrium-ctl` for install, update, rollback
  and backups).
- **macOS host**: `ops/deploy/macos/` (launchd agents for the server and backup copies).
- Step-by-step operation, backups and restores: `docs/official/RUNBOOK.md`.

## Documentation

The design documents are written in Korean; code, UI and these top-level files are in English.
Start with [docs/OVERVIEW.md](docs/OVERVIEW.md), a one-page English overview of what AtriMem is, how it is
built and where each Korean document lives.

- `docs/INDEX.md` — map of all documents
- `docs/official/` — product requirements, architecture, screens, runbook, dev workflow
- `docs/decisions/` — architecture decision records (ADRs)

## Contributing and security

- Contributions are welcome — read [CONTRIBUTING.md](CONTRIBUTING.md) (commits need a DCO sign-off).
  AI coding agents follow [AGENTS.md](AGENTS.md).
- Found a vulnerability? Please report it privately as described in [SECURITY.md](SECURITY.md), not in a
  public issue.

## License

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE). "AtriMem" is the project's name; the license does not
grant use of it as a trademark.

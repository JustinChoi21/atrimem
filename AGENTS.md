# AGENTS.md — instructions for AI coding agents

> **유형**: 운영-런북 · **정본여부**: 정본 · **갱신**: 2026-12-11

This file is for AI coding agents (Claude Code, Codex and others) and the people who run them. Claude Code
reads it through `CLAUDE.md`; Codex reads it directly. Human contributors start at `CONTRIBUTING.md`; the same
rules apply.


## Where things are

- Entry points: this file → `docs/INDEX.md` (document map) → the GitHub issue board. Check INDEX before
  adding a new document.
- `docs/decisions/` is the ADR log, the self-contained source of decisions (its `README.md` index is
  generated). Read it before changing code. Design-tool output (brainstorms, plans) is not committed —
  summarise a decision as an ADR; keep process notes in git-ignored scratch.
- `docs/derived/` holds visual projections of the official docs and the as-built code (reference only;
  committed). Decisions live in ADRs and REQs.
- The design documents are written in Korean. Code, commit subjects, PR titles and user-facing UI text are
  English. Reply to the person you work for in their language.

## Code and documents

- Trust and safety invariants (`docs/official/REQUIREMENTS.md` §1, REQ-001 onwards): **the document is the
  norm** — code that disagrees is a defect.
- Other technical detail: **the as-built code is the source** — on a mismatch, fix the document to match the
  code, or mark it `[미결]` and open an issue.
- A PR that changes code updates the affected documents in the same PR (or leaves `[미결]` + an issue) and
  says so in one `Docs:` line of the PR body.

## Absolute rules (data boundary)

1. **No real data and no real names enter this repository by any path.** `tests/` holds synthetic scenarios only.
2. **Structural absence policies** (capabilities this project chose never to have in code) are enforced in CI
   by `tests/test_policy_scan.py`. The list lives in REQUIREMENTS §1 and stays 1:1 with the test's token table.
3. **Never commit secrets or credentials.** `.env` is git-ignored; CI runs a secret scan.

## Layout

- `atrium/core/` = shared engine (contracts and domain logic — third-party imports only in adapter files) ·
  `atrium/app/` = this project's assembly (`atrium/app/wiring.py` is the only assembly point).
- `atrium/cli/` = operations CLI (`python -m atrium.cli`, installed as `atrimem` and `atrium`) · `ops/` = dev scripts,
  generators, deploy files (`ops/deploy/`) and the old entry point shim (`python -m ops.atrium`) ·
  `tests/` = synthetic only · `docs/` = `official/` · `decisions/` · `derived/` · `INDEX.md`.
- Import direction is enforced in CI by `tests/test_import_rules.py` — on a violation, first decide whether
  the table itself should change.
- The public name is AtriMem: the distribution and command are `atrimem`. The code name `atrium` stays for
  the Python module, the `atrium` command (the same CLI) and the data folder's names.

## Coding principles

- Determinism first — do not hand to an LLM what code can do.
- Python 3.11 · standard library first · single responsibility · functions of 50 lines or fewer · named
  constants instead of magic numbers · explicit error handling.
- New features and bug fixes come with synthetic tests named after behaviour.

## Environment and commands (source: `docs/official/DEV-WORKFLOW.md`)

- Dependencies: `uv sync --frozen` (once, right after creating a worktree).
- The four checks (all green before a commit):
  `uv run pytest -m "not llm and not real_data" -n auto` · `uv run ruff check .` ·
  `uv run ruff format --check .` · `uv run mypy`.
- Docs-only changes need the reduced gate:
  `uv run pytest tests/test_no_internal_markers.py tests/test_doc_headers.py`.

## Git, issues and PRs (source: DEV-WORKFLOW)

- Branch `feature/<issue#>-<slug>` from the **latest `dev`** · **PR base is always `dev`** · promoting
  `dev → main` and tags are done by a person.
- **One worktree and branch per session.** Never implement the same issue in two sessions at once.
- PR body: `Closes #N` (last PR of the issue) or `Refs #N`, plus one `Docs:` line. Conventional commits.
- **Contribution flow**: issue → branch → PR → CI → a maintainer reviews and merges
  (ADR-018 · DEV-WORKFLOW §기여 흐름). **AI coding sessions stop at the PR** — no merge, no deploy, no
  changes to anyone's running data. Write any call made outside the issue's scope under `AC 밖 판단` in the PR body.
- Commits to the public repository carry a DCO sign-off (`git commit -s`, see `CONTRIBUTING.md`).
- Issue numbers in code comments (`#123`, "issue 134") refer to the tracker from before the public release,
  not to this repository's issues.

## Document governance

- Files under `docs/` and these agent files carry one header line:
  `> **유형**: 정본-스펙 · **정본여부**: 정본 · **갱신**: YYYY-MM-DD`.
  Six types: `정본-스펙`/`결정-로그`/`운영-런북`/`작업-관리`/`참고-입력`/`기록-아카이브`.
  **`갱신` is a date only** — no change summaries in the header (they made parallel PRs conflict).
  `tests/test_doc_headers.py` enforces it. The community files `README.md`, `CONTRIBUTING.md` and
  `SECURITY.md` carry no header.
- Open items, three tracks: work that ends in a commit → a GitHub issue, **only once it starts** · backlog →
  checkboxes in the official document · as-built gaps → a `[미결]` tag in the document.
- **Records are not rewritten** — archive and record documents are never edited after the fact.

# Contributing to AtriMem

Thank you for helping. This file covers how to set up, what a pull request needs, and the sign-off every
commit carries. AI coding agents follow [AGENTS.md](AGENTS.md), which states the same rules in more detail.

## Before you start

- For anything larger than a small fix, open an issue first so we can agree on the approach.
- Security problems go through [SECURITY.md](SECURITY.md), never a public issue.
- The design documents in `docs/` are written in Korean. You do not need to read Korean to contribute code:
  code, comments, commit messages, PR titles and UI text are English. Ask in the issue if a document matters
  to your change.
- Issue numbers in code comments and documents (`#123`, "issue 134") refer to the project's tracker from
  before the public release, not to the issues of this repository.

## Set up

You need Python 3.11, [uv](https://docs.astral.sh/uv/) and git.

```bash
uv sync --frozen
```

All four checks must pass before you push:

```bash
uv run pytest -m "not llm and not real_data" -n auto
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

A change to documents only (`docs/**`, top-level `.md`) needs just
`uv run pytest tests/test_no_internal_markers.py tests/test_doc_headers.py`.

## Rules that CI enforces

- **Synthetic data only.** No real data, real names, real addresses or real credentials anywhere — tests,
  fixtures, docs and screenshots included. Use `example.com` addresses and made-up names.
- **No secrets in commits.** CI scans every push and pull request for secrets.
- **Structural absence policies.** Some capabilities are deliberately never in the code (for example sending
  mail); `tests/test_policy_scan.py` fails if they appear. See REQUIREMENTS §1 before arguing with that test.
- **Import direction** between `atrium/core`, `atrium/app`, `atrium/cli` and `ops` is checked by
  `tests/test_import_rules.py`.
- New behaviour and bug fixes come with tests named after the behaviour they check.

## Branches, commits and pull requests

1. Branch from the latest `dev`: `feature/<issue#>-<slug>` (or `fix/…`, `docs/…`).
2. Commit with [Conventional Commits](https://www.conventionalcommits.org) subjects
   (`feat:`, `fix:`, `docs:`, `test:`, `chore:`, `refactor:`, `ci:`) and a DCO sign-off (below).
3. Open the pull request against `dev`, not as a draft once the checks pass. The body needs:
   - `Closes #N` (or `Refs #N` for a partial step), and
   - one `Docs:` line — which documents you updated, or `Docs: none`.
   If you had to decide something the issue did not cover, say so under a heading `AC 밖 판단`
   ("outside the acceptance criteria") so the maintainer can look at it.
4. Keep the branch current with `git merge origin/dev` (no force pushes on shared branches).
5. A maintainer reviews and merges. Releases (`dev → main` and tags) are made by the maintainer.

## Developer Certificate of Origin (DCO)

Every commit must be signed off. By adding the line

```
Signed-off-by: Your Name <your.email@example.com>
```

you certify the [Developer Certificate of Origin 1.1](https://developercertificate.org): that you wrote the
change or otherwise have the right to submit it under the project's license. `git commit -s` adds the line
using your git name and email; `git commit --amend -s` or `git rebase --signoff` fixes commits you forgot.
Use a name you are known by and an email you can be reached at (a GitHub `noreply` address is fine).

Contributions are licensed under the [Apache License 2.0](LICENSE), like the rest of the project
(section 5 of the license). There is no separate contributor license agreement.

Changes written with an AI assistant are welcome; the person who signs off is responsible for them.

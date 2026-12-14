"""Google Calendar two-way sync bridge (ADR-024 · REQ-034).

A separate program, not part of the core server: it keeps one dedicated Google calendar and the
owner's Atrium tasks in step every 60 seconds. It reaches Atrium only through MCP with a bearer
token (`atrium_mcp.py`) and Google only through the Calendar REST API (`google_rest.py`); it never
imports Atrium's store, service or app and never opens the Atrium database.

- `model.py` — the values both sides are reduced to.
- `mapping.py` — pure rules: which tasks go out, `[pN]` titles, the merge with its conflict notes.
- `state.py` — the bridge's own SQLite file (pairs, last synced values, cursors; no secrets).
- `google.py` — the calendar interface the engine uses, and the Google JSON translation.
- `google_tasks.py` · `google_tasks_rest.py` — the Google Tasks interface, its JSON and its REST
  adapter (ADR-025 ④); not wired into the cycle yet.
- `engine.py` — one sync cycle.
"""

-- 0023 · Sensitive calendars (ADR-025 ⑥ · REQ-018 · issue 243): the calendar names whose events are
-- sensitive — an event is sensitive when it is marked itself or its `calendar` is listed here
-- (core/store/sensitive.py), as a page inherits its ancestor's mark. One row holding a JSON list of
-- names, replaced whole; only the human, admin action `event.set_sensitive_calendars` writes it (the
-- console's Settings › Connections — no MCP tool, no CLI command). Nothing that exists changes.

CREATE TABLE sensitive_calendars (
  id    INTEGER PRIMARY KEY CHECK (id = 1),
  names TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(names) AND json_type(names) = 'array')
);
INSERT INTO sensitive_calendars (id) VALUES (1);

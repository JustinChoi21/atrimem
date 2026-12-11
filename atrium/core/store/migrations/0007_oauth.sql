-- 0007 · OAuth for Claude and ChatGPT web connectors (ADR-006 ⑤ · REQ-009 · REQ-082 · ARCHITECTURE §7).
-- The MCP SDK serves the OAuth endpoints; these tables are its store. Every code and token is kept
-- as SHA-256 only. A grant is one member's consent for one client — a "connection" that
-- `atrium token list` / `revoke` show. Revoking fills `revoked_at`; core/store/housekeeping.py
-- removes revoked and expired rows (REQ-004).

CREATE TABLE oauth_clients (                    -- dynamic client registration (RFC 7591)
  client_id      TEXT PRIMARY KEY,
  client_name    TEXT NOT NULL,                 -- what commits record as `client`
  metadata       TEXT NOT NULL,                 -- the registered metadata (JSON) — public clients, no secret
  created_at     TEXT NOT NULL
);

CREATE TABLE oauth_requests (                   -- an authorization request waiting for the consent screen
  request_hash   TEXT PRIMARY KEY,
  client_id      TEXT NOT NULL REFERENCES oauth_clients (client_id),
  detail         TEXT NOT NULL,                 -- redirect URI · state · scopes · PKCE challenge (JSON)
  created_at     TEXT NOT NULL,
  expires_at     TEXT NOT NULL,
  decided_at     TEXT                           -- allowed or denied — a request is decided once
);

CREATE TABLE oauth_grants (                     -- a connection: one member, one client, one scope
  id             INTEGER PRIMARY KEY AUTOINCREMENT,  -- `oauth-<id>` in `atrium token` — never reused after pruning
  client_id      TEXT NOT NULL REFERENCES oauth_clients (client_id),
  person_id      TEXT NOT NULL REFERENCES persons (id),
  scope          TEXT NOT NULL CHECK (scope IN ('read', 'write')),
  created_at     TEXT NOT NULL,
  last_used_at   TEXT,
  revoked_at     TEXT
);
CREATE INDEX oauth_grants_person ON oauth_grants (person_id);

CREATE TABLE oauth_codes (                      -- authorization codes — one use, minutes long
  code_hash      TEXT PRIMARY KEY,
  client_id      TEXT NOT NULL REFERENCES oauth_clients (client_id),
  person_id      TEXT NOT NULL REFERENCES persons (id),
  scope          TEXT NOT NULL CHECK (scope IN ('read', 'write')),
  detail         TEXT NOT NULL,                 -- redirect URI · PKCE challenge · resource (JSON)
  created_at     TEXT NOT NULL,
  expires_at     TEXT NOT NULL,
  used_at        TEXT,
  grant_id       INTEGER REFERENCES oauth_grants (id)  -- the grant it opened — revoked if the code is replayed
);

CREATE TABLE oauth_tokens (                     -- access (1 hour) and refresh (30 days, rotated) tokens
  token_hash     TEXT PRIMARY KEY,
  grant_id       INTEGER NOT NULL REFERENCES oauth_grants (id),
  kind           TEXT NOT NULL CHECK (kind IN ('access', 'refresh')),
  scope          TEXT NOT NULL CHECK (scope IN ('read', 'write')),  -- at most the grant's (a refresh may narrow it)
  created_at     TEXT NOT NULL,
  expires_at     TEXT NOT NULL,
  replaced_at    TEXT                           -- a refresh token that was rotated — using it again revokes the grant
);
CREATE INDEX oauth_tokens_grant ON oauth_tokens (grant_id);

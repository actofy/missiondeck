-- Engine tables. Names and constraints follow the architecture. Money is bigint micro-dollars.
-- Applied by `cc pg migrate` against CC_PG_DSN. The live SQLite database is not touched.

CREATE TABLE IF NOT EXISTS flow_version (
  workspace_id text NOT NULL, app_id text NOT NULL, slug text NOT NULL, version int NOT NULL,
  digest text NOT NULL, spec jsonb NOT NULL, status text NOT NULL,
  published_at timestamptz,
  PRIMARY KEY (workspace_id, app_id, slug, version),
  CHECK (status IN ('draft', 'published', 'retired'))
);

CREATE TABLE IF NOT EXISTS run (
  id text PRIMARY KEY,
  workspace_id text NOT NULL, app_id text NOT NULL,
  flow_slug text NOT NULL, flow_version int NOT NULL,
  subject text NOT NULL, period text NOT NULL, generation int NOT NULL,
  status text NOT NULL, hold text, hold_detail jsonb, stage text,
  revision int NOT NULL DEFAULT 1, contract jsonb, prediction jsonb, verdict text,
  cost_micro bigint NOT NULL DEFAULT 0, cost_limit_micro bigint,
  grant_id text, origin jsonb, created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL, closed_at timestamptz,
  UNIQUE (workspace_id, app_id, flow_slug, subject, period, generation),
  CHECK (status IN ('queued', 'running', 'waiting', 'completed', 'failed', 'canceled'))
);

CREATE TABLE IF NOT EXISTS step (
  id text PRIMARY KEY, workspace_id text NOT NULL, app_id text NOT NULL,
  run_id text NOT NULL, slug text NOT NULL, item text NOT NULL, input_rev int NOT NULL,
  status text NOT NULL, attempts int NOT NULL DEFAULT 0,
  input_ref text, output_ref text, error jsonb, started_at timestamptz, ended_at timestamptz,
  UNIQUE (run_id, slug, item, input_rev),
  CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'canceled'))
);

CREATE TABLE IF NOT EXISTS effect (
  id text PRIMARY KEY, workspace_id text NOT NULL, app_id text NOT NULL,
  step_id text NOT NULL, kind text NOT NULL, operation text NOT NULL, ordinal int NOT NULL,
  request_digest text NOT NULL DEFAULT '', provider text, account text, state text NOT NULL,
  reserved_micro bigint NOT NULL, settled_micro bigint, currency text NOT NULL DEFAULT 'USD',
  approval_id text, grant_id text, provider_ref text, receipt jsonb, reused_from text,
  dispatched_at timestamptz, settled_at timestamptz, created_at timestamptz NOT NULL,
  UNIQUE (step_id, operation, ordinal, request_digest),
  CHECK (state IN ('reserved', 'in_flight', 'confirmed', 'failed', 'unconfirmed', 'released'))
);

CREATE TABLE IF NOT EXISTS approval (
  id text PRIMARY KEY, workspace_id text NOT NULL, app_id text NOT NULL,
  command_id text NOT NULL UNIQUE, actor text NOT NULL, key_id text NOT NULL,
  scope jsonb NOT NULL, scope_digest text NOT NULL, signed_answer text NOT NULL,
  expires_at timestamptz NOT NULL, status text NOT NULL, uses int NOT NULL DEFAULT 0, max_uses int,
  revoked_at timestamptz, created_at timestamptz NOT NULL,
  CHECK (status IN ('pending', 'signed', 'closed'))
);

CREATE TABLE IF NOT EXISTS grant (
  id text PRIMARY KEY, workspace_id text NOT NULL, app_id text NOT NULL,
  approval_id text NOT NULL, flow_slug text NOT NULL, flow_version int,
  accounts text[] NOT NULL, per_day int, quantity int, spend_limit_micro bigint,
  expires_at timestamptz, used_count int NOT NULL DEFAULT 0, spent_micro bigint NOT NULL DEFAULT 0,
  revoked_at timestamptz, created_at timestamptz NOT NULL,
  CHECK (quantity IS NULL OR used_count <= quantity),
  CHECK (spend_limit_micro IS NULL OR spent_micro <= spend_limit_micro)
);

CREATE TABLE IF NOT EXISTS budget_share (
  workspace_id text NOT NULL, provider text NOT NULL, month date NOT NULL, owner text NOT NULL,
  amount_micro bigint NOT NULL, reserved_micro bigint NOT NULL DEFAULT 0, settled_micro bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (workspace_id, provider, month, owner),
  CHECK (owner IN ('legacy', 'new')),
  CHECK (reserved_micro + settled_micro <= amount_micro)
);

CREATE TABLE IF NOT EXISTS command_log (
  command_id text PRIMARY KEY, workspace_id text NOT NULL, app_id text NOT NULL,
  actor text NOT NULL, kind text NOT NULL, payload jsonb NOT NULL, payload_digest text NOT NULL,
  expected_revision int, result jsonb, created_at timestamptz NOT NULL, delivered_at timestamptz
);

CREATE TABLE IF NOT EXISTS lane (
  workspace_id text NOT NULL, app_id text NOT NULL, flow_slug text NOT NULL,
  mode text NOT NULL, paused boolean NOT NULL DEFAULT false, frozen boolean NOT NULL DEFAULT false,
  grant_id text, updated_at timestamptz NOT NULL,
  PRIMARY KEY (workspace_id, app_id, flow_slug),
  CHECK (mode IN ('off', 'propose', 'make_and_hold', 'granted'))
);

CREATE TABLE IF NOT EXISTS source (
  workspace_id text NOT NULL, app_id text NOT NULL, slug text NOT NULL,
  provider text NOT NULL, kind text NOT NULL, gives text, every_hours int,
  cost_per_fetch_micro bigint NOT NULL DEFAULT 0, daily_limit_micro bigint NOT NULL DEFAULT 0,
  keep_days int, state text NOT NULL, paused boolean NOT NULL DEFAULT false,
  last_ok_at timestamptz, last_error text,
  PRIMARY KEY (workspace_id, app_id, slug),
  CHECK (state IN ('live', 'idle', 'stale', 'missing', 'locked'))
);

CREATE TABLE IF NOT EXISTS document (
  id text PRIMARY KEY, workspace_id text NOT NULL, app_id text NOT NULL,
  source_slug text NOT NULL, record_key text NOT NULL, content_hash text NOT NULL,
  body jsonb, bytes int NOT NULL, fetched_at timestamptz NOT NULL, effect_id text, expires_at timestamptz,
  UNIQUE (workspace_id, source_slug, record_key, content_hash)
);

CREATE TABLE IF NOT EXISTS digest (
  id text PRIMARY KEY, workspace_id text NOT NULL, app_id text NOT NULL,
  document_id text NOT NULL, kind text NOT NULL, version int NOT NULL,
  body jsonb NOT NULL, made_by text NOT NULL, effect_id text, created_at timestamptz NOT NULL,
  UNIQUE (document_id, kind, version),
  CHECK (made_by IN ('code', 'model'))
);

CREATE TABLE IF NOT EXISTS insight (
  id text PRIMARY KEY, workspace_id text NOT NULL, app_id text NOT NULL,
  flow_slug text NOT NULL, rule text NOT NULL, subject text NOT NULL, text text NOT NULL,
  evidence jsonb NOT NULL, status text NOT NULL, first_seen_at timestamptz NOT NULL, last_seen_at timestamptz NOT NULL,
  CHECK (status IN ('open', 'dismissed', 'rejected', 'used', 'expired'))
);

CREATE TABLE IF NOT EXISTS suggestion (
  id text PRIMARY KEY, workspace_id text NOT NULL, app_id text NOT NULL,
  flow_slug text NOT NULL, target text NOT NULL, change jsonb NOT NULL, change_digest text NOT NULL,
  insight_ids text[] NOT NULL, contract jsonb, expected jsonb, measurable boolean NOT NULL,
  status text NOT NULL, run_id text, created_at timestamptz NOT NULL, expires_at timestamptz,
  UNIQUE (workspace_id, app_id, flow_slug, target, change_digest),
  CHECK (status IN ('offered', 'started', 'dismissed', 'blocked', 'expired'))
);

CREATE TABLE IF NOT EXISTS check_result (
  output_hash text NOT NULL, check_name text NOT NULL, passed boolean NOT NULL,
  detail jsonb, checker_version text NOT NULL, checked_at timestamptz NOT NULL,
  PRIMARY KEY (output_hash, check_name)
);

CREATE TABLE IF NOT EXISTS eng_setting (
  workspace_id text NOT NULL, key text NOT NULL, version int NOT NULL,
  value jsonb NOT NULL, changed_by text NOT NULL, changed_at timestamptz NOT NULL,
  PRIMARY KEY (workspace_id, key, version)
);

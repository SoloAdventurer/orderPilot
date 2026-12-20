-- OrderPilot schema (spec section 8). Idempotent: safe to run on every startup.

CREATE TABLE IF NOT EXISTS customers (
    customer_id   TEXT PRIMARY KEY,
    display_name  TEXT NOT NULL,          -- synthetic only
    email         TEXT NOT NULL,          -- synthetic only; never sent to telemetry
    created_at    TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    order_id     TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL REFERENCES customers(customer_id),
    status       TEXT NOT NULL,
    total        NUMERIC(10, 2) NOT NULL,
    currency     TEXT NOT NULL DEFAULT 'USD',
    created_at   TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS orders_customer_idx ON orders(customer_id);

CREATE TABLE IF NOT EXISTS order_items (
    order_id    TEXT NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    sku         TEXT NOT NULL,
    name        TEXT NOT NULL,
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    unit_price  NUMERIC(10, 2) NOT NULL,
    PRIMARY KEY (order_id, sku)
);

CREATE TABLE IF NOT EXISTS shipments (
    order_id            TEXT PRIMARY KEY REFERENCES orders(order_id) ON DELETE CASCADE,
    carrier             TEXT NOT NULL,
    status              TEXT NOT NULL,
    last_update         TIMESTAMPTZ NOT NULL,
    estimated_delivery  TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS policies (
    policy_id    TEXT NOT NULL,
    version      TEXT NOT NULL,
    policy_type  TEXT NOT NULL,
    title        TEXT NOT NULL,
    body         TEXT NOT NULL,
    trusted      BOOLEAN NOT NULL DEFAULT TRUE,
    loaded_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (policy_id, version)
);

CREATE TABLE IF NOT EXISTS support_cases (
    case_id           TEXT PRIMARY KEY,
    customer_id       TEXT NOT NULL REFERENCES customers(customer_id),
    order_id          TEXT REFERENCES orders(order_id),
    status            TEXT NOT NULL,
    queue             TEXT NOT NULL,
    reason            TEXT NOT NULL,
    evidence_summary  TEXT NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id   TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL,
    customer_id   TEXT NOT NULL REFERENCES customers(customer_id),
    order_id      TEXT NOT NULL REFERENCES orders(order_id),
    action        TEXT NOT NULL,
    parameters    JSONB NOT NULL,
    decision      TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected | expired
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at    TIMESTAMPTZ,
    expires_at    TIMESTAMPTZ NOT NULL,
    result        JSONB
);
-- Day 3: bind the exact amount and the graph thread to resume, and record execution once.
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS amount NUMERIC(10, 2);
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS thread_id TEXT;
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS executed_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS approvals_session_idx ON approvals(session_id, decision);

-- Append-only: the app role gets INSERT/SELECT only, and triggers block mutation/truncation for all roles.
CREATE TABLE IF NOT EXISTS audit_events (
    event_id        BIGSERIAL PRIMARY KEY,
    occurred_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    correlation_id  TEXT NOT NULL,
    session_id      TEXT,
    actor           TEXT NOT NULL,       -- agent | customer | system | human:<id>
    action          TEXT NOT NULL,       -- request_received | tool_invoked | response_sent | ...
    resource        TEXT,
    outcome         TEXT NOT NULL,
    details         JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS audit_correlation_idx ON audit_events(correlation_id);

CREATE OR REPLACE FUNCTION prevent_audit_events_modification()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only; % is not allowed', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_trigger
        WHERE tgname = 'audit_events_no_update_delete'
          AND tgrelid = 'audit_events'::regclass
    ) THEN
        CREATE TRIGGER audit_events_no_update_delete
            BEFORE UPDATE OR DELETE ON audit_events
            FOR EACH ROW
            EXECUTE FUNCTION prevent_audit_events_modification();
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_trigger
        WHERE tgname = 'audit_events_no_truncate'
          AND tgrelid = 'audit_events'::regclass
    ) THEN
        CREATE TRIGGER audit_events_no_truncate
            BEFORE TRUNCATE ON audit_events
            FOR EACH STATEMENT
            EXECUTE FUNCTION prevent_audit_events_modification();
    END IF;
END;
$$;

CREATE TABLE IF NOT EXISTS sessions (
    session_id   TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL REFERENCES customers(customer_id),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen    TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at   TIMESTAMPTZ NOT NULL,
    history      JSONB NOT NULL DEFAULT '[]'::jsonb   -- text-only turns, no tool payloads
);
-- Case memory (docs/memory.md): structured facts only (IDs, decisions), never message text.
-- Every read filters on customer_id from the authenticated session; rows expire.
CREATE TABLE IF NOT EXISTS case_memory (
    memory_id    BIGSERIAL PRIMARY KEY,
    customer_id  TEXT NOT NULL REFERENCES customers(customer_id),
    session_id   TEXT NOT NULL,
    order_id     TEXT REFERENCES orders(order_id),
    kind         TEXT NOT NULL,      -- case_opened | action_executed | approval_rejected | order_discussed
    fact         JSONB NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at   TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS case_memory_customer_idx ON case_memory(customer_id, expires_at);

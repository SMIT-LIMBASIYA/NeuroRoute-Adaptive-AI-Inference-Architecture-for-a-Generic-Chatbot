-- PostgreSQL schema for NeuroRoute: request logs plus example record tables used by the SQL tool.
-- Adapt the record tables to your organization; keep the SQL tool's templates in sync.

CREATE TABLE IF NOT EXISTS request_logs (
    request_id         TEXT PRIMARY KEY,
    created_at         DOUBLE PRECISION NOT NULL,     -- unix seconds
    user_id            TEXT,
    route              TEXT NOT NULL,                 -- blocked | cache | sql | rag | agentic
    category           TEXT,
    tier_path          TEXT,                          -- JSON array, e.g. ["M1","M2"]
    final_tier         TEXT,
    input_tokens       INTEGER DEFAULT 0,
    cached_tokens      INTEGER DEFAULT 0,
    cache_write_tokens INTEGER DEFAULT 0,
    output_tokens      INTEGER DEFAULT 0,
    reasoning_tokens   INTEGER DEFAULT 0,
    cost_usd           DOUBLE PRECISION DEFAULT 0,
    latency_ms         DOUBLE PRECISION DEFAULT 0,
    confidence         DOUBLE PRECISION,
    cache_hit          INTEGER DEFAULT 0,
    cache_similarity   DOUBLE PRECISION,
    escalations        INTEGER DEFAULT 0,
    blocked            INTEGER DEFAULT 0,
    block_reason       TEXT,
    fallback           INTEGER DEFAULT 0,
    used_router_llm    INTEGER DEFAULT 0,
    verifier_used      INTEGER DEFAULT 0,
    complexity         DOUBLE PRECISION,
    risky              INTEGER DEFAULT 0,
    feedback           INTEGER,                       -- -1, 0, 1
    llm_calls          INTEGER DEFAULT 0,             -- model calls in this request (tiers + router + verifier + rewriter)
    session_id         TEXT,
    is_followup        INTEGER DEFAULT 0,
    budget_level       TEXT,                          -- off | normal | soft | hard
    trace_json         TEXT                           -- per-step timings, JSON array
);
CREATE INDEX IF NOT EXISTS request_logs_created_idx ON request_logs (created_at);
CREATE INDEX IF NOT EXISTS request_logs_category_idx ON request_logs (category, created_at);

CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,
    full_name   TEXT NOT NULL,
    email       TEXT,
    member_type TEXT,
    joined_on   DATE
);

CREATE TABLE IF NOT EXISTS events (
    id         SERIAL PRIMARY KEY,
    name       TEXT NOT NULL,
    event_date DATE NOT NULL
);

CREATE TABLE IF NOT EXISTS event_registrations (
    user_id  TEXT REFERENCES users(id),
    event_id INTEGER REFERENCES events(id),
    status   TEXT NOT NULL,
    PRIMARY KEY (user_id, event_id)
);

CREATE TABLE IF NOT EXISTS support_tickets (
    id         SERIAL PRIMARY KEY,
    user_id    TEXT REFERENCES users(id),
    subject    TEXT NOT NULL,
    status     TEXT NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now()
);

-- The chatbot's database role should only be able to read record tables and write logs.
-- CREATE ROLE neuroroute_app LOGIN PASSWORD '...';
-- GRANT SELECT ON users, events, event_registrations, support_tickets TO neuroroute_app;
-- GRANT SELECT, INSERT, UPDATE ON request_logs TO neuroroute_app;

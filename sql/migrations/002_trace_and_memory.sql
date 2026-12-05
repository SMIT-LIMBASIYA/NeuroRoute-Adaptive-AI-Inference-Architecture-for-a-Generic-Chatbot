-- Adds the columns used by per-step tracing, conversation memory and the daily budget guard.
-- Safe to run more than once.
ALTER TABLE request_logs ADD COLUMN IF NOT EXISTS llm_calls    INTEGER DEFAULT 0;
ALTER TABLE request_logs ADD COLUMN IF NOT EXISTS session_id   TEXT;
ALTER TABLE request_logs ADD COLUMN IF NOT EXISTS is_followup  INTEGER DEFAULT 0;
ALTER TABLE request_logs ADD COLUMN IF NOT EXISTS budget_level TEXT;
ALTER TABLE request_logs ADD COLUMN IF NOT EXISTS trace_json   TEXT;

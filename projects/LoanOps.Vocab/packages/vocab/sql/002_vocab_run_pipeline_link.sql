-- Additive link from vocab_runs to ADR-033 pipeline ledger (eakg_pipeline_runs)
ALTER TABLE vocab_runs
    ADD COLUMN IF NOT EXISTS pipeline_run_id TEXT NULL;

CREATE INDEX IF NOT EXISTS idx_vocab_runs_pipeline_run_id
    ON vocab_runs (pipeline_run_id);

-- Schema parity migration for contextual definitions on vocab_candidates (ADR-038 Phase 1).
ALTER TABLE vocab_candidates
    ADD COLUMN IF NOT EXISTS definitions JSONB NOT NULL DEFAULT '[]'::jsonb;

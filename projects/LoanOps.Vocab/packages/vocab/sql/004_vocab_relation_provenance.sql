-- Schema parity migration for relation origin, context, and evidence_refs (ADR-038 Phase 4).
ALTER TABLE vocab_candidate_relations
    ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'inferred',
    ADD COLUMN IF NOT EXISTS context JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS evidence_refs JSONB NOT NULL DEFAULT '[]'::jsonb;

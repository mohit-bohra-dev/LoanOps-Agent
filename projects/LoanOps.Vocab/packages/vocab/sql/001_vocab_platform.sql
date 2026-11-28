-- LLM-Free Vocabulary Extraction Platform (ADR-037)
-- PostgreSQL schema matching local file/JSONL store in packages/vocab/store.py

CREATE TABLE IF NOT EXISTS vocab_presets (
    preset_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    selected_extractors JSONB NOT NULL,
    common_config JSONB NOT NULL,
    extractor_configs JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS vocab_runs (
    run_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    status TEXT NOT NULL,
    selected_extractors JSONB NOT NULL,
    common_config JSONB NOT NULL,
    extractor_configs JSONB NOT NULL,
    document_count INTEGER NOT NULL DEFAULT 0,
    segment_count INTEGER NOT NULL DEFAULT 0,
    candidate_count INTEGER NOT NULL DEFAULT 0,
    warnings JSONB NOT NULL DEFAULT '[]'::jsonb,
    error TEXT NOT NULL DEFAULT '',
    preset_id TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_vocab_runs_domain_created
    ON vocab_runs (domain, created_at DESC);

CREATE TABLE IF NOT EXISTS vocab_run_extractors (
    run_id TEXT NOT NULL REFERENCES vocab_runs(run_id) ON DELETE CASCADE,
    extractor_id TEXT NOT NULL,
    tool_version TEXT NOT NULL,
    config JSONB NOT NULL,
    status TEXT NOT NULL,
    duration_ms DOUBLE PRECISION NOT NULL DEFAULT 0,
    mention_count INTEGER NOT NULL DEFAULT 0,
    unique_terms INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (run_id, extractor_id)
);

CREATE TABLE IF NOT EXISTS vocab_source_documents (
    run_id TEXT NOT NULL REFERENCES vocab_runs(run_id) ON DELETE CASCADE,
    doc_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    source_type TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    section_key TEXT NOT NULL DEFAULT '',
    locator JSONB NOT NULL DEFAULT '{}'::jsonb,
    char_length INTEGER NOT NULL DEFAULT 0,
    section_hash TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (run_id, doc_id, segment_id)
);

CREATE TABLE IF NOT EXISTS vocab_candidates (
    run_id TEXT NOT NULL REFERENCES vocab_runs(run_id) ON DELETE CASCADE,
    candidate_id TEXT NOT NULL,
    signature TEXT NOT NULL,
    domain TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'concept',
    label TEXT NOT NULL,
    pref_label TEXT NOT NULL,
    normalized_label TEXT NOT NULL,
    lemma_form TEXT NOT NULL DEFAULT '',
    source_forms JSONB NOT NULL DEFAULT '[]'::jsonb,
    alt_labels JSONB NOT NULL DEFAULT '[]'::jsonb,
    hidden_labels JSONB NOT NULL DEFAULT '[]'::jsonb,
    definition TEXT NOT NULL DEFAULT '',
    extractors JSONB NOT NULL DEFAULT '[]'::jsonb,
    signals JSONB NOT NULL DEFAULT '{}'::jsonb,
    composite_score DOUBLE PRECISION NOT NULL DEFAULT 0,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.5,
    status TEXT NOT NULL DEFAULT 'proposed',
    PRIMARY KEY (run_id, candidate_id)
);

CREATE INDEX IF NOT EXISTS idx_vocab_candidates_run_score
    ON vocab_candidates (run_id, composite_score DESC);

CREATE TABLE IF NOT EXISTS vocab_candidate_evidence (
    id BIGSERIAL PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES vocab_runs(run_id) ON DELETE CASCADE,
    candidate_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    segment_id TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT 'sop_page',
    locator JSONB NOT NULL DEFAULT '{}'::jsonb,
    start_char INTEGER NOT NULL DEFAULT 0,
    end_char INTEGER NOT NULL DEFAULT 0,
    quote TEXT NOT NULL,
    quote_hash TEXT NOT NULL,
    extractor_id TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    extracted_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vocab_evidence_run_cand
    ON vocab_candidate_evidence (run_id, candidate_id);

CREATE TABLE IF NOT EXISTS vocab_candidate_relations (
    id BIGSERIAL PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES vocab_runs(run_id) ON DELETE CASCADE,
    source_candidate_id TEXT NOT NULL,
    target_candidate_id TEXT NOT NULL,
    target_label TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    score DOUBLE PRECISION NOT NULL,
    confidence DOUBLE PRECISION NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    requires_review BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS vocab_eval_runs (
    eval_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    summary JSONB NOT NULL,
    results JSONB NOT NULL
);

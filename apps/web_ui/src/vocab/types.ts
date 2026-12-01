export type ExtractorId =
  | "regex_rules"
  | "spacy_np"
  | "cvalue"
  | "yake_ext"
  | "rake_ext"
  | "textrank_ext"
  | "llm_pass";

export interface ExtractorDependencyHealth {
  extractor_id: string;
  available: boolean;
  version: string;
  details: string;
  install_hint: string;
}

export interface ExtractorMetadata {
  extractor_id: ExtractorId;
  display_name: string;
  wave: number;
  badge: "recommended" | "baseline" | "experimental";
  technique: string;
  description: string;
  strengths: string[];
  tradeoffs: string[];
  dependencies: string[];
  health: ExtractorDependencyHealth;
  config_schema: Record<string, unknown>;
  default_config: Record<string, unknown>;
}

export interface CommonRunConfig {
  domain: string;
  source_types: string[];
  space_keys: string[] | null;
  max_sections: number;
  language: string;
  lowercase_normalize: boolean;
  split_identifiers: boolean;
  strip_stopwords: boolean;
  rapidfuzz_threshold: number;
  numeric_code_guard: boolean;
  classify_relations: boolean;
  classify_max_pairs: number;
  queue_cap: number;
  scoring_version: string;
  weight_cvalue: number;
  weight_df: number;
  weight_weirdness: number;
  weight_source_family: number;
  weight_extractor_agreement: number;
  weight_freq: number;
  emit_nesting_hints: boolean;
  enable_structured: boolean;
  rebuild_structured_index: boolean;
  save_extraction_run: boolean;
}

export interface RunRequestConfig {
  selected_extractors: ExtractorId[];
  common_config: CommonRunConfig;
  extractor_configs: Record<string, Record<string, unknown>>;
  inline_texts: Array<{ doc_id: string; title: string; text: string; format?: string }>;
  preset_id?: string;
}

export interface ValidationReport {
  valid: boolean;
  errors: string[];
  warnings: string[];
  estimated_segments: number;
  estimated_chars: number;
  estimated_duration_ms: number;
  normalized_extractor_configs: Record<string, Record<string, unknown>>;
}

export interface ExtractorRunSummary {
  extractor_id: string;
  tool_version: string;
  config: Record<string, unknown>;
  status: string;
  duration_ms: number;
  mention_count: number;
  unique_terms: number;
  error: string;
}

export interface VocabRunRecord {
  run_id: string;
  domain: string;
  status: string;
  selected_extractors: string[];
  common_config: Record<string, unknown>;
  extractor_configs: Record<string, Record<string, unknown>>;
  extractor_summaries: ExtractorRunSummary[];
  document_count: number;
  segment_count: number;
  candidate_count: number;
  warnings: string[];
  error: string;
  created_at: string;
  updated_at: string;
  completed_at: string;
  preset_id: string;
}

export interface CandidateEvidence {
  doc_id: string;
  segment_id: string;
  source_type: string;
  locator: Record<string, string | number>;
  start_char: number;
  end_char: number;
  quote: string;
  quote_hash: string;
  extractor_id: string;
  extractor_version: string;
  extracted_at: string;
}

export interface CandidateRelationHint {
  target_candidate_id: string;
  target_label: string;
  relation_type: string;
  score: number;
  confidence: number;
  reason: string;
  requires_review: boolean;
  origin?: "extracted" | "inferred" | "steward";
  context?: DefinitionContext | null;
  evidence_refs?: string[];
}

export type SuggestedLayer = "vocabulary" | "metadata" | "process_rule" | "noise";

export interface TriageHint {
  suggested_layer: SuggestedLayer;
  triage_reason: string;
  metadata_role: string;
  rule_confidence: number;
  source: string;
}

export interface DefinitionContext {
  department: string;
  domain: string;
  application: string;
  process: string;
  note: string;
}

export interface ContextualDefinition {
  definition_id: string;
  text: string;
  context: DefinitionContext;
  context_source: "curated_map" | "llm_inferred" | "steward";
  evidence_refs: string[];
  extraction_method: string;
  quote_grounded: boolean;
  status: "unverified" | "approved" | "rejected" | "conflicting";
}

export interface VocabCandidateRecord {
  candidate_id: string;
  signature: string;
  domain: string;
  kind: string;
  label: string;
  pref_label: string;
  normalized_label: string;
  lemma_form: string;
  source_forms: string[];
  alt_labels: string[];
  definition: string;
  definitions?: ContextualDefinition[];
  extractors: string[];
  composite_score: number;
  confidence: number;
  signals: Record<string, number | string>;
  evidence: CandidateEvidence[];
  duplicate_of_suggestions: CandidateRelationHint[];
  triage?: TriageHint;
}

export interface VocabPresetRecord {
  preset_id: string;
  name: string;
  description: string;
  version: number;
  selected_extractors: string[];
  common_config: Record<string, unknown>;
  extractor_configs: Record<string, Record<string, unknown>>;
  created_at: string;
}

export interface RunComparison {
  base_run_id: string;
  target_run_id: string;
  base_count: number;
  target_count: number;
  overlap_count: number;
  jaccard_overlap: number;
  added_terms: string[];
  removed_terms: string[];
  extractor_yield_delta: Record<
    string,
    { base_mentions: number; target_mentions: number; delta: number }
  >;
  score_shifts: Array<{
    normalized_label: string;
    base_score: number;
    target_score: number;
    delta: number;
  }>;
}

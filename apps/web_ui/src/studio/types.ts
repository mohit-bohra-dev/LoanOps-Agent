export type SemanticLayer =
  | "vocabulary"
  | "metadata_schema"
  | "taxonomy"
  | "thesaurus"
  | "ontology"
  | "competency_question";

export type StudioStage =
  | "ingest"
  | "runs"
  | "diff"
  | "sources"
  | SemanticLayer
  | "graph"
  | "rdf"
  | "validation"
  | "releases"
  | "learnings";

export type LearningKind = "general" | "fix" | "decision";
export type LearningReviewState = "pending_review" | "approved" | "rejected";

export type LearningExternalLink = {
  kind: "jira" | "merge_request" | "commit" | "doc" | "adr";
  key: string;
  url: string;
  title: string;
  role: string;
};

export type LearningEvidenceItem = {
  kind: string;
  ref: string;
  file_path?: string | null;
  line_start?: number | null;
  line_end?: number | null;
  commit_sha?: string | null;
  quote?: string | null;
  digest?: string | null;
  verified: boolean;
  verification_note: string;
  hypothesis: boolean;
};

export type LearningPotentialDuplicate = {
  id: string;
  entry_type: string;
  title: string;
  review_state: string;
  similarity: number;
};

export type LearningRecord = {
  learning_id: string;
  kind: LearningKind;
  title: string;
  problem: string;
  investigation: string;
  root_cause: string;
  solution: string;
  decisions: string[];
  failed_approaches: string[];
  reusable_learnings: string[];
  prevention_rule: string;
  evidence: LearningEvidenceItem[];
  unverified_claims: string[];
  evidence_status: "verified" | "partial" | "unverified";
  context: {
    session_id: string;
    repository_id: string;
    branch: string;
    commit_sha: string;
    captured_at: string;
    submitted_by: string;
    transcript_available: boolean;
    references: LearningExternalLink[];
  };
  capability_ids: string[];
  citations: string[];
  review_state: LearningReviewState;
  potential_duplicates: LearningPotentialDuplicate[];
  created_at: string;
  updated_at: string;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  review_note?: string | null;
};

export type Evidence = {
  page_id?: string;
  section_key?: string;
  quote?: string;
  quote_hash?: string;
  source_url?: string;
  source_type?: string;
  source_id?: string;
  source_version?: string;
  locator?: Record<string, unknown>;
  stale?: boolean;
};

export type DuplicateSuggestion = {
  candidate_id?: string;
  label?: string;
  score?: number;
  relation_type?: string;
  relation_confidence?: number;
  requires_review?: boolean;
};

export type DefinitionContext = {
  department?: string;
  domain?: string;
  application?: string;
  process?: string;
  note?: string;
};

export type ContextualDefinition = {
  definition_id: string;
  text: string;
  context?: DefinitionContext;
  context_source?: string;
  evidence_refs?: string[];
  extraction_method?: string;
  quote_grounded?: boolean;
  status?: string;
};

export type SenseSuggestion = {
  pair: string[];
  suggested_action: string;
  signals: {
    embedding_distance: number;
    context_divergence: number;
    evidence_overlap: number;
    existing_approved_match?: string | null;
  };
  reason: string;
  requires_review: boolean;
};

export type SenseDecision = {
  action: string;
  rationale: string;
  reviewer?: string;
  decided_at?: string;
  concept_id?: string | null;
};

export type Candidate = {
  candidate_id: string;
  domain: string;
  layer?: string;
  kind: string;
  label: string;
  pref_label?: string;
  status: string;
  evidence_page_count?: number;
  distinct_source_count?: number;
  revision: number;
  confidence?: number;
  evidence?: Evidence[];
  duplicate_of_suggestions?: DuplicateSuggestion[];
  definition?: string;
  definitions?: ContextualDefinition[];
  suggested_layer?: string;
  concept_id?: string;
  concept_iri?: string;
  sense_suggestions?: SenseSuggestion[];
  sense_decisions?: SenseDecision[];
  alt_labels?: string[];
  hidden_labels?: string[];
  source_forms?: string[];
  proposed_by?: string;
  relation?: Record<string, unknown>;
  label_generated?: boolean;
  composite_score?: number;
  signals?: Record<string, unknown>;
};

export type HistoryEvent = {
  action?: string;
  reviewer?: string;
  decided_at?: string;
  reason?: string;
  comment?: string;
};

export type GraphNode = {
  id: string;
  type: string;
  label: string;
  parent?: string | null;
  meta?: Record<string, unknown>;
};

export type GraphEdge = {
  src: string;
  dst: string;
  kind: string;
  meta?: {
    predicate?: string;
    evidence?: Evidence & { run_id?: string; ontology_version?: string };
  };
};

export type GraphView = {
  domain: string;
  version?: string | null;
  nodes: Record<string, GraphNode>;
  edges: GraphEdge[];
};

export type StudioContext = {
  domain: string;
  reviewer: string;
  apiKey: string;
  setNote: (n: string) => void;
  note: string;
};

export type SourceKind = "jira_issue" | "gitlab_mr" | "gitlab_repo" | "doc_url";

export type SourceValidationOutcome = {
  ok: boolean;
  problem: string | null;
  validated_at: string;
};

export type SourceRef = {
  source_id: string;
  kind: SourceKind;
  reference: string;
  created_by: string;
  created_at: string;
  resolved_target?: string | null;
  validation?: SourceValidationOutcome | null;
};

export type IngestPipelineSummary = {
  pipeline_id: string;
  title: string;
  description: string;
  default_params?: Record<string, unknown>;
  downstream?: string[];
  requires_approved_layers?: string[];
  long_running?: boolean;
  supported_source_kinds: SourceKind[];
  last_run?: Record<string, unknown> | null;
  freshness?: Record<string, unknown> | null;
};

export type ValidationReport = {
  executable: boolean;
  sources: {
    source_id: string;
    kind: string;
    reference: string;
    ok: boolean;
    problem: string | null;
  }[];
  pairs: {
    pipeline_id: string;
    source_id: string;
    ok: boolean;
    reason: string | null;
  }[];
  layers: {
    pipeline_id: string;
    layer: string;
    ok: boolean;
    reason?: string | null;
  }[];
  busy: {
    pipeline_id: string;
    active_run_id: string;
  }[];
  params: {
    repository_ids: string[];
    issue_keys: string[];
    page_ids: string[];
    domain: string;
    [key: string]: unknown;
  };
};

export type PipelineRunRow = {
  run_id: string;
  pipeline_id: string;
  status: string;
  triggered_by?: string;
  started_at?: string | null;
  finished_at?: string | null;
  heartbeat_at?: string | null;
  duration_ms?: number | null;
  report?: Record<string, unknown> | null;
  error?: string | null;
  log_path?: string | null;
  logs?: string[];
  params?: Record<string, unknown>;
};

export type BatchStatus =
  | "draft"
  | "validated"
  | "running"
  | "succeeded"
  | "partial"
  | "failed";

export type IngestionBatch = {
  batch_id: string;
  domain: string;
  source_ids: string[];
  pipeline_ids: string[];
  params: Record<string, unknown>;
  status: BatchStatus;
  run_ids: string[];
  runs?: PipelineRunRow[];
  created_by: string;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  active_semantic_version?: string | null;
  validation_report?: ValidationReport | null;
};

export type ReviewItem = {
  item_id: string;
  item_type: "entity" | "relationship";
  family: string;
  kind: string;
  label: string;
  status: string;
  confidence?: number | null;
  run_id?: string | null;
  repository_id?: string | null;
  domain?: string | null;
  layer?: string | null;
  revision?: number | null;
  content_hash?: string | null;
  created_at?: string | null;
  evidence: Record<string, unknown>[];
  evidence_refs: string[];
  source_span?: string | null;
  provenance?: Record<string, unknown> | null;
  duplicate_suppressed?: boolean;
  decide_target: "eakg_proposal" | "process" | "semantic_candidate" | "none";
  process_id?: string | null;
  metadata?: Record<string, unknown>;
  bucket?: "new" | "updated" | "matched" | "rejected";
  evidence_pointers?: string[];
};

export type DiffFamilySubtotal = {
  total: number;
  entities: number;
  relationships: number;
  new: number;
  updated: number;
  matched: number;
  rejected: number;
  entities_by_bucket: Record<"new" | "updated" | "matched" | "rejected", number>;
  relationships_by_bucket: Record<"new" | "updated" | "matched" | "rejected", number>;
};

export type KnowledgeDiff = {
  batch_id: string;
  domain: string;
  active_semantic_version?: string | null;
  buckets: {
    new: ReviewItem[];
    updated: ReviewItem[];
    matched: ReviewItem[];
    rejected: ReviewItem[];
  };
  totals: {
    total: number;
    entities: number;
    relationships: number;
    new: number;
    updated: number;
    matched: number;
    rejected: number;
  };
  by_family: Record<string, DiffFamilySubtotal>;
};

export type LinkVerificationStatus =
  | "candidate"
  | "auto_confirmed"
  | "human_confirmed"
  | "rejected";

export type LinkEvidence = {
  source_class: string;
  discovery_method: string;
  source_ref: string;
  excerpt_hash: string;
  excerpt: string;
  retrieved_at: string;
};

export type IssueMrLink = {
  link_id: string;
  issue_key: string;
  project_id: string;
  mr_iid: string;
  mr_id: string;
  discovery_methods: string[];
  source_classes: string[];
  evidence: LinkEvidence[];
  confidence: number;
  verification_status: LinkVerificationStatus;
  mr_updated_at?: string | null;
  reviewer?: string | null;
  note?: string;
};

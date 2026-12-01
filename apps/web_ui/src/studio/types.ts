export type SemanticLayer =
  | "vocabulary"
  | "metadata_schema"
  | "taxonomy"
  | "thesaurus"
  | "ontology"
  | "competency_question";

export type StudioStage =
  | "sources"
  | SemanticLayer
  | "graph"
  | "rdf"
  | "validation"
  | "releases";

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

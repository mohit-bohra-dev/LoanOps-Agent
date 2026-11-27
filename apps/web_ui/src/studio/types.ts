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

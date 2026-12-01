"""Pydantic domain models for the LLM-free vocabulary extraction platform."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ExtractorId = Literal[
    "regex_rules",
    "spacy_np",
    "cvalue",
    "yake_ext",
    "rake_ext",
    "textrank_ext",
    "llm_pass",
]

RunStatus = Literal[
    "queued",
    "validating",
    "ingesting",
    "extracting",
    "aggregating",
    "completed",
    "partial_success",
    "cancelled",
    "failed",
]

ExtractorRunStatus = Literal["queued", "running", "completed", "failed", "skipped", "cancelled"]

RelationKind = Literal[
    "exact_synonym",
    "alt_label",
    "acronym",
    "duplicate",
    "broader",
    "narrower",
    "concept_group",
    "related",
    "distinct",
    "unknown",
]

SourceType = Literal[
    "sop_page",
    "confluence_page",
    "markdown_doc",
    "pdf_doc",
    "docx_doc",
    "openapi_spec",
    "sql_ddl",
    "roslyn_symbol",
    "inline_text",
]


class DocumentSegment(BaseModel):
    """Normalized source segment with verbatim text and exact character offsets."""

    doc_id: str
    segment_id: str
    source_type: SourceType
    title: str = ""
    section_key: str = ""
    space_key: str = ""
    source_version: str = ""
    locator: dict[str, str | int] = Field(default_factory=dict)
    text: str
    start_char: int = 0
    end_char: int = 0
    section_hash: str = ""


class CandidateEvidence(BaseModel):
    """Verbatim provenance linking a candidate term to a source segment."""

    doc_id: str
    segment_id: str = ""
    source_type: SourceType = "sop_page"
    source_id: str = ""
    source_version: str = ""
    locator: dict[str, str | int] = Field(default_factory=dict)
    start_char: int = 0
    end_char: int = 0
    quote: str
    quote_hash: str
    extractor_id: str
    extractor_version: str
    extracted_at: str
    stale: bool = False


ContextSource = Literal["curated_map", "llm_inferred", "steward"]
DefinitionStatus = Literal["unverified", "approved", "rejected", "conflicting"]
RelationOrigin = Literal["extracted", "inferred", "steward"]


class DefinitionContext(BaseModel):
    """Organizational, application, and process context for a definition."""

    department: str = ""
    domain: str = ""
    application: str = ""
    process: str = ""
    note: str = ""


class ContextualDefinition(BaseModel):
    """Context-scoped definition with provenance and steward-only approval status."""

    definition_id: str
    text: str
    context: DefinitionContext = Field(default_factory=DefinitionContext)
    context_source: ContextSource = "curated_map"
    evidence_refs: list[str] = Field(default_factory=list)
    extraction_method: str = ""
    quote_grounded: bool = True
    status: DefinitionStatus = "unverified"


class RawMention(BaseModel):
    """Single extractor hit before normalization and cross-extractor aggregation."""

    surface_form: str
    kind: str = "concept"
    definition: str = ""
    alt_labels: list[str] = Field(default_factory=list)
    doc_id: str
    segment_id: str
    source_type: SourceType = "sop_page"
    locator: dict[str, str | int] = Field(default_factory=dict)
    start_char: int = 0
    end_char: int = 0
    quote: str
    extractor_id: str
    extractor_version: str
    raw_score: float = 0.0
    features: dict[str, float | int | str | bool] = Field(default_factory=dict)
    context: DefinitionContext | None = None
    context_source: ContextSource = "curated_map"


class CandidateRelationHint(BaseModel):
    """Deterministic relation/duplicate hint; always requires human review."""

    target_candidate_id: str
    target_label: str
    relation_type: RelationKind
    score: float
    confidence: float
    reason: str
    requires_review: bool = True
    origin: RelationOrigin = "inferred"
    context: DefinitionContext | None = None
    evidence_refs: list[str] = Field(default_factory=list)


class ScoringBreakdown(BaseModel):
    """Explainable deterministic scoring signals for a vocabulary candidate."""

    scoring_version: str = "termhood-v2"
    c_value: float = 0.0
    nc_value: float = 0.0
    context_factor: float = 0.0
    doc_freq: int = 1
    weirdness: float = 1.0
    occurrence_count: int = 1
    source_family_count: int = 1
    extractor_agreement: int = 1
    structural_boost: float = 0.0
    statistical_score: float = 0.0
    composite_score: float = 0.0


SuggestedLayer = Literal["vocabulary", "metadata", "process_rule", "noise"]


class TriageHint(BaseModel):
    """Advisory-only layer classification hint (human makes final decision)."""

    suggested_layer: SuggestedLayer = "vocabulary"
    triage_reason: str = ""
    metadata_role: str = ""
    rule_confidence: float = 0.0
    source: str = "rules"


class VocabCandidateRecord(BaseModel):
    """Unified normalized vocabulary candidate produced by an extraction run."""

    candidate_id: str
    signature: str
    domain: str
    layer: str = "vocabulary"
    kind: str = "concept"
    label: str
    pref_label: str
    normalized_label: str
    lemma_form: str = ""
    source_forms: list[str] = Field(default_factory=list)
    alt_labels: list[str] = Field(default_factory=list)
    hidden_labels: list[str] = Field(default_factory=list)
    definition: str = ""
    extractors: list[str] = Field(default_factory=list)
    composite_score: float = 0.0
    confidence: float = 0.5
    signals: ScoringBreakdown = Field(default_factory=ScoringBreakdown)
    evidence: list[CandidateEvidence] = Field(default_factory=list)
    duplicate_of_suggestions: list[CandidateRelationHint] = Field(default_factory=list)
    triage: TriageHint = Field(default_factory=TriageHint)
    definitions: list[ContextualDefinition] = Field(default_factory=list)
    ambiguous: bool = False
    status: str = "proposed"
    created_at: str = ""
    updated_at: str = ""


class ExtractorDependencyHealth(BaseModel):
    """Runtime availability of an extractor plugin and its dependencies."""

    extractor_id: str
    available: bool
    version: str
    details: str = ""
    install_hint: str = ""


class ExtractorMetadata(BaseModel):
    """Catalog metadata exposed to API and Vocabulary Lab UI."""

    extractor_id: ExtractorId
    display_name: str
    wave: int
    badge: Literal["recommended", "baseline", "experimental"]
    technique: str
    description: str
    strengths: list[str] = Field(default_factory=list)
    tradeoffs: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    health: ExtractorDependencyHealth
    config_schema: dict[str, object] = Field(default_factory=dict)
    default_config: dict[str, object] = Field(default_factory=dict)


class ExtractorRunSummary(BaseModel):
    """Per-extractor execution telemetry within a run."""

    extractor_id: str
    tool_version: str
    config: dict[str, object] = Field(default_factory=dict)
    status: ExtractorRunStatus
    duration_ms: float = 0.0
    mention_count: int = 0
    unique_terms: int = 0
    error: str = ""


class VocabRunRecord(BaseModel):
    """Persisted metadata and lifecycle state for one extraction run."""

    run_id: str
    pipeline_run_id: str | None = None
    domain: str
    status: RunStatus
    selected_extractors: list[str] = Field(default_factory=list)
    common_config: dict[str, object] = Field(default_factory=dict)
    extractor_configs: dict[str, dict[str, object]] = Field(default_factory=dict)
    extractor_summaries: list[ExtractorRunSummary] = Field(default_factory=list)
    document_count: int = 0
    segment_count: int = 0
    candidate_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    error: str = ""
    created_at: str = ""
    updated_at: str = ""
    completed_at: str = ""
    preset_id: str = ""


class VocabPresetRecord(BaseModel):
    """Versioned reusable extractor + parameter preset."""

    preset_id: str
    name: str
    description: str = ""
    version: int = 1
    selected_extractors: list[str] = Field(default_factory=list)
    common_config: dict[str, object] = Field(default_factory=dict)
    extractor_configs: dict[str, dict[str, object]] = Field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

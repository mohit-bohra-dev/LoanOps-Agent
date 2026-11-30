"""Typed per-extractor and common run configuration schemas + validation."""

from __future__ import annotations

import re
from typing import Literal

from packages.vocab.models import ExtractorId, ExtractorMetadata
from pydantic import BaseModel, Field, field_validator


PatternGroup = Literal[
    "headings", "definitions", "acronyms", "bold_terms", "codes", "identifiers"
]


def _default_pattern_groups() -> list[PatternGroup]:
    return ["headings", "definitions", "acronyms", "bold_terms", "codes", "identifiers"]


class RegexRulesConfig(BaseModel):
    """Configuration for deterministic Regex / Schwartz-Hearst extractor."""

    enabled_pattern_groups: list[PatternGroup] = Field(default_factory=_default_pattern_groups)
    custom_patterns: list[str] = Field(default_factory=list)
    case_sensitive: bool = False
    min_term_length: int = Field(default=2, ge=1, le=64)
    max_term_length: int = Field(default=120, ge=8, le=240)

    @field_validator("custom_patterns")
    @classmethod
    def _validate_custom_patterns(cls, patterns: list[str]) -> list[str]:
        for pat in patterns:
            if len(pat) > 256:
                raise ValueError(f"Custom regex pattern exceeds 256 chars: {pat[:32]}...")
            if re.search(r"\([^)]*[+*][^)]*\)[+*]", pat):
                raise ValueError(f"Potential ReDoS nested quantifier in pattern: {pat}")
            try:
                re.compile(pat)
            except re.error as exc:
                raise ValueError(f"Invalid regex pattern {pat!r}: {exc}") from exc
        return patterns


class SpacyNpConfig(BaseModel):
    """Configuration for spaCy linguistic POS + noun-chunk extractor."""

    model_name: str = "en_core_web_sm"
    extract_noun_chunks: bool = True
    extract_pos_patterns: bool = True
    pos_patterns: list[str] = Field(
        default_factory=lambda: ["ADJ* NOUN+", "NOUN ADP NOUN"]
    )
    min_tokens: int = Field(default=1, ge=1, le=6)
    max_tokens: int = Field(default=5, ge=1, le=10)
    use_lemma: bool = True
    batch_size: int = Field(default=32, ge=1, le=256)


class CValueConfig(BaseModel):
    """Configuration for C-value / NC-value nested multi-word term extractor."""

    min_freq: int = Field(default=2, ge=1, le=100)
    min_ngram: int = Field(default=2, ge=1, le=5)
    max_ngram: int = Field(default=4, ge=2, le=8)
    nc_weight: float = Field(default=0.2, ge=0.0, le=1.0)
    context_window: int = Field(default=3, ge=1, le=10)
    top_n: int = Field(default=250, ge=10, le=5000)


class YakeConfig(BaseModel):
    """Configuration for YAKE single-document statistical keyword extractor."""

    language: str = "en"
    max_ngram_size: int = Field(default=3, ge=1, le=6)
    dedup_threshold: float = Field(default=0.85, ge=0.1, le=1.0)
    dedup_func: Literal["seqm", "levs", "jaro"] = "seqm"
    window_size: int = Field(default=1, ge=1, le=5)
    top_n: int = Field(default=40, ge=5, le=500)


class RakeConfig(BaseModel):
    """Configuration for pure-Python RAKE phrase extractor."""

    min_char_length: int = Field(default=3, ge=1, le=32)
    min_words: int = Field(default=1, ge=1, le=5)
    max_words: int = Field(default=4, ge=1, le=8)
    min_score: float = Field(default=1.0, ge=0.0, le=100.0)
    top_n: int = Field(default=40, ge=5, le=500)
    custom_stopwords: list[str] = Field(default_factory=list)


class TextRankConfig(BaseModel):
    """Configuration for NetworkX TextRank co-occurrence graph extractor."""

    window_size: int = Field(default=4, ge=2, le=12)
    damping: float = Field(default=0.85, ge=0.1, le=0.99)
    max_iter: int = Field(default=100, ge=10, le=500)
    tol: float = Field(default=1e-6, gt=0.0, le=1e-2)
    top_k_words: int = Field(default=35, ge=5, le=300)
    max_phrase_words: int = Field(default=4, ge=1, le=6)
    top_n: int = Field(default=40, ge=5, le=500)


class LlmPassConfig(BaseModel):
    """Configuration for optional quote-grounded LLM vocabulary extraction pass."""

    max_segments: int = Field(default=25, ge=1, le=500)
    max_chars_per_segment: int = Field(default=4000, ge=256, le=16000)
    max_tokens: int = Field(default=1024, ge=128, le=4096)
    temperature: float = Field(default=0.1, ge=0.0, le=1.0)
    require_quote_grounding: bool = True
    extract_definitions: bool = True
    system_prompt_override: str = Field(default="", max_length=2000)


class CommonRunConfig(BaseModel):
    """Shared deterministic pipeline settings across all selected extractors."""

    domain: str = Field(..., min_length=1, max_length=80)
    source_types: list[str] = Field(
        default_factory=lambda: ["sop_page", "confluence_page"]
    )
    space_keys: list[str] | None = None
    max_sections: int = Field(default=50, ge=1, le=2000)
    language: str = "en"
    lowercase_normalize: bool = True
    split_identifiers: bool = True
    strip_stopwords: bool = False
    rapidfuzz_threshold: float = Field(default=0.84, ge=0.5, le=1.0)
    numeric_code_guard: bool = True
    classify_relations: bool = True
    classify_max_pairs: int = Field(default=30, ge=0, le=500)
    queue_cap: int = Field(default=200, ge=1, le=5000)
    scoring_version: str = "termhood-v2"
    weight_cvalue: float = Field(default=0.30, ge=0.0, le=1.0)
    weight_df: float = Field(default=0.20, ge=0.0, le=1.0)
    weight_weirdness: float = Field(default=0.15, ge=0.0, le=1.0)
    weight_source_family: float = Field(default=0.15, ge=0.0, le=1.0)
    weight_extractor_agreement: float = Field(default=0.15, ge=0.0, le=1.0)
    weight_freq: float = Field(default=0.05, ge=0.0, le=1.0)
    emit_nesting_hints: bool = True
    enable_structured: bool = False
    rebuild_structured_index: bool = False
    save_extraction_run: bool = True
    enable_context_llm_fallback: bool = False
    debug_trace: bool = False


class RunRequestConfig(BaseModel):
    """Full run submission payload validated before execution."""

    selected_extractors: list[ExtractorId] = Field(min_length=1)
    common_config: CommonRunConfig
    extractor_configs: dict[str, dict[str, object]] = Field(default_factory=dict)
    inline_texts: list[dict[str, str]] = Field(default_factory=list)
    preset_id: str = ""


class ValidationReport(BaseModel):
    """Dry-run validation result with warnings and workload estimate."""

    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    estimated_segments: int = 0
    estimated_chars: int = 0
    estimated_duration_ms: float = 0.0
    normalized_extractor_configs: dict[str, dict[str, object]] = Field(
        default_factory=dict
    )


EXTRACTOR_CONFIG_MODELS: dict[ExtractorId, type[BaseModel]] = {
    "regex_rules": RegexRulesConfig,
    "spacy_np": SpacyNpConfig,
    "cvalue": CValueConfig,
    "yake_ext": YakeConfig,
    "rake_ext": RakeConfig,
    "textrank_ext": TextRankConfig,
    "llm_pass": LlmPassConfig,
}


def validate_run_config(
    request: RunRequestConfig,
    *,
    available_extractors: dict[str, ExtractorMetadata] | None = None,
    estimated_segments: int = 0,
    estimated_chars: int = 0,
) -> ValidationReport:
    """Validate selected extractors, per-extractor parameters, and dependency health."""
    errors: list[str] = []
    warnings: list[str] = []
    normalized: dict[str, dict[str, object]] = {}

    seen: set[str] = set()
    for ext_id in request.selected_extractors:
        if ext_id in seen:
            warnings.append(f"Duplicate extractor selection ignored: {ext_id}")
            continue
        seen.add(ext_id)
        model_cls = EXTRACTOR_CONFIG_MODELS.get(ext_id)
        if model_cls is None:
            errors.append(f"Unknown extractor id: {ext_id}")
            continue
        raw_cfg = request.extractor_configs.get(ext_id, {})
        try:
            parsed = model_cls.model_validate(raw_cfg)
            normalized[ext_id] = parsed.model_dump()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Invalid config for {ext_id}: {exc}")

        if available_extractors and ext_id in available_extractors:
            meta = available_extractors[ext_id]
            if not meta.health.available:
                warnings.append(
                    f"Extractor {ext_id} dependency unavailable ({meta.health.details}); "
                    "run may finish with partial_success."
                )

    if estimated_segments == 0 and not request.inline_texts:
        warnings.append(
            "No segments pre-loaded for selected sources; verify crawl cache or inline texts."
        )

    if "cvalue" in seen and estimated_segments == 1:
        warnings.append(
            "C-value/NC-value works best across multiple segments/documents; single-doc recall may be low."
        )

    # Rough deterministic CPU estimate (~0.5ms per 1k chars per extractor)
    est_ms = round(max(1.0, (estimated_chars / 1000.0) * 0.5 * max(len(seen), 1)), 2)
    return ValidationReport(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        estimated_segments=estimated_segments,
        estimated_chars=estimated_chars,
        estimated_duration_ms=est_ms,
        normalized_extractor_configs=normalized,
    )

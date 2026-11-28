"""Explainable deterministic termhood + ensemble scorer."""

from __future__ import annotations

import math

from packages.vocab.config_schema import CommonRunConfig
from packages.vocab.models import DocumentSegment, ScoringBreakdown, VocabCandidateRecord
from packages.vocab.termhood import CorpusStats, _c_value, _context_factor, _weirdness


def score_vocab_candidates(
    candidates: list[VocabCandidateRecord],
    *,
    segments: list[DocumentSegment],
    config: CommonRunConfig,
) -> list[VocabCandidateRecord]:
    """Compute explainable deterministic scores for aggregated candidates."""
    stats = CorpusStats()
    for seg in segments:
        stats.add_document(seg.text, in_domain=True)

    for cand in candidates:
        norm = cand.normalized_label
        if not norm:
            cand.composite_score = 0.0
            continue
        freq = int(stats.domain_ngrams.get(norm, 0)) or max(len(cand.evidence), 1)
        c_val = _c_value(norm, freq, [])
        ctx = _context_factor(norm, stats)
        nc_val = 0.8 * c_val + 0.2 * ctx
        df = int(stats.domain_doc_freq.get(norm, 0)) or 1
        weird = _weirdness(norm, stats)
        fam_count = max(len({e.source_type for e in cand.evidence}), 1)
        ext_agree = max(len(cand.extractors), 1)
        structural_boost = 0.15 if "regex_rules" in cand.extractors else 0.0

        composite = (
            config.weight_cvalue * math.log1p(nc_val)
            + config.weight_df * math.log1p(df)
            + config.weight_weirdness * math.log1p(weird)
            + config.weight_source_family * math.log1p(float(fam_count))
            + config.weight_extractor_agreement * math.log1p(float(ext_agree))
            + config.weight_freq * math.log1p(float(freq))
            + structural_boost
        )
        cand.composite_score = round(composite, 6)
        cand.confidence = round(min(0.99, 0.35 + 0.15 * composite), 4)
        cand.signals = ScoringBreakdown(
            scoring_version=config.scoring_version,
            c_value=round(c_val, 4),
            nc_value=round(nc_val, 4),
            context_factor=round(ctx, 4),
            doc_freq=df,
            weirdness=round(weird, 4),
            occurrence_count=freq,
            source_family_count=fam_count,
            extractor_agreement=ext_agree,
            structural_boost=structural_boost,
            statistical_score=round(nc_val, 4),
            composite_score=cand.composite_score,
        )

    candidates.sort(key=lambda c: (-c.composite_score, c.signature))
    if config.queue_cap > 0 and len(candidates) > config.queue_cap:
        return candidates[: config.queue_cap]
    return candidates

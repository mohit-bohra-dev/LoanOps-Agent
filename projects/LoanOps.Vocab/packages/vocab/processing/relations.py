"""Deterministic RapidFuzz + numeric-code-guarded relation & duplicate hints."""

from __future__ import annotations

import re

from packages.vocab.models import CandidateRelationHint, RelationKind, VocabCandidateRecord
from rapidfuzz import fuzz, process

_NUM_OR_CODE = re.compile(r"\b\d+(?:\.\d+)*\b")


def has_numeric_mismatch(a: str, b: str) -> bool:
    """Guard against merging distinct codes like 'Form 1098' vs 'Form 1099'."""
    nums_a = _NUM_OR_CODE.findall(a)
    nums_b = _NUM_OR_CODE.findall(b)
    return bool((nums_a or nums_b) and nums_a != nums_b)


def classify_deterministic_relation(
    cand_a: VocabCandidateRecord,
    cand_b: VocabCandidateRecord,
    *,
    fuzzy_score: float,
) -> tuple[RelationKind, float, str]:
    """Classify relation between two candidates without any LLM."""
    na = cand_a.normalized_label.strip().lower()
    nb = cand_b.normalized_label.strip().lower()
    if not na or not nb:
        return "unknown", 0.0, "empty_label"

    if has_numeric_mismatch(cand_a.label, cand_b.label):
        return "distinct", 0.95, "numeric_code_guard"

    # Acronym check
    alts_a = {x.lower() for x in cand_a.alt_labels}
    alts_b = {x.lower() for x in cand_b.alt_labels}
    if nb in alts_a or na in alts_b:
        return "acronym", 0.95, "schwartz_hearst_acronym"

    if na == nb or (cand_a.lemma_form and cand_a.lemma_form == cand_b.lemma_form):
        return "exact_synonym", 0.95, "lemma_or_norm_match"

    toks_a = na.split()
    toks_b = nb.split()
    if len(toks_a) < len(toks_b) and na in nb:
        return "narrower", 0.85, "nested_subphrase"
    if len(toks_b) < len(toks_a) and nb in na:
        return "broader", 0.85, "nested_superphrase"

    if fuzzy_score >= 0.92:
        return "duplicate", round(fuzzy_score, 4), "rapidfuzz_near_exact"
    if fuzzy_score >= 0.84:
        return "concept_group", round(fuzzy_score, 4), "rapidfuzz_variant"
    return "related", round(fuzzy_score, 4), "lexical_overlap"


def annotate_relation_hints(
    candidates: list[VocabCandidateRecord],
    *,
    threshold: float = 0.84,
    numeric_code_guard: bool = True,
    max_hints_per_candidate: int = 5,
    max_pairs: int = 200,
) -> int:
    """Attach RapidFuzz + nesting + acronym relation hints (always requires_review=True)."""
    if len(candidates) < 2:
        return 0

    labels = [c.normalized_label or c.label.lower() for c in candidates]
    # C++ SIMD pairwise similarity matrix via RapidFuzz
    matrix = process.cdist(
        labels,
        labels,
        scorer=fuzz.WRatio,
        score_cutoff=threshold * 100.0,
    )

    total_hints = 0
    n = len(candidates)
    for i in range(n):
        if total_hints >= max_pairs:
            break
        left = candidates[i]
        hints: list[CandidateRelationHint] = []
        for j in range(n):
            if i == j:
                continue
            raw_sim = float(matrix[i][j]) / 100.0
            right = candidates[j]

            # Also check acronym match even if string similarity is low
            is_acronym = right.normalized_label in {
                a.lower() for a in left.alt_labels
            } or left.normalized_label in {a.lower() for a in right.alt_labels}

            if raw_sim < threshold and not is_acronym:
                continue
            if numeric_code_guard and has_numeric_mismatch(left.label, right.label):
                continue

            rel, conf, reason = classify_deterministic_relation(
                left, right, fuzzy_score=raw_sim
            )
            if rel == "distinct":
                continue
            ev_refs = sorted(
                {
                    e.quote_hash
                    for e in (*left.evidence[:2], *right.evidence[:2])
                    if e.quote_hash
                }
            )
            # Leave context empty — do not invent shared context from an arbitrary side.
            hints.append(
                CandidateRelationHint(
                    target_candidate_id=right.candidate_id,
                    target_label=right.pref_label,
                    relation_type=rel,
                    score=round(raw_sim if not is_acronym else max(raw_sim, 0.95), 4),
                    confidence=conf,
                    reason=reason,
                    requires_review=True,
                    origin="inferred",
                    context=None,
                    evidence_refs=ev_refs,
                )
            )
        hints.sort(key=lambda h: (-h.score, h.target_label))
        left.duplicate_of_suggestions = hints[:max_hints_per_candidate]
        total_hints += len(left.duplicate_of_suggestions)

    return total_hints

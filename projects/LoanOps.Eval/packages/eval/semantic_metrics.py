"""Semantic foundation eval metrics (ADR-036) — report-only until baselined."""

from __future__ import annotations

from typing import Any


def vocabulary_precision(
    predicted_labels: list[str], gold_labels: list[str]
) -> float:
    if not predicted_labels:
        return 0.0
    gold = {g.lower().strip() for g in gold_labels}
    hits = sum(1 for p in predicted_labels if p.lower().strip() in gold)
    return hits / len(predicted_labels)


def duplicate_rate(candidates: list[dict[str, Any]]) -> float:
    if not candidates:
        return 0.0
    with_dup = sum(1 for c in candidates if c.get("duplicate_of_suggestions"))
    return with_dup / len(candidates)


def relationship_precision_recall(
    predicted: list[tuple[str, str, str]],
    gold: list[tuple[str, str, str]],
) -> dict[str, float]:
    """predicted/gold as (subject, predicate, object) triples."""
    gs = {tuple(x) for x in gold}
    ps = {tuple(x) for x in predicted}
    if not ps:
        return {"precision": 0.0, "recall": 0.0 if gs else 1.0}
    tp = len(ps & gs)
    return {
        "precision": tp / len(ps),
        "recall": tp / len(gs) if gs else 1.0,
    }


def provenance_coverage(facts: list[dict[str, Any]]) -> float:
    if not facts:
        return 1.0
    ok = sum(
        1
        for f in facts
        if f.get("evidence_quote_hash") or f.get("section_key") or f.get("page_id")
    )
    return ok / len(facts)


def summarize_discovery_report(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "layer": report.get("layer"),
        "candidates_written": report.get("candidates_written"),
        "candidates_suppressed": report.get("candidates_suppressed"),
        "section_count": report.get("section_count"),
        "status": report.get("status"),
    }

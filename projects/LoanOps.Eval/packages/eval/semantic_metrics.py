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


def false_merge_rate(
    predicted_concepts: list[dict[str, Any]],
) -> float:
    """Fraction of predicted concepts that collapse >=2 distinct gold sense_ids."""
    if not predicted_concepts:
        return 0.0
    merged = 0
    for c in predicted_concepts:
        senses = {str(s) for s in (c.get("gold_sense_ids") or []) if s}
        if len(senses) > 1:
            merged += 1
    return round(merged / len(predicted_concepts), 4)


def false_split_rate(
    predicted_concepts: list[dict[str, Any]],
) -> float:
    """Fraction of gold sense_ids split across >1 predicted concept."""
    sense_to_cids: dict[str, set[str]] = {}
    for idx, c in enumerate(predicted_concepts):
        cid = str(c.get("concept_id") or c.get("candidate_id") or idx)
        for s in c.get("gold_sense_ids") or []:
            ss = str(s)
            if ss:
                sense_to_cids.setdefault(ss, set()).add(cid)
    if not sense_to_cids:
        return 0.0
    split = sum(1 for cids in sense_to_cids.values() if len(cids) > 1)
    return round(split / len(sense_to_cids), 4)


def definition_completeness(
    predicted_candidates: list[dict[str, Any]],
    gold_items: list[dict[str, Any]],
) -> float:
    """Fraction of gold (term, department) definitions preserved on predicted candidates."""
    if not gold_items:
        return 1.0
    by_term: dict[str, list[dict[str, Any]]] = {}
    for c in predicted_candidates:
        term = str(c.get("normalized_label") or c.get("label") or "").strip().lower()
        if term:
            by_term.setdefault(term, []).append(c)

    hits = 0
    for g in gold_items:
        term = str(g.get("term") or "").strip().lower()
        dept = str(g.get("department") or "").strip().lower()
        cands = by_term.get(term, [])
        found = False
        for c in cands:
            for d in c.get("definitions") or []:
                if not isinstance(d, dict):
                    continue
                ctx_raw = d.get("context")
                ctx: dict[str, Any] = ctx_raw if isinstance(ctx_raw, dict) else {}
                if str(ctx.get("department") or "").strip().lower() == dept and str(
                    d.get("text") or ""
                ).strip():
                    found = True
                    break
            if found:
                break
        if found:
            hits += 1
    return round(hits / len(gold_items), 4)


def context_accuracy(
    predicted_candidates: list[dict[str, Any]],
    gold_items: list[dict[str, Any]],
) -> float:
    """Fraction of predicted contextual definitions matching gold department for (term, text)."""
    gold_by_term_dept: dict[tuple[str, str], str] = {}
    for g in gold_items:
        t = str(g.get("term") or "").strip().lower()
        d_txt = str(g.get("definition") or "").strip().lower()
        dept = str(g.get("department") or "").strip().lower()
        if t and d_txt:
            gold_by_term_dept[(t, d_txt)] = dept

    total = 0
    correct = 0
    for c in predicted_candidates:
        term = str(c.get("normalized_label") or c.get("label") or "").strip().lower()
        for d in c.get("definitions") or []:
            if not isinstance(d, dict):
                continue
            d_txt = str(d.get("text") or "").strip().lower()
            expected_dept = gold_by_term_dept.get((term, d_txt))
            if expected_dept is None:
                continue
            total += 1
            ctx_raw = d.get("context")
            ctx: dict[str, Any] = ctx_raw if isinstance(ctx_raw, dict) else {}
            if str(ctx.get("department") or "").strip().lower() == expected_dept:
                correct += 1
    if total == 0:
        # No comparable (term, definition) pairs — caller should treat as no-data.
        return -1.0
    return round(correct / total, 4)


def conflict_recall(
    predicted_candidates: list[dict[str, Any]],
    gold_conflict_terms: list[str],
) -> float:
    """Fraction of multi-sense gold terms surfaced with >=2 definitions or sense suggestions."""
    if not gold_conflict_terms:
        return 1.0
    flagged: set[str] = set()
    for c in predicted_candidates:
        term = str(c.get("normalized_label") or c.get("label") or "").strip().lower()
        defs = c.get("definitions") or []
        sugs = c.get("sense_suggestions") or []
        if len(defs) >= 2 or len(sugs) >= 1:
            flagged.add(term)
    gold_set = {t.strip().lower() for t in gold_conflict_terms if t.strip()}
    if not gold_set:
        return 1.0
    return round(len(flagged & gold_set) / len(gold_set), 4)


def resolve_precision(
    resolve_results: list[tuple[dict[str, Any], str]],
) -> float:
    """Fraction of resolve() responses whose returned senses include the expected department."""
    if not resolve_results:
        return 0.0
    hits = 0
    for res, expected_dept in resolve_results:
        exp = expected_dept.strip().lower()
        senses = res.get("senses") or []
        matched = False
        for s in senses:
            for d in s.get("definitions") or []:
                ctx = d.get("context") if isinstance(d.get("context"), dict) else {}
                if str(ctx.get("department") or "").strip().lower() == exp:
                    matched = True
                    break
            if matched:
                break
        if matched:
            hits += 1
    return round(hits / len(resolve_results), 4)

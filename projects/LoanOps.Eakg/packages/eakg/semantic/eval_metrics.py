"""Report-only vocabulary evaluation helpers (precision@K, evidence validity)."""

from __future__ import annotations

from typing import Any, Literal

Grade = Literal["term", "near-term", "not"]


def precision_at_k(
    ranked_labels: list[str],
    gold: dict[str, Grade],
    *,
    k: int,
    positive: frozenset[str] = frozenset({"term", "near-term"}),
) -> float:
    """Judged precision@K: unjudged labels ignored (denominator = judged only)."""
    if k <= 0:
        return 0.0
    top = ranked_labels[:k]
    if not top:
        return 0.0
    hits = 0
    judged = 0
    for lab in top:
        key = lab.strip().lower()
        if key not in gold:
            continue
        judged += 1
        if gold[key] in positive:
            hits += 1
    return hits / judged if judged else 0.0


def strict_precision_at_k(
    ranked_labels: list[str],
    gold: dict[str, Grade],
    *,
    k: int,
    positive: frozenset[str] = frozenset({"term", "near-term"}),
) -> float:
    """Strict precision@K: unjudged labels count as misses (denominator = k or len)."""
    if k <= 0:
        return 0.0
    top = ranked_labels[:k]
    if not top:
        return 0.0
    hits = sum(
        1
        for lab in top
        if gold.get(lab.strip().lower()) in positive
    )
    return hits / len(top)


def evidence_validity(candidates: list[dict[str, Any]]) -> float:
    """Share of candidates whose evidence quote/locator looks resolvable."""
    if not candidates:
        return 0.0
    ok = 0
    for c in candidates:
        evs = c.get("evidence") or []
        if not evs:
            continue
        good = False
        for e in evs:
            if not isinstance(e, dict) or e.get("stale"):
                continue
            if e.get("quote") or e.get("source_id") or e.get("page_id"):
                good = True
                break
        if good:
            ok += 1
    return ok / len(candidates)


def cohen_kappa(a: list[Grade], b: list[Grade]) -> float:
    """Cohen's κ for two annotator grade lists (same length)."""
    if not a or len(a) != len(b):
        return 0.0
    labels = ("term", "near-term", "not")
    n = len(a)
    agree = sum(1 for x, y in zip(a, b, strict=True) if x == y) / n
    # expected agreement
    pe = 0.0
    for lab in labels:
        pa = sum(1 for x in a if x == lab) / n
        pb = sum(1 for x in b if x == lab) / n
        pe += pa * pb
    if abs(1.0 - pe) < 1e-12:
        return 1.0 if agree == 1.0 else 0.0
    return (agree - pe) / (1.0 - pe)


def vocab_eval_report(
    candidates: list[dict[str, Any]],
    gold: dict[str, Grade],
    *,
    annotator_a: list[Grade] | None = None,
    annotator_b: list[Grade] | None = None,
) -> dict[str, Any]:
    ranked = sorted(
        candidates,
        key=lambda c: -float(c.get("composite_score") or c.get("confidence") or 0.0),
    )
    labels = [str(c.get("normalized_label") or c.get("label") or "").lower() for c in ranked]
    out: dict[str, Any] = {
        "precision_at_50": precision_at_k(labels, gold, k=50),
        "precision_at_100": precision_at_k(labels, gold, k=100),
        "strict_precision_at_50": strict_precision_at_k(labels, gold, k=50),
        "strict_precision_at_100": strict_precision_at_k(labels, gold, k=100),
        "evidence_validity": evidence_validity(candidates),
        "n_candidates": len(candidates),
        "n_gold": len(gold),
        "report_only": True,
    }
    if annotator_a is not None and annotator_b is not None:
        out["cohen_kappa"] = cohen_kappa(annotator_a, annotator_b)
    return out

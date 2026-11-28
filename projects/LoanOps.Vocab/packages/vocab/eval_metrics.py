"""Deterministic vocabulary evaluation helpers (precision@K, exact/partial F1, evidence validity)."""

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
    """Strict precision@K: unjudged labels count as misses (denominator = len(top))."""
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


def exact_prf1(
    predicted: list[str],
    gold_terms: set[str],
) -> dict[str, float]:
    """Exact normalized string Precision / Recall / F1."""
    pred_set = {p.strip().lower() for p in predicted if p.strip()}
    gold_set = {g.strip().lower() for g in gold_terms if g.strip()}
    if not pred_set or not gold_set:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0}
    tp = len(pred_set & gold_set)
    p = tp / len(pred_set)
    r = tp / len(gold_set)
    f1 = (2 * p * r / (p + r)) if (p + r) > 0 else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f1, 4)}


def partial_token_jaccard_prf1(
    predicted: list[str],
    gold_terms: set[str],
    *,
    jaccard_threshold: float = 0.5,
) -> dict[str, float]:
    """Partial Token-Jaccard Precision / Recall / F1."""
    pred_list = [p.strip().lower() for p in predicted if p.strip()]
    gold_list = [g.strip().lower() for g in gold_terms if g.strip()]
    if not pred_list or not gold_list:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0}

    def _jaccard(a: str, b: str) -> float:
        ta = set(a.split())
        tb = set(b.split())
        if not ta or not tb:
            return 0.0
        return len(ta & tb) / len(ta | tb)

    pred_hits = sum(
        1 for p in pred_list if any(_jaccard(p, g) >= jaccard_threshold for g in gold_list)
    )
    gold_hits = sum(
        1 for g in gold_list if any(_jaccard(p, g) >= jaccard_threshold for p in pred_list)
    )
    p = pred_hits / len(pred_list)
    r = gold_hits / len(gold_list)
    f1 = (2 * p * r / (p + r)) if (p + r) > 0 else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f1, 4)}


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
    """Cohen's kappa for two annotator grade lists (same length)."""
    if not a or len(a) != len(b):
        return 0.0
    labels = ("term", "near-term", "not")
    n = len(a)
    agree = sum(1 for x, y in zip(a, b, strict=True) if x == y) / n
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
    """Compute comprehensive evaluation metrics against graded gold vocabulary."""
    ranked = sorted(
        candidates,
        key=lambda c: -float(c.get("composite_score") or c.get("confidence") or 0.0),
    )
    labels = [str(c.get("normalized_label") or c.get("label") or "").lower() for c in ranked]
    gold_pos = {k.strip().lower() for k, g in gold.items() if g in {"term", "near-term"}}
    exact = exact_prf1(labels, gold_pos)
    partial = partial_token_jaccard_prf1(labels, gold_pos)
    out: dict[str, Any] = {
        "precision_at_25": precision_at_k(labels, gold, k=25),
        "precision_at_50": precision_at_k(labels, gold, k=50),
        "precision_at_100": precision_at_k(labels, gold, k=100),
        "strict_precision_at_25": strict_precision_at_k(labels, gold, k=25),
        "strict_precision_at_50": strict_precision_at_k(labels, gold, k=50),
        "strict_precision_at_100": strict_precision_at_k(labels, gold, k=100),
        "exact_precision": exact["precision"],
        "exact_recall": exact["recall"],
        "exact_f1": exact["f1"],
        "partial_precision": partial["precision"],
        "partial_recall": partial["recall"],
        "partial_f1": partial["f1"],
        "evidence_validity": evidence_validity(candidates),
        "n_candidates": len(candidates),
        "n_gold": len(gold),
        "report_only": True,
    }
    if annotator_a is not None and annotator_b is not None:
        out["cohen_kappa"] = cohen_kappa(annotator_a, annotator_b)
    return out

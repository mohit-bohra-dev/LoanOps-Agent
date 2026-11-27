from packages.eakg.semantic.eval_metrics import (
    cohen_kappa,
    evidence_validity,
    precision_at_k,
    strict_precision_at_k,
    vocab_eval_report,
)


def test_precision_at_k() -> None:
    gold = {"a": "term", "b": "not", "c": "near-term"}
    assert precision_at_k(["a", "b", "c"], gold, k=2) == 0.5
    assert precision_at_k(["a", "c"], gold, k=2) == 1.0


def test_strict_vs_judged_precision() -> None:
    gold = {"a": "term"}
    ranked = ["a", "unknown", "also_unknown"]
    # judged ignores unjudged → only "a" counted → 1.0
    assert precision_at_k(ranked, gold, k=3) == 1.0
    # strict: 1 hit / 3 → ~0.333
    assert abs(strict_precision_at_k(ranked, gold, k=3) - (1 / 3)) < 1e-9


def test_evidence_validity_and_kappa() -> None:
    cands = [
        {"evidence": [{"quote": "x", "page_id": "1"}]},
        {"evidence": [{"stale": True}]},
    ]
    assert evidence_validity(cands) == 0.5
    assert cohen_kappa(["term", "not"], ["term", "not"]) == 1.0
    rep = vocab_eval_report(
        [{"normalized_label": "a", "composite_score": 1.0, "evidence": [{"quote": "a"}]}],
        {"a": "term"},
        annotator_a=["term"],
        annotator_b=["term"],
    )
    assert rep["report_only"] is True
    assert rep["precision_at_50"] == 1.0
    assert "strict_precision_at_50" in rep

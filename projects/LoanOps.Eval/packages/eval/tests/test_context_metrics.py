"""Tests for ADR-038 Phase 7: context_vocabulary gold set, semantic_metrics, and comparison modes."""

from __future__ import annotations

import json
from pathlib import Path

from packages.eval.semantic_metrics import (
    conflict_recall,
    context_accuracy,
    definition_completeness,
    false_merge_rate,
    false_split_rate,
    resolve_precision,
)


def test_context_vocabulary_gold_file_covers_required_terms_and_departments() -> None:
    gold_path = Path("data/eval/semantic/context_vocabulary.gold.jsonl")
    assert gold_path.is_file()
    items = [json.loads(line) for line in gold_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    terms = {item["term"] for item in items}
    depts = {item["department"] for item in items}
    assert {"Customer", "Account", "Payment", "Borrower", "Escrow"} <= terms
    assert {"Billing", "Servicing", "Support", "Compliance"} <= depts


def test_phase7_metrics_compute_expected_values() -> None:
    assert false_merge_rate([{"concept_id": "c1", "gold_sense_ids": ["s1", "s2"]}, {"concept_id": "c2", "gold_sense_ids": ["s3"]}]) == 0.5
    assert false_split_rate([{"concept_id": "c1", "gold_sense_ids": ["s1"]}, {"concept_id": "c2", "gold_sense_ids": ["s1"]}]) == 1.0

    gold = [
        {"term": "Customer", "department": "Billing", "definition": "Billed party."},
        {"term": "Customer", "department": "Support", "definition": "Ticket opener."},
    ]
    preds = [
        {
            "normalized_label": "customer",
            "definitions": [
                {"text": "Billed party.", "context": {"department": "Billing"}},
                {"text": "Ticket opener.", "context": {"department": "Support"}},
            ],
            "sense_suggestions": [{"suggested_action": "different_concept"}],
        }
    ]
    assert definition_completeness(preds, gold) == 1.0
    assert context_accuracy(preds, gold) == 1.0
    assert conflict_recall(preds, ["Customer"]) == 1.0
    assert context_accuracy([], gold) == -1.0  # no-data sentinel

    res_ok = {"senses": [{"definitions": [{"context": {"department": "Billing"}}]}]}
    res_miss: dict[str, object] = {"senses": []}
    assert resolve_precision([(res_ok, "Billing"), (res_miss, "Support")]) == 0.5

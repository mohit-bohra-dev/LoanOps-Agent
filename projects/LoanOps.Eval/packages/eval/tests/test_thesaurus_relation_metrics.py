"""Thesaurus relation gold + relationship_precision_recall (report-only)."""

from __future__ import annotations

import json
from pathlib import Path

from packages.eval.semantic_metrics import relationship_precision_recall


def test_thesaurus_relations_gold_file_shape() -> None:
    gold_path = Path("data/eval/semantic/thesaurus_relations.gold.jsonl")
    assert gold_path.is_file()
    items = [
        json.loads(line)
        for line in gold_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(items) >= 3
    preds = {(i["subject"], i["predicate"], i["object"]) for i in items}
    assert ("escrow analysis", "related", "shortage") in preds
    # Aliases recorded as altLabel gold — never exactMatch.
    assert not any(i["predicate"] == "exactMatch" for i in items)
    assert any(i["predicate"] == "altLabel" for i in items)


def test_relationship_precision_recall_on_thesaurus_gold() -> None:
    gold_path = Path("data/eval/semantic/thesaurus_relations.gold.jsonl")
    gold = [
        (row["subject"], row["predicate"], row["object"])
        for row in (
            json.loads(line)
            for line in gold_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    ]
    # Perfect prediction → precision/recall 1.0
    metrics = relationship_precision_recall(gold, gold)
    assert metrics["precision"] == 1.0
    assert metrics["recall"] == 1.0
    # False positive exactMatch alias pattern should hurt precision.
    noisy = [*gold, ("ea", "exact_match", "escrow analysis")]
    bad = relationship_precision_recall(noisy, gold)
    assert bad["precision"] < 1.0
    assert bad["recall"] == 1.0

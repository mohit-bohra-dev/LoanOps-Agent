"""Typed relation classification — proposed only, never auto-merge."""

from __future__ import annotations

import pytest
from packages.eakg.semantic.relation_check import (
    classify_duplicate_suggestions,
    parse_relation_payload,
)


def test_parse_relation_payload() -> None:
    rel, conf = parse_relation_payload('{"relation":"alt_label","confidence":0.9}')
    assert rel == "alt_label"
    assert conf == 0.9
    rel2, _ = parse_relation_payload("not json")
    assert rel2 == "unknown"


@pytest.mark.asyncio
async def test_classify_duplicate_suggestions_annotates_without_merge() -> None:
    candidates = [
        {
            "candidate_id": "a",
            "label": "Escrow Deficiency",
            "duplicate_of_suggestions": [
                {
                    "candidate_id": "b",
                    "label": "EscrowDeficiency",
                    "score": 0.95,
                    "requires_review": True,
                }
            ],
        },
        {
            "candidate_id": "b",
            "label": "EscrowDeficiency",
            "duplicate_of_suggestions": [
                {
                    "candidate_id": "a",
                    "label": "Escrow Deficiency",
                    "score": 0.95,
                    "requires_review": True,
                }
            ],
        },
    ]
    n = await classify_duplicate_suggestions(candidates, max_pairs=5, chat=None)
    assert n == 1
    for c in candidates:
        for sug in c["duplicate_of_suggestions"]:
            assert sug["requires_review"] is True
            assert "relation_type" in sug
            assert sug["relation_type"] in {
                "exact_synonym",
                "alt_label",
                "broader",
                "narrower",
                "related",
                "distinct",
                "unknown",
            }
            # Never invents a merge decision field.
            assert "merged" not in sug
            assert "auto_merge" not in sug

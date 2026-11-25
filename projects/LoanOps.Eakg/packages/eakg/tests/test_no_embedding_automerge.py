"""ADR-036: embedding similarity must not auto-merge candidates."""

from __future__ import annotations

from typing import Any

import pytest


class _FakeEmbed:
    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self._vectors = vectors

    async def embed(self, text: str) -> Any:
        class _R:
            vector: list[float]

        r = _R()
        r.vector = self._vectors.get(text, [0.0, 1.0])
        return r


@pytest.mark.asyncio
async def test_cluster_records_suggestions_without_dropping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from packages.eakg import ontology_discovery as od

    # Identical vectors → would have auto-merged before ADR-036.
    fake = _FakeEmbed(
        {
            "Escrow Analysis": [1.0, 0.0],
            "Escrow Annual Analysis": [1.0, 0.0],
            "Shortage": [0.0, 1.0],
        }
    )
    monkeypatch.setattr(od, "get_embedding_provider", lambda: fake)

    candidates = [
        {
            "candidate_id": "a",
            "kind": "concept",
            "label": "Escrow Analysis",
            "evidence": [{"page_id": "1", "quote": "a"}],
        },
        {
            "candidate_id": "b",
            "kind": "concept",
            "label": "Escrow Annual Analysis",
            "evidence": [{"page_id": "2", "quote": "b"}],
        },
        {
            "candidate_id": "c",
            "kind": "concept",
            "label": "Shortage",
            "evidence": [{"page_id": "3", "quote": "c"}],
        },
    ]
    out = await od._cluster_and_synonym("escrow", candidates, 0.9, [], arts=None)  # type: ignore[arg-type]
    assert len(out) == 3
    suggestions = out[0].get("duplicate_of_suggestions") or []
    assert any(s.get("requires_review") for s in suggestions)
    # Evidence of neither candidate must not have been folded into the other.
    assert len(out[0]["evidence"]) == 1
    assert len(out[1]["evidence"]) == 1

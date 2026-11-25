"""ADR-035 Phase 3 — query-time concept boost in DocsService.search (no network)."""

from __future__ import annotations

import pytest
from packages.common.providers.embedding import EmbeddingResult
from packages.common.providers.testing import MockVectorStoreProvider
from packages.common.providers.vector_store import VectorDocument
from packages.docs.service import ONTOLOGY_CONCEPTS_NAMESPACE, DocsService


class _FakeEmbed:
    async def get_dimensions(self) -> int:
        return 3

    async def embed(self, text: str) -> EmbeddingResult:
        return EmbeddingResult(vector=[0.1, 0.2, 0.3], dimensions=3, model="fake")

    async def embed_batch(self, texts: list[str]) -> list[EmbeddingResult]:
        return [await self.embed(t) for t in texts]


async def _docs_store() -> MockVectorStoreProvider:
    """Two SOP chunks with equal cosine to the fixed query vector → default
    order is insertion order [a, b]."""
    store = MockVectorStoreProvider()
    await store.create_collection("docs", 3)
    await store.upsert(
        [
            VectorDocument(
                id="a",
                embedding=[0.9, 0.0, 0.0],
                metadata={"path": "escrow/a.md", "section_key": "1#intro", "corpus": "sop"},
                text="General escrow overview.",
            ),
            VectorDocument(
                id="b",
                embedding=[0.8, 0.0, 0.0],
                metadata={"path": "escrow/b.md", "section_key": "2#intro", "corpus": "sop"},
                text="Escrow analysis details.",
            ),
        ],
        namespace="docs",
    )
    return store


async def _seed_concept(store: MockVectorStoreProvider) -> None:
    await store.upsert(
        [
            VectorDocument(
                id="c1",
                embedding=[0.1, 0.2, 0.3],
                metadata={"concept_id": "c1", "label": "Escrow Analysis", "capability_ids": ["CapX"]},
                text="Escrow Analysis. A yearly review.",
            )
        ],
        namespace=ONTOLOGY_CONCEPTS_NAMESPACE,
    )


@pytest.mark.asyncio
async def test_concept_boost_reorders_when_section_concepts_present() -> None:
    store = await _docs_store()
    await _seed_concept(store)

    svc = DocsService(
        _FakeEmbed(),
        store,
        section_concepts={
            "2#intro": [{"concept_id": "c1", "confidence": 0.95, "capability_ids": ["CapX"]}],
        },
    )
    text = await svc.search("escrow analysis", top_k=2)

    # Boosted chunk (section_key 2#intro) is reordered ahead of the default top hit.
    assert "escrow/b.md" in text and "escrow/a.md" in text
    assert text.index("escrow/b.md") < text.index("escrow/a.md")
    # Non-citable capability hint line is appended.
    assert "related_capabilities (hints, not citable): CapX" in text


@pytest.mark.asyncio
async def test_no_boost_when_section_concepts_empty() -> None:
    store = await _docs_store()
    await _seed_concept(store)

    # Empty map → concept boost skipped. Hybrid keyword may still reorder hits;
    # that is Phase 1 behavior, not Phase 3 concept boost.
    svc = DocsService(_FakeEmbed(), store, section_concepts={})
    text = await svc.search("escrow analysis", top_k=2)

    assert "escrow/a.md" in text and "escrow/b.md" in text
    assert "related_capabilities" not in text

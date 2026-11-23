"""Doc link graph + one-hop expand (doc-graphrag P3 / ADR-035 Phase 1)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from packages.docs.link_graph import DocLinkGraph, build_doc_links, build_section_link_graph
from packages.docs.service import DocsService
from packages.common.providers.embedding import EmbeddingResult
from packages.common.providers.reranker import RerankResult, RerankerProvider
from packages.common.providers.testing import MockVectorStoreProvider
from packages.common.providers.vector_store import VectorDocument


class _FakeEmbed:
    async def get_dimensions(self) -> int:
        return 3

    async def embed(self, text: str) -> EmbeddingResult:
        return EmbeddingResult(vector=[0.1, 0.2, 0.3], dimensions=3, model="fake")

    async def embed_batch(self, texts: list[str]) -> list[EmbeddingResult]:
        return [await self.embed(t) for t in texts]


class _FakeReranker(RerankerProvider):
    async def rerank(self, query: str, documents: list[str]) -> list[RerankResult]:
        # Prefer documents that mention "disaster"
        scored = sorted(
            enumerate(documents),
            key=lambda iv: (0 if "disaster" in iv[1].lower() else 1, iv[0]),
        )
        return [RerankResult(index=i, score=float(100 - rank)) for rank, (i, _) in enumerate(scored)]


def test_build_doc_links_category_and_markdown(tmp_path: Path) -> None:
    hardship = tmp_path / "hardship"
    hardship.mkdir()
    (hardship / "forbearance.md").write_text(
        "# Forbearance\n\nSee [disaster](disaster-forbearance.md).\n",
        encoding="utf-8",
    )
    (hardship / "disaster-forbearance.md").write_text(
        "# Disaster\n\nDisaster forbearance.\n",
        encoding="utf-8",
    )
    payload = build_doc_links(tmp_path)
    kinds = {e["kind"] for e in payload["edges"]}
    assert "markdown_link" in kinds
    g = DocLinkGraph(payload["edges"])
    assert "hardship/disaster-forbearance.md" in g.neighbors("hardship/forbearance.md")


@pytest.mark.asyncio
async def test_search_one_hop_and_rerank() -> None:
    store = MockVectorStoreProvider()
    await store.create_collection("docs", 3)
    docs = [
        VectorDocument(
            id="a",
            embedding=[0.9, 0.0, 0.0],
            metadata={"path": "hardship/forbearance.md", "corpus": "sop"},
            text="Standard forbearance pauses payments.",
        ),
        VectorDocument(
            id="b",
            embedding=[0.1, 0.0, 0.0],
            metadata={"path": "hardship/disaster-forbearance.md", "corpus": "sop"},
            text="Disaster forbearance after a declared event.",
        ),
    ]
    await store.upsert(docs, namespace="docs")

    graph = DocLinkGraph(
        [
            {
                "from": "hardship/forbearance.md",
                "to": "hardship/disaster-forbearance.md",
                "kind": "markdown_link",
            }
        ]
    )
    svc = DocsService(
        _FakeEmbed(),
        store,
        reranker=_FakeReranker(),
        link_graph=graph,
        candidate_k=5,
    )
    # Force top hit to be forbearance by making its vector closer — mock scores by cosine.
    text = await svc.search("disaster options", top_k=2)
    assert "hardship/disaster-forbearance.md" in text
    assert "hardship/forbearance.md" in text
    # New citation format: "policy:{path}#{anchor}" (ADR-035 Phase 1).
    assert "policy:hardship/disaster-forbearance.md#root" in text
    assert "policy:hardship/forbearance.md#root" in text


# --- DocLinkGraph: neighbor_edges + from_payload (ADR-035 Phase 1) --------


def test_neighbor_edges_directed_hyperlink_and_undirected_parent_child() -> None:
    graph = DocLinkGraph(
        [
            {
                "from": "1#root",
                "to": "2#root",
                "kind": "hyperlink",
                "anchor_text": "A",
                "evidence_snippet": "e1",
            },
            {"from": "1#root", "to": "3#root", "kind": "parent_child"},
        ]
    )
    edges = graph.neighbor_edges("1#root")
    assert [e["kind"] for e in edges] == ["hyperlink", "parent_child"]
    assert edges[0]["anchor_text"] == "A"
    # Hyperlinks are directed: 2#root has no outgoing edge back to 1#root.
    assert graph.neighbor_edges("2#root") == []
    # parent_child stays undirected: 3#root can navigate back to 1#root.
    back = graph.neighbor_edges("3#root")
    assert len(back) == 1
    assert back[0]["to"] == "1#root"


def test_from_payload_loads_section_key_edges() -> None:
    payload = {
        "version": 2,
        "edges": [
            {
                "from": "1#root",
                "to": "2#root",
                "kind": "hyperlink",
                "anchor_text": "x",
                "evidence_snippet": "y",
            },
        ],
    }
    graph = DocLinkGraph.from_payload(payload)
    assert graph.neighbors("1#root") == ["2#root"]


# --- build_section_link_graph (ADR-035 Phase 1) ---------------------------


def _page(section_keys: list[str], *, version: str = "v1", path: str = "p.md") -> dict[str, Any]:
    return {"section_keys": section_keys, "version": version, "path": path}


def test_build_section_link_graph_anchor_fallback() -> None:
    pages = {
        "1": _page(["1#root", "1#intro"], version="v1"),
        "2": _page(["2#root", "2#details"], version="v2"),
    }
    raw_links = [
        {
            "from_section_key": "1#intro",
            "to_page_id": "2",
            "to_anchor": "details",
            "anchor_text": "Details",
            "evidence_snippet": "see details",
        },
        {
            "from_section_key": "1#intro",
            "to_page_id": "2",
            "to_anchor": "missing-anchor",
            "anchor_text": "Missing",
            "evidence_snippet": "see missing",
        },
    ]
    # max_hub_ratio=1.0: this test is about anchor resolution, not hub
    # filtering — both edges share the same (src, target) page pair, which
    # the default 0.25 ratio would otherwise flag as a hub in a 2-page crawl.
    payload = build_section_link_graph(raw_links, pages=pages, max_hub_ratio=1.0)
    assert payload["version"] == 2
    by_anchor_text = {e["anchor_text"]: e for e in payload["edges"]}

    resolved = by_anchor_text["Details"]
    assert resolved["to"] == "2#details"
    assert resolved["anchor_resolved"] is True
    assert resolved["source_version"] == "v1"
    assert resolved["kind"] == "hyperlink"

    fallback = by_anchor_text["Missing"]
    assert fallback["to"] == "2#root"
    assert fallback["anchor_resolved"] is False


def test_build_section_link_graph_drops_out_of_crawl_and_self_links() -> None:
    pages = {"1": _page(["1#root"])}
    raw_links = [
        {
            "from_section_key": "1#root",
            "to_page_id": "999",
            "to_anchor": None,
            "anchor_text": "External",
            "evidence_snippet": "...",
        },
        {
            "from_section_key": "1#root",
            "to_page_id": None,
            "to_anchor": "root",
            "anchor_text": "Self",
            "evidence_snippet": "...",
        },
    ]
    payload = build_section_link_graph(raw_links, pages=pages)
    assert payload["edges"] == []


def test_build_section_link_graph_hub_filter() -> None:
    pages = {
        "1": _page(["1#root"]),
        "2": _page(["2#root"]),
        "3": _page(["3#root"]),
        "4": _page(["4#root"]),
        "home": _page(["home#root"]),
    }
    raw_links = [
        {
            "from_section_key": f"{src}#root",
            "to_page_id": "home",
            "to_anchor": None,
            "anchor_text": "Home",
            "evidence_snippet": "see home",
        }
        for src in ("1", "2", "3", "4")
    ] + [
        {
            "from_section_key": "1#root",
            "to_page_id": "2",
            "to_anchor": None,
            "anchor_text": "See b",
            "evidence_snippet": "...",
        },
    ]
    payload = build_section_link_graph(raw_links, pages=pages, max_hub_ratio=0.25)
    targets = {e["to"].split("#", 1)[0] for e in payload["edges"]}
    # 4/5 pages link to "home" (> 25%) -> hub, all edges into it dropped.
    assert "home" not in targets
    # Non-hub edge survives.
    assert "2" in targets
    assert payload["crawl_hash"]
    assert payload["link_hash"]


def test_build_section_link_graph_is_deterministic() -> None:
    pages = {"1": _page(["1#root"]), "2": _page(["2#root"])}
    raw_links = [
        {
            "from_section_key": "1#root",
            "to_page_id": "2",
            "to_anchor": None,
            "anchor_text": "B",
            "evidence_snippet": "...",
        },
    ]
    first = build_section_link_graph(raw_links, pages=pages, max_hub_ratio=1.0)
    second = build_section_link_graph(raw_links, pages=pages, max_hub_ratio=1.0)
    assert first == second
    assert first["edges"]  # sanity: the edge actually survived (not hub-filtered)

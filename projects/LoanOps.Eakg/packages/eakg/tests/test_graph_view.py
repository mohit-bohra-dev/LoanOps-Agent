"""Unit tests for Knowledge Studio graph_view builder."""

from __future__ import annotations

from pathlib import Path

from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.eakg.semantic.graph_view import build_graph_view


def test_build_graph_view_nodes_edges_and_focus(tmp_path: Path) -> None:
    store = FileEakgArtifactStore(tmp_path / "store", registry_path=tmp_path / "r.yaml")
    store.ensure_schema()
    store.put_kv(
        "ontology.release.escrow.0.1.0",
        {
            "domain": "escrow",
            "version": "0.1.0",
            "candidates": [
                {
                    "candidate_id": "c1",
                    "kind": "concept",
                    "label": "Escrow Analysis",
                    "relation": {
                        "predicate": "broader",
                        "object_label": "Escrow",
                    },
                },
                {
                    "candidate_id": "c2",
                    "kind": "concept",
                    "label": "Escrow",
                },
            ],
            "layers": {
                "thesaurus": [
                    {
                        "candidate_id": "t1",
                        "kind": "concept",
                        "label": "Escrow Analysis",
                        "relation": {
                            "predicate": "related",
                            "object_label": "Shortage",
                        },
                    }
                ]
            },
        },
    )
    store.put_kv(
        "ontology.active.escrow",
        {"domain": "escrow", "version": "0.1.0"},
    )
    store.put_kv(
        "kg.relation_facts.escrow",
        {
            "domain": "escrow",
            "facts": [
                {
                    "subject": "Escrow Analysis",
                    "object": "Shortage",
                    "predicate": "detects",
                    "page_id": "p1",
                    "quote": "analysis detects shortage",
                    "quote_hash": "abc",
                    "section_key": "p1#s1",
                }
            ],
        },
    )
    store.put_kv(
        "kg.page_versions",
        {"p1": {"facts": 1, "ontology_version": "0.1.0"}},
    )

    g = build_graph_view("escrow", arts=store)
    assert g["version"] == "0.1.0"
    assert "concept:escrow analysis" in g["nodes"]
    assert "concept:escrow" in g["nodes"]
    assert "page:p1" in g["nodes"]
    kinds = {e["kind"] for e in g["edges"]}
    assert "broader" in kinds
    assert "related" in kinds or "fact" in kinds
    fact_edges = [e for e in g["edges"] if e["kind"] == "fact"]
    assert fact_edges
    assert fact_edges[0]["meta"]["evidence"]["quote_hash"] == "abc"

    trimmed = build_graph_view(
        "escrow", focus="Escrow Analysis", depth=1, arts=store
    )
    assert "concept:escrow analysis" in trimmed["nodes"]
    # depth 1 keeps direct neighbors only
    assert len(trimmed["nodes"]) <= len(g["nodes"])

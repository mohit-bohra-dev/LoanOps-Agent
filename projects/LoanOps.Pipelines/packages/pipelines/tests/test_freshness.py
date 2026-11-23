"""Asset-state freshness helpers."""

from __future__ import annotations

from pathlib import Path

from packages.eakg.artifact_store import FileEakgArtifactStore
from packages.pipelines.freshness import (
    asset_key_api_index,
    evaluate_freshness,
    store_api_index_hashes,
)


def test_evaluate_freshness_never_materialized(tmp_path: Path) -> None:
    reg = tmp_path / "repositories.yaml"
    reg.write_text("repositories: []\n", encoding="utf-8")
    store = FileEakgArtifactStore(tmp_path / "pipeline_store", registry_path=reg)
    store.ensure_schema()
    result = evaluate_freshness(store, "openapi_to_api_index", environment="dev")
    assert result["status"] == "stale"
    assert result["reason"] == "never_materialized"


def test_store_and_key(tmp_path: Path) -> None:
    reg = tmp_path / "repositories.yaml"
    reg.write_text("repositories: []\n", encoding="utf-8")
    store = FileEakgArtifactStore(tmp_path / "pipeline_store", registry_path=reg)
    store.ensure_schema()
    store_api_index_hashes(
        store,
        "dev",
        {"fees": {"spec_hash": "aaa", "interface_hash": "bbb"}},
    )
    got = store.get_asset_state(asset_key_api_index("dev"))
    assert got is not None
    assert got["apps"]["fees"]["spec_hash"] == "aaa"
    other = evaluate_freshness(store, "eakg_sync_nightly", environment="dev")
    assert other["status"] == "unknown"


def test_doc_pipeline_freshness_tracks_crawl_hash(tmp_path: Path) -> None:
    reg = tmp_path / "repositories.yaml"
    reg.write_text("repositories: []\n", encoding="utf-8")
    store = FileEakgArtifactStore(tmp_path / "pipeline_store", registry_path=reg)
    store.ensure_schema()

    # No crawl manifest yet.
    result = evaluate_freshness(store, "sop_to_link_graph", environment="dev")
    assert result["status"] == "unknown"
    assert result["reason"] == "no_crawl_manifest"

    store.put_kv("docs.crawl_manifest", {"crawl_hash": "abc123", "pages": {}})

    # Manifest exists but downstream artifacts were never written.
    result = evaluate_freshness(store, "sop_to_link_graph", environment="dev")
    assert result["status"] == "stale"
    assert result["reason"] == "never_materialized"

    result = evaluate_freshness(store, "sop_to_doc_embeddings", environment="dev")
    assert result["status"] == "stale"
    assert result["reason"] == "never_materialized"

    # Downstream artifacts written with a stale crawl_hash.
    store.put_kv("docs.doc_links", {"version": 1, "edges": [], "crawl_hash": "old"})
    store.put_kv(
        "docs.embed_manifest", {"page1": {"version": "1", "chunk_ids": [], "crawl_hash": "old"}}
    )
    assert evaluate_freshness(store, "sop_to_link_graph")["status"] == "stale"
    assert evaluate_freshness(store, "sop_to_doc_embeddings")["status"] == "stale"

    # Downstream artifacts written with the current crawl_hash → fresh.
    store.put_kv("docs.doc_links", {"version": 1, "edges": [], "crawl_hash": "abc123"})
    store.put_kv(
        "docs.embed_manifest",
        {"page1": {"version": "1", "chunk_ids": [], "crawl_hash": "abc123"}},
    )
    fresh_links = evaluate_freshness(store, "sop_to_link_graph")
    assert fresh_links["status"] == "fresh"
    fresh_embed = evaluate_freshness(store, "sop_to_doc_embeddings")
    assert fresh_embed["status"] == "fresh"

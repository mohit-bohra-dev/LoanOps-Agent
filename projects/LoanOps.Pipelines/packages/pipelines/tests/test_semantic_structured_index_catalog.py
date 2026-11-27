"""Catalog registers semantic_structured_index pipeline."""

from __future__ import annotations

from packages.pipelines.catalog import PIPELINES, get_pipeline


def test_semantic_structured_index_in_catalog() -> None:
    assert "semantic_structured_index" in PIPELINES
    spec = get_pipeline("semantic_structured_index")
    assert spec is not None
    assert spec.pipeline_id == "semantic_structured_index"
    assert spec.default_params.get("domain") == "escrow"
    assert "environment" in spec.default_params

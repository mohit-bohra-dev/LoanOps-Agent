"""ADR-036: one catalog pipeline per semantic layer; no inter-layer cascade."""

from __future__ import annotations

from packages.eakg.semantic.discover import LAYER_PIPELINES
from packages.eakg.semantic.state import LAYERS
from packages.pipelines.catalog import PIPELINES


def test_every_layer_has_pipeline() -> None:
    assert set(LAYER_PIPELINES) == set(LAYERS)
    for layer, pipeline_id in LAYER_PIPELINES.items():
        assert pipeline_id in PIPELINES, f"missing pipeline for layer={layer}"
        spec = PIPELINES[pipeline_id]
        assert spec.pipeline_id == pipeline_id
        assert spec.downstream == (), f"{pipeline_id} must not cascade layers"


def test_deleted_aliases_absent() -> None:
    for dead in (
        "semantic_discover",
        "sop_to_ontology_discovery",
        "sop_to_ontology_concepts",
    ):
        assert dead not in PIPELINES


def test_requires_approved_layers_declared() -> None:
    assert PIPELINES["semantic_taxonomy"].requires_approved_layers == ("vocabulary",)
    assert PIPELINES["semantic_thesaurus"].requires_approved_layers == ("vocabulary",)
    assert PIPELINES["semantic_ontology"].requires_approved_layers == ("vocabulary",)
    assert PIPELINES["sop_to_knowledge_graph"].requires_approved_layers == ("ontology",)
    assert PIPELINES["semantic_vocabulary"].requires_approved_layers == ()

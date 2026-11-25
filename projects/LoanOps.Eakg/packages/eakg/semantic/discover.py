"""Layer → catalog pipeline_id map (ADR-036).

Each semantic layer is its own pipeline. ``POST /ontology/discover`` keeps a
``layer`` body field and looks up the real pipeline id here. HITL approve /
publish gates every hop — no inter-layer ``downstream`` cascade.
"""

from __future__ import annotations

LAYER_PIPELINES: dict[str, str] = {
    "vocabulary": "semantic_vocabulary",
    "metadata_schema": "semantic_metadata_schema",
    "taxonomy": "semantic_taxonomy",
    "thesaurus": "semantic_thesaurus",
    "ontology": "semantic_ontology",
    "competency_question": "semantic_competency_questions",
}


def pipeline_id_for_layer(layer: str) -> str | None:
    """Return catalog pipeline_id for a semantic layer, or None if unknown."""
    key = str(layer or "").strip().lower()
    return LAYER_PIPELINES.get(key)

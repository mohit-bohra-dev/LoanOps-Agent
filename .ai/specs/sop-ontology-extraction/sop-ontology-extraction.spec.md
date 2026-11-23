# SOP Ontology Extraction — Spec

## Pipelines

- `sop_to_ontology_concepts`: hash-verify active releases; core-only fallback; per-section SHACL; write `docs.section_concepts` + GraphDB `sop_concepts_<domain>`.
- `ontology_to_concept_embeddings`: embed approved labels/definitions/synonyms into `ontology_concepts` (never citable).

## Query time

Concept boost via section_key join. `related_capabilities` hints only — agent calls SSE tools for `tool:` citations. Ontology publish marks concepts pipelines stale (`ontology_ahead`); doc embeddings unchanged.

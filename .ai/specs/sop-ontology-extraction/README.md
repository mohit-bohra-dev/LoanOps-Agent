# SOP Ontology Extraction

Phase 3: approved-only concept extraction, SHACL, concept embeddings, query-time concept boost and non-citable EAKG hints.

**Successor:** [sop-semantic-foundation](../sop-semantic-foundation/README.md) (ADR-036) — ontology-guided KG extraction supersedes mentions-only mode.

## Executive Summary

**Status**: Approved for implementation · **Version**: 1.0.0 · **Created**: 2026-11-23

### What Gets Implemented

- `sop_to_knowledge_graph` (`mode=mentions` or `full`) — active releases only,
  SHACL quarantine, `docs.section_concepts` + GraphDB (supersedes
  `sop_to_ontology_concepts`)
- `ontology_to_concept_embeddings`
- Query-time concept boost joined by `section_key`; `related_capabilities` hints (not citable)

### Documents

- [User Stories](./sop-ontology-extraction.story.md)
- [Technical Specification](./sop-ontology-extraction.spec.md)
- [Implementation Plan](./sop-ontology-extraction.plan.md)

### Gate

Gate 3: paraphrase slice improves over Gate 1 with no regressions. If not, keep RDF outputs and disable concept boost.

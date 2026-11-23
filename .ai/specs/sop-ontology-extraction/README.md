# SOP Ontology Extraction

Phase 3: approved-only concept extraction, SHACL, concept embeddings, query-time concept boost and non-citable EAKG hints.

## Executive Summary

**Status**: Approved for implementation · **Version**: 1.0.0 · **Created**: 2026-11-23

### What Gets Implemented

- `sop_to_ontology_concepts` — active releases only, SHACL quarantine, `docs.section_concepts` + GraphDB
- `ontology_to_concept_embeddings`
- Query-time concept boost joined by `section_key`; `related_capabilities` hints (not citable)

### Documents

- [User Stories](./sop-ontology-extraction.story.md)
- [Technical Specification](./sop-ontology-extraction.spec.md)
- [Implementation Plan](./sop-ontology-extraction.plan.md)

### Gate

Gate 3: paraphrase slice improves over Gate 1 with no regressions. If not, keep RDF outputs and disable concept boost.

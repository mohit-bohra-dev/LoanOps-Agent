# Knowledge Studio UI

Stage-based review workspace for the governed Ontology Pipeline (ADR-036),
inspired by Jessica Talisman's Ontology Pipeline Studio. Replaces the Eval
portal's raw-JSON Semantics and Ontology tabs.

Builds on [sop-semantic-foundation](../sop-semantic-foundation/README.md).

## Executive Summary

**Status**: Approved for implementation · **Version**: 1.0.0 · **Created**: 2026-11-25

### What Gets Implemented

- Knowledge Studio shell inside the Eval portal (one tab replacing Semantics + Ontology)
- Stage bar: Sources → Vocabulary → Metadata → Taxonomy → Thesaurus → Ontology → Graph → RDF → Validation → Releases
- Shared evidence-backed candidate review panel (approve / reject / defer / modify / merge)
- Three small read-only APIs: release list, RDF artifact export, KG graph view
- Graph explorer ported from PennySense Lens (vis-network), with provenance on fact edges
- No new env vars, no new providers, no auto-approve or auto-publish

### Documents

- [User Stories](./knowledge-studio.story.md)
- [Technical Specification](./knowledge-studio.spec.md)
- [Implementation Plan](./knowledge-studio.plan.md)

### Gate

Studio opens for a domain with pending candidates; reviewer can approve with
evidence visible; RDF artifact and graph view load for an active release;
publish remains blocked when validation fails.

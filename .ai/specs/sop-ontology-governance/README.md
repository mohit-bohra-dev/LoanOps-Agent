# SOP Ontology Governance

Phase 2: discover ontology candidates from SOP sections and govern them with human review. Approved releases are immutable SemVer bundles.

**Successor:** [sop-semantic-foundation](../sop-semantic-foundation/README.md) (ADR-036) generalizes this into vocabulary → taxonomy → thesaurus → ontology → KG.

## Executive Summary

**Status**: Approved for implementation · **Version**: 1.0.0 · **Created**: 2026-11-23

### What Gets Implemented

- Core Ontology v4 (git + ADR only): DocSection, BusinessConcept, BusinessRule, ConceptRelationship
- `semantic_ontology` — manual ontology-layer discovery, pending candidates only
  (supersedes `sop_to_ontology_discovery`)
- HITL: ontology_review module, `/ontology/*` routes (API-key scoped), portal tab, CLI
- SemVer publish, deprecate-not-delete, rollback

### Documents

- [User Stories](./sop-ontology-governance.story.md)
- [Technical Specification](./sop-ontology-governance.spec.md)
- [Implementation Plan](./sop-ontology-governance.plan.md)

### Gate

Gate 2: at least one domain release published from real discovery; reviewer approval rate recorded.

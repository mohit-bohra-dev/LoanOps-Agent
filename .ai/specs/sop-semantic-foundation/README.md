# SOP Semantic Foundation

Governed Ontology Pipeline for SOP documents (ADR-036): controlled vocabulary →
metadata schema → taxonomy → thesaurus → ontology → knowledge graph.

Successor to [sop-ontology-governance](../sop-ontology-governance/README.md) and
[sop-ontology-extraction](../sop-ontology-extraction/README.md).

## Executive Summary

**Status**: Approved for implementation · **Version**: 1.0.0 · **Created**: 2026-11-25

### What Gets Implemented

- Shared event-sourced semantic candidate model (`layer` + pack_schema 2)
- One catalog pipeline per layer (`semantic_vocabulary`,
  `semantic_metadata_schema`, `semantic_taxonomy`, `semantic_thesaurus`,
  `semantic_ontology`, `semantic_competency_questions`); no inter-layer cascade;
  HITL review/publish; SKOS + OWL + SHACL packs
- Ontology-guided `sop_to_knowledge_graph` with provenance and per-page named graphs
- Retrieval: vocabulary/taxonomy expansion, `query_sop_knowledge`, SemanticContext
- Semantics portal (Eval UI) + `/ontology/*` / `/kg/*` APIs
- Pilot: Escrow Management ancestor crawl + full layer walkthrough

### Documents

- [User Stories](./sop-semantic-foundation.story.md)
- [Technical Specification](./sop-semantic-foundation.spec.md)
- [Implementation Plan](./sop-semantic-foundation.plan.md)

### Gate

Gate: escrow pilot publishes a multi-layer semantic pack; KG facts have ≥95%
provenance coverage; embedding auto-merge regression green; eval baselines recorded.

### Pilot baselines (2026-11-25 structural)

| Field | Value |
|-------|-------|
| Run id | `escrow-semantic-pilot-2026-11-25` |
| Mode | structural-only (no Bedrock; `$0` LLM cost) |
| Crawl pages | 2 (`1887175360`, `4178706738`) |
| Publish | `escrow` **0.3.0** (steward), ~692 concepts, pack_schema 2 |
| Layer writes (governed) | vocab 22 / meta 20 / taxo 4 / thes 36 / onto 47 / CQ 1 |
| KG | 2 pages, **71** facts (write_graph=False), 14 sections tagged |
| Concept embeddings | 12 |
| Governance | AI publish blocked; validation pass |
| Vocab precision vs gold | 0.0566 (report-only) |
| Vocab duplicate rate | 0.4151 (report-only) |
| Relationship P/R | 0.0 / 0.0 (report-only) |

Evidence: `data/pipeline_store/escrow_semantic_pilot_report.json`,
`data/pipeline_store/escrow_semantic_pilot_baselines.json`,
`scripts/run_escrow_semantic_pilot.py`. LLM re-run after SSO lifts fact/precision baselines;
existing eval thresholds unchanged.

### Governance amendment (2026-11-25)

- Competency-question layer + evaluate API
- Domain owners / denylist / no self-approval / owner-only publish when configured
- Validation matrix blocks SHACL + taxonomy cycles at publish
- `semantic_assist` proposals-only; Semantics UI Governance tab
- Section metadata, taxonomy heading signal, KG PROV-O + relation facts
- One catalog pipeline per layer; no inter-layer cascade (ADR-036 amendment)

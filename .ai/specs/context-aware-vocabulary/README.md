# Context-Aware Enterprise Vocabulary & Knowledge Graph

Delta on the ADR-036 governed semantic foundation and ADR-037 advisory layer
triage: **term-key aggregation with multiple contextual definitions**, stable
`concept_id` / `concept_iri` minting, W3C ORG + `loanops:appliesInContext`
modelling, provenance-preserving fold, and contextual concept resolution —
**not** a second vocabulary or KG platform.

Parent: [SOP Semantic Foundation](../sop-semantic-foundation/README.md) ·
Related: [Vocabulary Multi-Source](../vocabulary-multi-source/README.md).

## Executive Summary

**Status**: Phase 1 Implementing (ADR-038) · **Version**: 0.1.0 · **Created**: 2026-11-30

### Phase 0 Audit — What Already Exists

- **Two candidate pipelines:**
  - Vocab platform (`projects/LoanOps.Vocab/packages/vocab/models.py`): `VocabCandidateRecord`, `CandidateEvidence`, `RawMention`, `TriageHint`.
  - Governed fold (`projects/LoanOps.Eakg/packages/eakg/semantic/state.py`): `SemanticCandidate` and `fold_candidates`.
- **Vocab run stages** (`orchestrator.py`): `validate`, `ingest`, `extract.<id>`, `aggregate`, `relations`, `score`, `triage` (ADR-037), `persist`, `extraction_run`.
- **Extractors:** six deterministic extractors plus optional quote-grounded `llm_pass` (`extractors/llm_pass.py`, `LlmPassConfig`, `features.grounded`).
- **Evidence:** verbatim `doc_id`, `segment_id`, `source_type`, `locator`, `start_char`/`end_char`, `quote`, `quote_hash`, `extractor_id`/`extractor_version`, `extracted_at`, `stale`.
- **Append-only review loop:** `ontology.decision` events via `ontology_review.py` `decide()`.
- **Proposal integrity (M1a):** `proposal_integrity.py` blocks `approved` / `modified` on proposal payloads (and Postgres trigger).
- **Advisory triage (ADR-037):** `suggested_layer` (`vocabulary | metadata | process_rule | noise`) is advisory only; `layer` stays `vocabulary`.
- **SKOS release packs** (`release.py` `build_domain_turtle`): `prefLabel`, `altLabel`, `hiddenLabel`, `definition`, `broader`, `narrower`, `related`, `exactMatch`, `closeMatch` in KV, SHACL soft-gated.
- **Ontology** (`ontology.ttl`): defines `loanops:Application` and `loanops:BusinessProcess` under `https://loanops.local/ontology/`.

### Gap Analysis

1. **Identity is the label:** `signature(domain, kind, normalize_label(label), layer)` is both fold key and `candidate_id`, collapsing distinct senses of `"Customer"` in one domain.
2. **Only one definition survives:** `aggregator.py` keeps the first definition; `fold_candidates` keeps the last definition. With `llm_pass` extracting prose definitions, multi-source definitions are lost.
3. **Published IRIs collide:** `{domain}/{kind}/{slug(label)}` in `release.py` overwrites colliding labels.
4. **No context dimensions:** Nothing records department, application, or process on a mention, definition, or candidate; no organizational-unit concept exists.
5. **No contextual retrieval:** No `GET /ontology/concepts/resolve` endpoint exists for term + context resolution.
6. **No sense/context eval metrics:** No metrics for false merge, false split, context accuracy, or conflict recall.

### Phased Roadmap

- **Phase 1 (this build):** `DefinitionContext` & `ContextualDefinition` models, `context_resolver.py` + `data/ontology/context_map.yaml`, `vocab.context` observable stage, multi-definition `aggregator.py` & `fold_candidates`, `bridge.py` forwarding, `proposal_integrity.py` guard on `definitions[].status`, `003_vocab_candidate_definitions.sql` parity, API + Vocab Lab UI read-only Definitions list.
- **Phase 2:** Sense suggestions within a term key (limited to `vocabulary`-triaged candidates) + `decide()` sense actions with required rationale; unit-test guard against auto-merge.
- **Phase 3:** Stable `concept_id` / `concept_iri` minting, collision-safe pack serialization, W3C ORG + `loanops:appliesInContext` RDF resource-valued definitions, updated SHACL shape.
- **Phase 4:** Relationship `origin`, context, and evidence refs; inferred vs approved distinction in packs.
- **Phase 5/6:** `GET /ontology/concepts/resolve` query service from active pack.
- **Phase 7:** Synthetic `context_vocabulary.gold.jsonl` + new metrics in `semantic_metrics.py` + `vocab_baseline_eval.py` comparison modes.
- **Phase 8:** Knowledge Studio `CandidatePanel` Senses view, side-by-side definition comparison, conflict badge, and sense-decision buttons.

## Documents

- [User Stories](./context-aware-vocabulary.story.md)
- [Technical Specification](./context-aware-vocabulary.spec.md)
- [Implementation Plan](./context-aware-vocabulary.plan.md)

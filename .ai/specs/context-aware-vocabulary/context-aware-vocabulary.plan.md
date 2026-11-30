# Implementation Plan — Context-Aware Enterprise Vocabulary & KG

## Phase 1 — Contextual Definitions & Provenance (Current)
- [x] Prereq: ADR-037 advisory triage Phase 1 committed (`118e739`).
- [x] Spec package authored in `.ai/specs/context-aware-vocabulary/`.
- [x] ADR-038 recorded in `decisions.md`.
- [x] `models.py` & `config_schema.py`: `DefinitionContext`, `ContextualDefinition`, `RawMention.context`, `VocabCandidateRecord.definitions`, `CommonRunConfig.enable_context_llm_fallback`.
- [x] `data/ontology/context_map.yaml` & `processing/context_resolver.py` + `vocab.context` stage in `orchestrator.py`.
- [x] `aggregator.py` multi-definition union + `bridge.py` forwarding.
- [x] `state.py` `SemanticCandidate.definitions` & `fold_candidates` union/modify + `proposal_integrity.py` guard.
- [x] `003_vocab_candidate_definitions.sql` + UI `types.ts` & `RunResultsWorkspace.tsx` read-only Definitions list.
- [x] Comprehensive tests + `mypy --strict` + contract tests + `npm run build` + `vocab_baseline_eval.py`.

## Phase 2 — Sense Disambiguation Suggestions (Next)
- Sense clustering/suggestion signal for `vocabulary`-triaged candidates only.
- `decide()` sense actions (`same_concept`, `contextual_definition`, `different_concept`, `related_concept`, `insufficient_evidence`, `needs_clarification`) with required rationale.

## Phase 3 — Stable Concept IRIs & W3C ORG RDF Serialization
- Mint `concept_id` / `concept_iri` on approval; collision-safe `{slug}-{short_id}` in `release.py`.
- Resource-valued `skos:definition` + `org:OrganizationalUnit` + `loanops:appliesInContext` + SHACL update.

## Phase 4 — Relationship Provenance & Context
- Add `origin`, `context`, `evidence_refs` to `relation` / `vocab_candidate_relations`.

## Phase 5/6 — Contextual Concept Resolution API
- `GET /ontology/concepts/resolve` over active SKOS pack.

## Phase 7 — Evaluation & Metrics
- `data/eval/semantic/context_vocabulary.gold.jsonl`, `semantic_metrics.py` metrics, `vocab_baseline_eval.py` comparison modes.

## Phase 8 — Knowledge Studio Senses UI
- `CandidatePanel` Senses view grouped by context, side-by-side comparison, conflict badge, and sense-decision actions.

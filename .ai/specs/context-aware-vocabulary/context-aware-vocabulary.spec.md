# Technical Specification — Context-Aware Enterprise Vocabulary & KG

## 1. Logical-to-Physical Data Model

```mermaid
flowchart LR
  Mention["RawMention"] --> Ctx["vocab.context: ContextResolver"]
  Ctx --> Agg["aggregate_mentions (term key)"]
  Agg --> Term["Candidate = term key"]
  Term --> Triage["vocab.triage (ADR-037, advisory)"]
  Term --> Defs["definitions: list[ContextualDefinition]"]
  Defs --> Senses["Phase 2: sense suggestions (vocabulary-triaged only)"]
  Senses --> Review["decide(): sense actions + rationale"]
  Review --> Concept["Phase 3: approved concept (stable concept_iri)"]
  Concept --> Pack["SKOS pack in KV"]
  Pack --> Resolve["Phase 5/6: GET /ontology/concepts/resolve"]
```

### 1.1 Pydantic & Dataclass Models (Phase 1)

- `ContextSource = Literal["curated_map", "llm_inferred", "steward"]`
- `DefinitionStatus = Literal["unverified", "approved", "rejected", "conflicting"]`
- `DefinitionContext(BaseModel)`:
  - `department: str = ""`
  - `domain: str = ""`
  - `application: str = ""`
  - `process: str = ""`
  - `note: str = ""`
- `ContextualDefinition(BaseModel)`:
  - `definition_id: str` — SHA-256[:16] of `normalized_text | department | domain | application | process`
  - `text: str`
  - `context: DefinitionContext = Field(default_factory=DefinitionContext)`
  - `context_source: ContextSource = "curated_map"`
  - `evidence_refs: list[str] = Field(default_factory=list)` (list of `quote_hash`)
  - `extraction_method: str = ""` (`extractor_id`, e.g., `regex_rules`, `llm_pass`, or `steward`)
  - `quote_grounded: bool = True` (`bool(features.get("grounded", True))` for `llm_pass`, `True` for deterministic extractors)
  - `status: DefinitionStatus = "unverified"`
- `RawMention`: adds `context: DefinitionContext | None = None`, `context_source: ContextSource = "curated_map"`.
- `VocabCandidateRecord`: adds `definitions: list[ContextualDefinition] = Field(default_factory=list)` next to `triage`.
- `SemanticCandidate` (`eakg/semantic/state.py`): adds `definitions: list[dict[str, Any]] = field(default_factory=list)`, serialized in `to_dict()` (default `[]`).

### 1.2 Context Resolution (`processing/context_resolver.py`)

- Reads `data/ontology/context_map.yaml` (curated mapping of `space_keys`, `repositories`, `applications`, and `doc_prefixes` to `{department, domain, application, process, note}`).
- Matches segment/mention metadata (`space_key`, `locator`, `doc_id`, `source_type`) against `context_map.yaml`.
- When unmapped and `config.enable_context_llm_fallback` is `True`: calls `get_chat_provider()` using the sync-safe `_run_coro` pattern from `llm_pass.py` to infer `{department, application, process, note}`, always setting `context_source="llm_inferred"`.
- Runs as observable stage `vocab.context` in `orchestrator.py` between `vocab.extract.*` and `vocab.aggregate`, recording `counts = {"input": len(all_mentions), "output": len(all_mentions), "mapped": ..., "llm_inferred": ..., "unmapped": ...}`.

### 1.3 Aggregation, Fold, Bridge & Integrity

- `aggregate_mentions`: builds `ContextualDefinition` whenever `m.definition.strip()` is non-empty, deduplicating by `definition_id` and merging `evidence_refs` (`quote_hash`). Never overwrites an existing distinct definition. Scalar `definition` is set to the first definition's text if empty.
- `bridge.py`: `candidate_to_semantic_proposal` forwards `"definitions": [d.model_dump() for d in cand.definitions]` alongside `suggested_layer` and `triage_reason`.
- `state.py` `fold_candidates`: unions `definitions` by `definition_id` (merging `evidence_refs`), never letting proposals overwrite steward-set definition statuses (`approved` / `rejected` / `conflicting`). `modify` action supports `patch["definitions"]` or `patch["definition_status"]` (`{"definition_id": ..., "status": ...}`) to update a definition's status. Scalar `definition` reflects primary approved definition text, or first definition text when none is approved.
- `proposal_integrity.py`: `assert_proposal_writable` rejects any proposal where `definitions[].status` is in `STEWARD_ONLY_PROPOSAL_STATUSES` (`approved`, `modified`). `audit_forbidden_proposal_statuses` reports such violations.

### 1.4 Storage, API & UI (Phase 1)

- File JSONL store persists `definitions` automatically via `model_dump_json()`.
- Additive SQL parity migration: `projects/LoanOps.Vocab/packages/vocab/sql/003_vocab_candidate_definitions.sql` (`ALTER TABLE vocab_candidates ADD COLUMN IF NOT EXISTS definitions JSONB NOT NULL DEFAULT '[]'::jsonb;`).
- `vocab_routes.py` & `ontology_routes.py`: `definitions` is exposed automatically via `model_dump()` and `to_dict()`.
- `apps/web_ui/src/vocab/types.ts` + `RunResultsWorkspace.tsx`: adds `DefinitionContext`, `ContextualDefinition`, and renders a read-only **Definitions** list in the detail panel next to Triage Advisory.

### 1.5 RDF & Future Phases (Phases 2–8, ADR-038)

- **Phase 2:** Sense suggestions within term key (restricted to `suggested_layer == "vocabulary"`), using pgvector embedding distance, context divergence, and evidence overlap; `decide()` sense actions with required rationale; no auto-merge.
- **Phase 3:** `concept_id` / `concept_iri` minted at first approval; colliding labels get `{slug}-{short_concept_id}`; `release.py` emits literal `skos:definition` + resource-valued `skos:definition` nodes with `rdf:value`, `skos:scopeNote`, `prov:wasDerivedFrom`, `loanops:appliesInContext`, and `org:OrganizationalUnit`.
- **Phase 5/6:** `GET /ontology/concepts/resolve?term=&domain=&department=&application=&process=&include_candidates=false`.
- **Phase 7–8:** `context_vocabulary.gold.jsonl`, `semantic_metrics.py` extensions, Studio Senses UI.

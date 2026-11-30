# User Stories — Context-Aware Enterprise Vocabulary & KG

## Personas

- **Data / Domain Steward**: Reviews extracted terms, disambiguates homonyms across departments/apps, approves definitions, and publishes SKOS packs.
- **Enterprise Consumer (Engineer / Ops / Analyst / PM)**: Queries canonical terms with organizational, application, or process context to understand exact meaning.
- **Vocabulary Pipeline Operator**: Runs deterministic or `llm_pass` extraction runs and inspects provenance, context coverage, and triage hints in Vocab Lab.

## Stories

### S1 — Preserve Multiple Contextual Definitions (Phase 1)
**As a** Domain Steward,
**I want** every distinct definition extracted for a term (along with its department, application, process, evidence refs, and extractor provenance) to be preserved on the candidate,
**So that** `"Customer"` in Billing and `"Customer"` in Support do not overwrite each other.

**Acceptance Criteria:**
- **FR-1.1:** Aggregating mentions for the same term key keeps all distinct definitions deduplicated by `definition_id`.
- **FR-1.2:** Each `ContextualDefinition` carries `definition_id`, `text`, `context`, `context_source`, `evidence_refs`, `extraction_method`, `quote_grounded`, and `status` (`unverified` on extraction).
- **FR-1.3:** Scalar `definition` remains populated (primary approved text, or first unverified text) for backward compatibility.

### S2 — Deterministic Context Assignment with Opt-In LLM Fallback (Phase 1)
**As a** Pipeline Operator,
**I want** segments to be tagged with organizational/application/process context from `data/ontology/context_map.yaml` in an observable `vocab.context` stage, with an opt-in LLM fallback that stays `unverified`,
**So that** `make demo` remains deterministic while unmapped sources can still receive advisory context.

**Acceptance Criteria:**
- **FR-2.1:** `vocab.context` runs between `extract.*` and `vocab.aggregate`, emitting counts `mapped`, `llm_inferred`, and `unmapped`.
- **FR-2.2:** LLM fallback is off by default in `CommonRunConfig` and uses `get_chat_provider()`, always marking `context_source="llm_inferred"` and `status="unverified"`.

### S3 — Steward-Only Definition Approval Integrity (Phase 1)
**As a** Governance Owner,
**I want** proposal payloads claiming `definitions[].status == "approved"` to be rejected by `proposal_integrity.py`,
**So that** only human `decide()` events can approve a contextual definition.

### S4 — Sense Disambiguation & Stable Concept IRIs (Phases 2–3)
**As a** Domain Steward,
**I want** sense suggestions on `vocabulary`-triaged terms and collision-safe `concept_id` / `concept_iri` minting on approval,
**So that** distinct senses of the same label can coexist in published SKOS packs without overwriting each other.

### S5 — Contextual Concept Resolution & Studio Senses UI (Phases 5–8)
**As an** Enterprise Consumer / Steward,
**I want** `GET /ontology/concepts/resolve` and a Studio `CandidatePanel` Senses view,
**So that** consumers resolve terms by context and stewards compare definitions side-by-side.

## Non-Functional Requirements
- **NFR-1:** Zero new environment variables (run-level `CommonRunConfig` only).
- **NFR-2:** Zero concrete provider imports outside `packages/common/providers/`.
- **NFR-3:** Backward compatibility for legacy JSONL/proposal records lacking `definitions` or `context`.
- **NFR-4:** `mypy --strict` clean across all modified packages.

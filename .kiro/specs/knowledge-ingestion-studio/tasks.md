# Implementation Plan: Knowledge Ingestion Studio

## Overview

This plan implements the Knowledge Ingestion Studio in code, on top of
existing infrastructure only: four new pipeline catalog entries wrapping
existing extractors, a `pipelines.run` authorization scope closing the
run-start auth gap, a new `packages/eakg/ingest/` module family (sources,
validation, batches, review, diff) persisted through the existing artifact
store KV API, a scope-gated `/ingest/*` FastAPI router, and three new
Knowledge Studio React stages (Ingest, Runs, Diff). Property-based tests
(hypothesis, ≥200 examples) cover the derivation and classification laws;
example, integration, and smoke tests cover the rest. Every subtask names the
files, symbols, routes, or commands it touches and traces to requirement
criteria in `requirements.md`.

## Tasks

- [x] 1. Set up property-based test infrastructure for the ingest feature
  - [x] 1.1 Add `hypothesis` to the dev dependency groups of `projects/LoanOps.Eakg/pyproject.toml` and `projects/LoanOps.Pipelines/pyproject.toml`, then update the uv workspace lockfile (`uv lock`; no runtime dependency changes) — _Requirements: 12.2_
  - [x] 1.2 Create `projects/LoanOps.Eakg/packages/eakg/tests/ingest/conftest.py` registering a shared hypothesis profile (`derandomize=True`, fixed seed, `max_examples=200`, no deadline) and load it from every ingest property-test module — _Requirements: 12.2_

- [x] 2. Register the missing extraction pipelines in the ADR-033 catalog
  - [x] 2.1 In `projects/LoanOps.Pipelines/packages/pipelines/catalog.py`, add async adapters `_run_past_experience_ingest`, `_run_capability_proposals`, `_run_relationship_discovery`, `_run_process_extraction` plus `PipelineSpec` entries `past_experience_ingest`, `capability_proposals`, `relationship_discovery`, `process_extraction`; resolve repositories via `eakg_runtime()` registry and providers only via `get_issue_tracker_provider()`, `get_scm_provider()`, `get_graph_store()`; process loading must call `process_graph.load_processes` keeping `pending_review` status — _Requirements: 3.1_
  - [x] 2.2 Add an optional `issue_keys: list[str] | None = None` parameter to `ingest_past_experience(...)` in `projects/LoanOps.Eakg/packages/eakg/past_experience.py` that restricts ingestion to the requested keys intersected with resolvable issues; absent parameter preserves current ingest-all behavior — _Requirements: 3.3_
  - [x] 2.3 In each new adapter, return `{"status": "failed", "error": ...}` naming the unknown repository id or missing required param instead of proceeding with partial work — _Requirements: 3.4_
  - [x] 2.4 Extend `projects/LoanOps.Pipelines/packages/pipelines/tests/` with example tests asserting: all six pipeline families present in `PIPELINES`; pre-existing specs' `default_params`, `downstream`, and `requires_approved_layers` unchanged; each new entrypoint returns an ok report against fixture/mock providers — _Requirements: 3.1, 3.2_
  - [x] 2.5 Write `projects/LoanOps.Eakg/packages/eakg/tests/ingest/test_past_experience_filter_properties.py` implementing design Property 3: generated key subsets and unknown keys must produce exactly the resolvable∩requested issue set; no-keys case must equal all resolvable issues — _Requirements: 3.3_

- [x] 3. Enforce run-start authorization with the `pipelines.run` scope
  - [x] 3.1 In `projects/LoanOps.AgentApi/apps/agent_api/pipeline_routes.py`, add an `_require_scope`-style helper over the shared `get_api_key_store()` (copy the `ontology_routes` pattern) and apply it to `POST /pipelines/{pipeline_id}/runs` demanding `pipelines.run`; default `triggered_by` to the verified key's label — _Requirements: 4.1, 4.2, 4.3_
  - [x] 3.2 In `projects/LoanOps.AgentApi/apps/agent_api/ontology_routes.py`, append `pipelines.run` to `RegisterKeyRequest.scopes` defaults so `POST /ontology/keys` can mint studio keys — _Requirements: 4.4_
  - [x] 3.3 Add route tests in `projects/LoanOps.AgentApi/apps/agent_api/tests/` covering: no key → 401; key without scope → 403 with scope name in detail; scoped key → 202 with returned `run_id` and ledger `triggered_by` equal to the key label; catalog/runs GET routes remain open — _Requirements: 4.1, 4.2, 4.3, 4.4_

- [x] 4. Build the source registry and provider-backed validation layer
  - [x] 4.1 Create `projects/LoanOps.Eakg/packages/eakg/ingest/__init__.py` and `sources.py` with dataclasses/dicts for source records (`source_id`, `kind`, `reference`, `created_by`, `created_at`, `resolved_target`, `validation`) and functions `create_source`, `list_sources`, `delete_source`, `get_source`, persisting via the artifact store KV (`put_kv`/`get_kv` keys `ingest.sources.index`, `ingest.sources.{id}`) obtained from `get_eakg_artifact_store()` — _Requirements: 1.1, 1.2_
  - [x] 4.2 Implement `validate_source(source)` in `sources.py` dispatching by kind: `jira_issue` → issue-tracker provider lookup, `gitlab_mr` → SCM provider lookup, `gitlab_repo` → registry `get(reference)` plus existence of stored interface, `doc_url` → crawl-manifest/docs resolution to page id or space key; write `{ok, problem, validated_at}` back onto the KV row — _Requirements: 2.1, 2.2, 2.3, 2.4_
  - [x] 4.3 Validate payload shape at creation: accept only `kind`, `reference`, and optional `resolved_target`; reject any extra keys (422) so no free-text PII-bearing fields can be persisted — _Requirements: 1.4_
  - [x] 4.4 Write `projects/LoanOps.Eakg/packages/eakg/tests/ingest/test_sources.py` using `FixtureIssueTrackerProvider`, `FixtureScmProvider`, the registry fixture, and manifest fixtures: ok outcomes per kind, blocking outcomes for unknown key/MR/repo/URL, `validated_at` recorded, extra-field payload rejected — _Requirements: 1.1, 1.2, 1.4, 2.1, 2.2, 2.3, 2.4_

- [x] 5. Build the batch compatibility validation service
  - [x] 5.1 Create `projects/LoanOps.Eakg/packages/eakg/ingest/validate.py` with a module-level `COMPATIBILITY_MATRIX: dict[str, frozenset[str]]` mapping each source kind to its compatible pipeline ids (including existing `code_to_engineering_kg` and `semantic_vocabulary`) and `derive_params(batch, sources)` producing `{repository_ids, issue_keys, page_ids, domain}` from batch sources — _Requirements: 5.1_
  - [x] 5.2 Implement layer gating by reading each selected spec's `requires_approved_layers` from `packages.pipelines.catalog.get_pipeline` and checking approved-layer counts from the semantic state (`packages.eakg.semantic.state`/release rebuild) for the batch domain — _Requirements: 5.2_
  - [x] 5.3 Implement busy gating by querying `list_pipeline_runs(pipeline_id, limit=20)` for statuses in `{queued, running}` — _Requirements: 5.3_
  - [x] 5.4 Implement `build_validation_report(batch)` returning the `ValidationReport` structure from design (sources[], pairs[], layers[], busy[], derived params) and computing `executable` as the conjunction of all gate results — _Requirements: 5.4_
  - [x] 5.5 Write `projects/LoanOps.Eakg/packages/eakg/tests/ingest/test_validate.py` example tests: each compatible and incompatible kind/pipeline pair verdict; taxonomy pipeline blocked without approved vocabulary; busy ledger row blocks its pipeline — _Requirements: 5.1, 5.2, 5.3_
  - [x] 5.6 Write `projects/LoanOps.Eakg/packages/eakg/tests/ingest/test_ingest_validate_properties.py` (design Property 2: executable ⇔ no gate violated, every violation reported) and `test_ingest_matrix_properties.py` (design Property 5: every generated kind/pipeline pair yields exactly one verdict independent of params) — _Requirements: 5.1, 5.4, 11.3_

- [x] 6. Build the ingestion batch lifecycle service
  - [x] 6.1 Create `projects/LoanOps.Eakg/packages/eakg/ingest/batches.py` with `create_batch` (persisting `batch_id`, `domain`, `source_ids`, `pipeline_ids`, `params`, `status="draft"`, `created_by`, timestamps, `active_semantic_version` captured from semantic release `active_version`), `list_batches`, `get_batch`, `update_batch` over KV keys `ingest.batches.index`, `ingest.batches.{id}` — _Requirements: 6.1, 9.4_
  - [x] 6.2 Implement `start_batch_runs(batch_id)`: raise/refuse when the stored `validation_report` is missing or `executable` is false (returning the first blocking reason); otherwise loop selected pipelines calling `packages.pipelines.runner.create_run(pipeline_id, derived_params, triggered_by=actor)` + `dispatch_local(run_id)`, append run ids to `run_ids`, set `status="running"` and `started_at` — _Requirements: 6.2, 6.3_
  - [x] 6.3 Implement `derive_batch_status(batch)` reading `get_pipeline_run(run_id)` rows for all linked ids (all succeeded → `succeeded`; mixed succeeded/partial/failed → `partial`; all failed → `failed`; any active → stays `running`) and `batch_detail(batch_id)` embedding the live run rows — _Requirements: 6.4, 6.5_
  - [x] 6.4 Write `projects/LoanOps.Eakg/packages/eakg/tests/ingest/test_batches.py`: draft persistence fields; refusal for missing/non-executable reports; one ledger run created and dispatched per selected pipeline with ids linked; terminal derivation rows; embedded run fields equal ledger row fields — _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5_
  - [x] 6.5 Write `projects/LoanOps.Eakg/packages/eakg/tests/ingest/test_ingest_batch_status_properties.py` implementing design Property 4 over generated terminal-status multisets (patch `runner`/ledger calls with fakes) — _Requirements: 6.4_

- [x] 7. Build the batch-scoped review aggregation module
  - [x] 7.1 Create `projects/LoanOps.Eakg/packages/eakg/ingest/review.py` with `collect_review_items(batch)` returning rows for EAKG proposals (`store.read_proposals(rid)` filtered to repositories of the batch's repo-derived runs; carry `evidence_refs`, `kind`, `status`, `proposal_id`) and cross-app relationship edges parsed from the enterprise cross-app graph (kind, confidence, review status, relationship IRI) — _Requirements: 8.1, 8.2_
  - [x] 7.2 Extend `collect_review_items` with process rows (steps/transitions with `page_id`/section provenance from `process_graph` proposal/report data) and past-experience rows (RootCause/Learning entries read from the GraphStore past-experience named graph including verified `source_span` and `source_ref`) — _Requirements: 8.1, 8.2_
  - [x] 7.3 Extend `collect_review_items` with semantic candidate reference rows (candidate id, layer, status, evidence pointers) whose decision path is the existing ontology decide route — _Requirements: 8.4_
  - [x] 7.4 Write `projects/LoanOps.Eakg/packages/eakg/tests/ingest/test_review.py`: per-family evidence presence (`source_span` quotes, `evidence_refs`, page provenance); `run_id` tagging from batch run ids; item statuses byte-identical before/after aggregation calls (no mutation) — _Requirements: 8.1, 8.2, 8.5_

- [x] 8. Build the knowledge diff aggregation module
  - [x] 8.1 Create `projects/LoanOps.Eakg/packages/eakg/ingest/diff.py` with `build_batch_diff(batch)` classifying each attributable review item into exactly one bucket: `rejected` when the decision log records a reject for it, else `updated` when its proposal `content_hash` or semantic candidate revision changed versus pre-batch state, else `matched` when unchanged or duplicate-suppressed, else `new` when first introduced by the batch's runs — _Requirements: 9.1, 9.2_
  - [x] 8.2 Implement the semantic-family anchor: read the batch's stored `active_semantic_version` and compare semantic candidate states captured at that version versus current, never against a later publish — _Requirements: 9.4_
  - [x] 8.3 Return the diff payload with entity and relationship sub-totals per knowledge family (`semantic`, `eakg_proposal`, `relationship`, `process`, `past_experience`) and an evidence pointer on every row — _Requirements: 9.3_
  - [x] 8.4 Write `projects/LoanOps.Eakg/packages/eakg/tests/ingest/test_ingest_diff_properties.py` implementing design Property 1 (partition completeness, mutual exclusivity, union equality, sub-total arithmetic) plus example tests per bucket rule — _Requirements: 9.1, 9.2, 9.3_

- [x] 9. Add the `/ingest/*` router and wire it into the Agent API
  - [x] 9.1 Create `projects/LoanOps.AgentApi/apps/agent_api/ingest_routes.py` with `router = APIRouter(prefix="/ingest")` and the routes `GET/POST /sources`, `DELETE /sources/{id}`, `POST /sources/{id}/validate` (open), `GET /pipelines` (catalog rows annotated with `supported_source_kinds` from the compatibility matrix), `GET /repositories`, `POST /repositories` (`ontology.review`); mount `ingest_router` in `main.py` beside the existing routers — _Requirements: 1.1, 1.2, 1.3, 2.1, 2.2, 2.3, 2.4_
  - [x] 9.2 Add batch routes: `POST /batches` (`ontology.review`), `POST /batches/{id}/validate` (open), `POST /batches/{id}/runs` (`pipelines.run`; refuse with HTTP 409 plus blocking reason when the stored report is absent or not executable), `GET /batches`, `GET /batches/{id}` with embedded ledger run rows — _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5_
  - [x] 9.3 Add `GET /batches/{id}/review` (open), `POST /proposals/{proposal_id}/decide` (`ontology.review`, wrapping `packages.eakg.review.decide` with reviewer from key label), `POST /processes/{process_id}/approve` (`ontology.publish`, wrapping `process_graph.set_review_status`), `POST /publish/eakg-catalog` (`ontology.publish`, wrapping `review.publish_approved_catalog`), and `GET /batches/{id}/diff` (open) — _Requirements: 8.3, 9.1, 9.2, 9.3, 10.1, 10.2_
  - [x] 9.4 Write `projects/LoanOps.AgentApi/apps/agent_api/tests/test_ingest_routes.py`: every scope decision path (401/403/success) for each mutating route; source/batch persistence effects in the file artifact store; unvalidated batch start → 409 with reason; catalog publish and process approve call the wrapped publishers (fixture store counts change) — _Requirements: 1.3, 4.2, 6.2, 8.3, 10.1, 10.2_
  - [x] 9.5 In the same test module, add preservation tests: no new `/ingest` route decides or publishes semantic candidates (semantic decide/publish remain only under `/ontology`); catalog publish leaves process review statuses untouched and process approve leaves the catalog unchanged (no cascade); `/pipelines`, `/ontology`, `/vocab` route sets unchanged apart from task 3 scope enforcement — _Requirements: 8.4, 10.3, 10.4, 12.3_
  - [x] 9.6 Add an end-to-end integration test `test_ingest_flow_integration.py` executing batch create → validate (executable) → runs start (patched `dispatch_local`) → review listing → diff payload against the file artifact store and a mock/Fake graph store — _Requirements: 12.1_
  - [x]* 9.7 Add optional query filters `domain`, `status`, and `family` to `GET /ingest/batches` and `GET /ingest/batches/{id}/review` — _Requirements: 6.5_

- [x] 10. Extend the Studio UI foundation (types and API client)
  - [x] 10.1 In `apps/web_ui/src/studio/types.ts`, add exported types `SourceRef`, `SourceValidation`, `ValidationReport`, `IngestionBatch`, `ReviewItem`, `KnowledgeDiff`, `IngestPipelineSummary` (with `supported_source_kinds`) and extend the `StudioStage` union with `"ingest" | "runs" | "diff"` — _Requirements: 11.1_
  - [x] 10.2 In `apps/web_ui/src/studio/api.ts`, add typed fetch helpers `ingestSources`/`ingestAddSource`/`ingestDeleteSource`/`ingestValidateSource`, `ingestPipelines`, `ingestRepositories`, `ingestCreateBatch`, `ingestValidateBatch`, `ingestStartBatchRuns`, `ingestBatches`, `ingestBatchDetail`, `ingestBatchReview`, `ingestBatchDiff`, `ingestDecideProposal`, `ingestApproveProcess`, `ingestPublishCatalog`, and `pipelineRunDetail`, all through the existing `parse`/`authHeaders` helpers without editing them — _Requirements: 7.1, 11.1_
  - [x] 10.3 Run `npm run build` in `apps/web_ui` and fix any type errors introduced by the new types/helpers; no existing helper or stage file changes — _Requirements: 12.3_

- [x] 11. Implement the Ingest, Runs, and Diff stages in the Knowledge Studio
  - [x] 11.1 Create `apps/web_ui/src/studio/stages/IngestStage.tsx` accepting `StudioContext`: source kind `<select>` + reference input + add/remove with inline validation badge, repository picker fed by `ingestRepositories`, pipeline checkbox list fed by `ingestPipelines` with compatibility badges derived from `supported_source_kinds` versus selected source kinds (incompatible pairs visually blocked), domain/param override controls, `Validate batch` button rendering the stored `ValidationReport` blocking reasons, and `Start runs` button wired to `ingestStartBatchRuns` disabled unless `validation_report.executable` — _Requirements: 11.2, 11.3_
  - [x] 11.2 Create `apps/web_ui/src/studio/stages/RunsStage.tsx`: batch selector fed by `ingestBatches`; run table for the selected batch's embedded runs plus `pipelineRuns(20)`; selected-run panel showing status, heartbeat age, duration, error text, report summary, and log-tail lines via `pipelineRunDetail`; `useEffect` polling at a 3-second interval that activates only while any linked run status is `queued`/`running` and clears otherwise — _Requirements: 7.2, 7.3_
  - [x] 11.3 Create `apps/web_ui/src/studio/stages/DiffStage.tsx`: batch selector; Entities/Relationships tabs rendering `ingestBatchReview` and `ingestBatchDiff` rows; expandable evidence blocks (quotes, `source_span`, evidence refs, locators); approve/reject buttons calling `ingestDecideProposal`; semantic-family rows switching the studio stage to the matching existing layer stage instead of deciding locally; publish buttons calling `ingestPublishCatalog`, `ingestApproveProcess`, and the existing `publishDomain` helper, each enabled only when `apiKey` is set — _Requirements: 8.4, 10.3, 11.4_
  - [x] 11.4 In `apps/web_ui/src/studio/KnowledgeStudio.tsx`, prepend `{ id: "ingest" }`, `{ id: "runs" }`, `{ id: "diff" }` entries to `STAGES` and render `<IngestStage/>`, `<RunsStage/>`, `<DiffStage/>` for those ids with the shared `ctx` object; leave every existing stage, checklist, and lock-hint behavior untouched — _Requirements: 11.1, 12.3_
  - [x] 11.5 Run `npm run build` in `apps/web_ui` (typecheck plus production build) and fix any errors in the new stage files — _Requirements: 12.3_

- [x] 12. Final verification, gates, and documentation updates
  - [x] 12.1 Run the backend suites and strict typing: `uv run pytest projects/LoanOps.Pipelines projects/LoanOps.Eakg projects/LoanOps.AgentApi`; `uv run mypy --strict projects/LoanOps.Eakg projects/LoanOps.Pipelines projects/LoanOps.AgentApi`; all five ingest property modules must execute with the configured profile — _Requirements: 12.3_
  - [x] 12.2 Run the structural gates: provider-boundary greps (no concrete provider imports outside `LoanOps.Common` providers, no `os.environ`/`os.getenv` outside `settings.py`, no `provider_contracts` imports outside `LoanOps.Common`), `uv run python scripts/check_project_refs.py`, and a diff of `projects/LoanOps.Common/packages/common/settings.py` proving no new env vars — _Requirements: 12.2_
  - [x] 12.3 Run `graphify update .`; mark this spec's checkboxes in `TASKS.md`, append a dated entry to `logs.md`, and add a Knowledge Ingestion Studio usage note to `CONTEXT.md` — _Requirements: 12.3_
  - [x] 12.4 Execute the local smoke walkthrough with zero AWS credentials using fixture/mock providers: register a fixture Jira ticket source and a registered repository source; create a batch selecting `past_experience_ingest` and `code_to_engineering_kg`; validate (executable); start; observe queued → running → succeeded rows with log tails in the Runs stage; open review rows with quoted `source_span`/`evidence_refs`; open diff buckets; reject one proposal and approve another; call catalog publish; confirm graph/releases stages reflect the change — _Requirements: 7.1, 7.2, 7.3, 8.1, 8.2, 9.1, 10.1, 11.1, 11.2, 11.3, 11.4, 12.1_

## Notes

- Integration checkpoints: after task 6 the backend ingestion core (catalog,
  authz, sources, validation, batches) must be complete with all property and
  example suites green before any route or UI work begins; after task 9 the
  full backend surface must be green and every `/ingest` route smoke-tested
  through `/docs` against local fixtures before UI work begins.
- All shell commands run under Windows PowerShell: chain with `;`, never `&&`;
  use `uv` for Python dependency changes and `npm run build` for the web UI.
- Property-test modules map one-to-one to design Properties 1-5 as assigned
  in tasks 2.5, 5.6, 6.5, and 8.4.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2"] },
    { "id": 1, "tasks": ["2.1", "2.2", "2.3", "3.1", "3.2"] },
    { "id": 2, "tasks": ["2.4", "2.5", "3.3", "4.1"] },
    { "id": 3, "tasks": ["4.2", "4.3"] },
    { "id": 4, "tasks": ["4.4", "5.1"] },
    { "id": 5, "tasks": ["5.2", "5.3", "5.4"] },
    { "id": 6, "tasks": ["5.5", "5.6", "6.1"] },
    { "id": 7, "tasks": ["6.2", "6.3"] },
    { "id": 8, "tasks": ["6.4", "6.5", "7.1", "8.1"] },
    { "id": 9, "tasks": ["7.2", "7.3", "8.2", "8.3"] },
    { "id": 10, "tasks": ["7.4", "8.4", "9.1"] },
    { "id": 11, "tasks": ["9.2", "9.3"] },
    { "id": 12, "tasks": ["9.4", "9.5", "9.6", "10.1", "10.2"] },
    { "id": 13, "tasks": ["9.7", "10.3", "11.1"] },
    { "id": 14, "tasks": ["11.2", "11.3", "11.4"] },
    { "id": 15, "tasks": ["11.5", "12.1", "12.2"] },
    { "id": 16, "tasks": ["12.3", "12.4"] }
  ]
}
```

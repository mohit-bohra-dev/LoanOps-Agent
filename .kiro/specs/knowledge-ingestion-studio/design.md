# Design Document — Knowledge Ingestion Studio

## Overview

The Knowledge Ingestion Studio adds a governed, UI-driven path from external
source references to published Knowledge Graph facts. Everything heavyweight
already exists in the codebase: a declarative pipeline catalog with an
execution ledger (ADR-033), real extraction implementations for engineering,
past-experience, vocabulary, capability, process, and cross-app relationship
knowledge, evidence-bearing review stores, scope-checked governance routes,
and publishers into the semantic packs, EAKG capability catalog, process
graphs, and GraphStore past-experience graphs.

The design therefore adds only a thin orchestration layer:

1. Four new `PipelineSpec` catalog entries wrapping existing extractors.
2. A `packages.eakg.ingest` package: source registry, ingestion-batch store,
   compatibility validator, review aggregator, and diff aggregator, all
   persisted as KV rows in the existing artifact store.
3. A new `/ingest/*` FastAPI router plus an authorization fix on
   `POST /pipelines/{id}/runs` (new `pipelines.run` scope).
4. Three new Knowledge Studio stages (`Ingest`, `Runs`, `Diff`) reusing the
   studio's existing domain/reviewer/API-key context.

### Key Decisions

- **Reuse the pipeline control plane, do not fork it.** Batch execution calls
  `create_run` + `dispatch_local` per selected pipeline; run monitoring reads
  the existing `/pipelines/runs/{id}` contract including its log tail.
- **Artifact-store KV persistence, no new database.** Sources, validation
  outcomes, batches, and diff snapshots are KV rows (`ingest.sources.*`,
  `ingest.batches.*`) in the EAKG artifact store (Postgres backend with file
  mirror), exactly like semantic structured-index and KG page-version rows.
- **Validation blocks execution.** A batch can only be executed through
  `/ingest/batches/{id}/runs` when its most recently stored validation report
  is `executable: true`; the endpoint refuses otherwise.
- **Authorization on the backend.** New mutations require existing scopes
  (`ontology.review` for registration, `ontology.publish` for publish/approve)
  plus one new dedicated scope `pipelines.run` for starting runs; the
  currently unauthenticated `POST /pipelines/{id}/runs` gains this check.
- **Publish is per-target, never cascading.** Semantic domain publish stays on
  the existing `/ontology/domains/{d}/publish` route; the new router only adds
  thin wrappers for EAKG catalog publish and process approve.
- **Review surfaces read existing truth stores.** The review aggregator reads
  the proposal store, GraphStore, and run reports; it never becomes a second
  source of truth. Semantic candidates remain decidable through the existing
  ontology decide route, and the UI deep-links into the existing layer stages.
- **UI placement inside the existing Knowledge Studio** (stages `ingest`,
  `runs`, `diff` prepended to the stage list), reusing `StudioContext`
  (`domain`, `reviewer`, `apiKey`) and the studio's error-formatting helpers.

## Architecture

```mermaid
flowchart TD
  subgraph UI["apps/web_ui/src/studio (Knowledge Studio)"]
    ING["Ingest stage: sources CRUD + validate,\npipeline multi-select + compatibility badges,\nbatch create / validate / start"]
    RUN["Runs stage: batch-linked runs + recent runs,\npoll status/heartbeat/report/error/log tail"]
    DIF["Diff stage: review items with evidence,\ndiff buckets new/updated/matched/rejected,\napprove / reject / publish actions"]
    LAY["Existing layer stages (vocabulary ... releases)\nfor semantic candidate decisions"]
  end

  subgraph API["Agent API :8000"]
    IR["/ingest/* router (new)"]
    PR["/pipelines/* router (existing + auth on run start)"]
    OR["/ontology/* router (existing decide/publish/diff/keys)"]
  end

  subgraph CORE["packages.eakg.ingest (new)"]
    SRC["sources.py: source registry + validation"]
    VAL["validate.py: compatibility matrix + layer/busy gates\n+ executable derivation"]
    BAT["batches.py: batch model + lifecycle + run linkage"]
    REV["review.py: batch-scoped review aggregation"]
    DIFA["diff.py: knowledge diff aggregation"]
  end

  subgraph PLP["packages.pipelines (ADR-033)"]
    CAT["catalog.py: PipelineSpec registry\n(+ past_experience_ingest, capability_proposals,\nrelationship_discovery, process_extraction)"]
    RUNR["runner.py: create_run / dispatch_local / execute_run"]
    LED["Run Ledger (artifact store)"]
  end

  subgraph TRUTH["Existing truth stores"]
    PRP["EAKG proposal store (pending/approved/rejected)"]
    SEM["Semantic candidate store + releases"]
    GDB["GraphStore (process + past-experience graphs)"]
  end

  subgraph PUB["Existing publishers"]
    SP["semantic release publish"]
    CP["review.publish_approved_catalog"]
    PA["process_graph.set_review_status"]
  end

  ING --> IR
  RUN --> PR
  DIF --> IR
  DIF --> OR
  LAY --> OR
  IR --> SRC
  IR --> BAT
  IR --> VAL
  IR --> REV
  IR --> DIFA
  BAT -->|create + dispatch per pipeline| RUNR
  VAL --> CAT
  RUNR --> CAT
  RUNR --> LED
  BAT -->|status derivation| LED
  REV --> PRP
  REV --> SEM
  REV --> GDB
  DIFA --> PRP
  DIFA --> SEM
  DIFA --> LED
  IR -->|catalog publish / process approve| CP
  IR --> PA
  SP --> KG[("Knowledge Graph destinations")]
  CP --> KG
  PA --> KG
```

Data flow for one ingestion cycle: the user adds source references (validated
against providers), selects pipelines (compatibility is computed from the
source kinds and the catalog's declared requirements), creates a batch, runs
batch validation (blocking report), starts the batch (one queued run per
pipeline, ids linked to the batch), monitors runs through polling, reviews the
batch's extracted entities and relationships with evidence, inspects the
knowledge diff, and finally publishes per destination.

## Components and Interfaces

### Backend — pipeline catalog additions (`projects/LoanOps.Pipelines`)

New `PipelineSpec` entries in `catalog.py`, wrapping existing functions with
`_run_*` async adapter functions in the established style:

| pipeline_id | Wraps | Key params | long_running |
|---|---|---|---|
| `past_experience_ingest` | `packages.eakg.past_experience.ingest_past_experience` with providers from `get_issue_tracker_provider()` / `get_scm_provider()` / `get_graph_store()` | `issue_keys: list[str] | None`, `include_open`, `include_unlinked_mrs` | yes |
| `capability_proposals` | `packages.eakg.capability_proposals.propose_for_repo` per repository resolved via `eakg_runtime()` registry | `repository_ids: list[str]` | yes |
| `relationship_discovery` | cross-app rebuild over `packages.eakg.merge` / `join` / `rebuild_cross_app`, producing `pending_review` edges only | `repository_ids: list[str] | None` | yes |
| `process_extraction` | `process_extract.extract_bundle` + `process_graph.write_proposal` + `load_processes` (loads stay `pending_review`) | `page_ids`/`names`, `domain`, `write_graph: true` | yes |

`past_experience.py` gains an optional `issue_keys` filter parameter; with the
parameter absent it ingests every resolvable issue exactly as today. All
entrypoints return a report dict whose `status` maps to ledger
`succeeded/partial/failed` by the existing runner.

### Backend — authorization (`projects/LoanOps.AgentApi`)

- `pipeline_routes.py`: `POST /pipelines/{pipeline_id}/runs` gains an
  `X-API-Key` requirement with the new `pipelines.run` scope, using the same
  shared `ApiKeyStore` helper style as `ontology_routes._require_scope`;
  `triggered_by` resolves to the key label when the body omits it. Catalog,
  run list, and run detail GET routes remain read-open.
- `RegisterKeyRequest` default scopes in `ontology_routes.py` include
  `pipelines.run` so `POST /ontology/keys` can mint studio keys.
- Read routes stay open; every new mutating `/ingest` route enforces scopes as
  listed in the route table below.

### Backend — `packages.eakg.ingest` (new package under `projects/LoanOps.Eakg`)

- `sources.py`: typed source-reference records
  (`kind`, `reference`, `source_id`, `created_by`, `created_at`,
  `validation`), CRUD over artifact-store KV (`ingest.sources.index`,
  `ingest.sources.{id}`), and `validate_source(source)` dispatching by kind to
  the issue-tracker provider, SCM provider, repository registry, or crawl
  manifest/docs resolution. Validation writes
  `{ok: bool, problem: str | null, validated_at}` back onto the row.
- `validate.py`: the closed compatibility matrix
  (`jira_issue`/`gitlab_mr` → `past_experience_ingest`; `gitlab_repo` →
  `code_to_engineering_kg`, `capability_proposals`,
  `relationship_discovery`; `doc_url` → `process_extraction`,
  `semantic_vocabulary`), param derivation from selected sources
  (`repository_ids`, `issue_keys`, page ids, domain), approved-layer gate
  against each spec's `requires_approved_layers` via the semantic state,
  busy-pipeline gate against active ledger rows, and derivation of the single
  boolean `executable` flag from those independent gate results.
- `batches.py`: batch records (`batch_id`, `domain`, `source_ids`,
  `pipeline_ids`, `params`, `status`, `run_ids`, `created_by`, timestamps,
  `validation_report`, `active_semantic_version`) with KV persistence
  (`ingest.batches.index`, `ingest.batches.{id}`), guarded execution that
  creates and dispatches one run per selected pipeline, run-id linkage, and
  terminal status derivation from linked ledger rows.
- `review.py`: batch-scoped aggregation of reviewable items — EAKG proposals
  (`status`, `evidence_refs`, repository scoping), cross-app relationship
  edges (kind, confidence, review status), process steps/transitions
  (page/section provenance), past-experience RootCause/Learning entries
  (verified `source_span`), and semantic candidate references — each row
  tagged with `family` and `run_id` where derivable from batch `run_ids`.
- `diff.py`: bucket classification of attributable items into
  `new | updated | matched | rejected` using proposal `content_hash`
  changes, semantic candidate revisions, duplicate-suppression signals,
  batch-creation anchoring, and the recorded decision log; semantic-family
  comparison anchors at the domain's active release version captured at batch
  creation. Returns per-family entity/relationship sub-totals and per-row
  evidence pointers.

### Backend — route table (`apps/agent_api/ingest_routes.py`, new router mounted in `main.py`)

| Method / path | Scope | Behavior |
|---|---|---|
| `GET /ingest/sources` | open | list sources with last validation outcome |
| `POST /ingest/sources` | `ontology.review` | persist a source reference |
| `DELETE /ingest/sources/{id}` | `ontology.review` | remove a source reference |
| `POST /ingest/sources/{id}/validate` | open | run and store provider-backed validation |
| `GET /ingest/pipelines` | open | catalog rows annotated with supported source kinds |
| `GET /ingest/repositories` | open | repository registry listing |
| `POST /ingest/repositories` | `ontology.review` | register a repository through the existing registry |
| `POST /ingest/batches` | `ontology.review` | create a draft batch |
| `POST /ingest/batches/{id}/validate` | open | compute and store the blocking validation report |
| `POST /ingest/batches/{id}/runs` | `pipelines.run` | refuse unless stored report is executable; else create+dispatch runs and link ids |
| `GET /ingest/batches` / `GET /ingest/batches/{id}` | open | batch list / batch detail embedding live ledger run rows |
| `GET /ingest/batches/{id}/review` | open | review items with evidence, family, run tags |
| `POST /ingest/proposals/{proposal_id}/decide` | `ontology.review` | wrap `packages.eakg.review.decide` |
| `POST /ingest/processes/{process_id}/approve` | `ontology.publish` | wrap `process_graph.set_review_status` |
| `POST /ingest/publish/eakg-catalog` | `ontology.publish` | wrap `review.publish_approved_catalog` |
| `GET /ingest/batches/{id}/diff` | open | knowledge diff buckets with sub-totals and evidence pointers |

Semantic candidate decisions and semantic domain publish deliberately have no
new routes; the UI calls the existing `/ontology/candidates/{id}/decide` and
`/ontology/domains/{d}/publish`.

### Frontend — Studio stages (`apps/web_ui/src/studio`)

- `types.ts`: new types `SourceRef`, `ValidationReport`, `IngestionBatch`,
  `ReviewItem`, `KnowledgeDiff`, `IngestPipelineSummary`; extend `StudioStage`
  with `"ingest" | "runs" | "diff"`.
- `api.ts`: typed helpers for every route above, reusing `API`, `ApiError`,
  `authHeaders`, and `formatApiError` unchanged; no changes to existing
  helpers.
- `stages/IngestStage.tsx`: source kind selector + reference input with inline
  validation status, source list with remove, repository picker, pipeline
  multi-select from `/ingest/pipelines` with compatibility badges computed
  client-side from the same source-kind/pipeline annotations the backend
  exposes, domain/environment/param overrides, `Validate batch` rendering the
  blocking report, `Start runs` disabled unless the stored report is
  executable.
- `stages/RunsStage.tsx`: batch selector, batch-linked runs plus recent
  `/pipelines/runs`, per-run status/heartbeat/duration/error/report summary
  and expandable log tail, polling every ~3 seconds while visible and any
  linked run is queued/running.
- `stages/DiffStage.tsx`: batch selector, Entities/Relationships tabs fed by
  the review and diff endpoints, expandable evidence blocks (quotes,
  `source_span`, evidence refs, locators), approve/reject actions calling the
  decide routes, semantic-family rows deep-linking into the existing layer
  stages, and per-target publish buttons gated by the studio API key.
- `KnowledgeStudio.tsx`: prepend `ingest`, `runs`, `diff` entries to `STAGES`
  and render the three new stage components; all existing stages and
  checklist behavior remain untouched.

## Data Models

Artifact-store KV keys (values are JSON dicts; no schema-breaking migration,
both file and Postgres backends already implement generic KV):

- `ingest.sources.index` → `{"source_ids": [...]}`
- `ingest.sources.{source_id}` →
  `{"source_id", "kind": "jira_issue|gitlab_mr|gitlab_repo|doc_url",
  "reference", "created_by", "created_at", "resolved_target" | null,
  "validation": {"ok": bool, "problem": str | null, "validated_at": iso}}`
- `ingest.batches.index` → `{"batch_ids": [...]}`
- `ingest.batches.{batch_id}` →
  `{"batch_id", "domain", "source_ids": [...], "pipeline_ids": [...],
  "params": {...}, "status": "draft|validated|running|succeeded|partial|failed",
  "run_ids": [...], "created_by", "created_at", "started_at" | null,
  "finished_at" | null, "active_semantic_version" | null,
  "validation_report": ValidationReport | null}`

`ValidationReport` shape (also the `/ingest/batches/{id}/validate` response):

```
{
  "executable": bool,
  "sources": [{"source_id", "kind", "reference", "ok": bool, "problem": str | null}],
  "pairs":     [{"pipeline_id", "source_id", "ok": bool, "reason": str | null}],
  "layers":    [{"pipeline_id", "layer", "ok": bool}],
  "busy":      [{"pipeline_id", "active_run_id"}],
  "params":    {"repository_ids": [...], "issue_keys": [...], "page_ids": [...], "domain": str}
}
```

Run rows, proposals, semantic candidate states, process drafts, and decision
logs keep their existing models; the ingest layer only reads and tags them.
PII policy: source payloads store the reference string only (a ticket key, an
MR identifier, a repository id, or a URL) — no free-text notes, names, or
attachment content.

## Error Handling

- **Authorization**: shared helper raises 401 (missing/invalid key) and 403
  (missing scope) with the scope name in the detail; the UI maps these through
  `formatApiError` so the studio shows the same guidance as ontology stages.
- **Batch execution guards**: unvalidated or non-executable batch start returns
  HTTP 409 with the first blocking reason; missing batch/source ids return 404;
  malformed kind/reference values return 422 before any persistence.
- **Pipeline failures**: unknown repository ids and unresolvable sources fail
  the run with an explanatory `error` string in the ledger row; the Runs stage
  surfaces the stored error plus log tail; batch derivation yields `partial`
  or `failed` accordingly.
- **Busy pipelines**: `PipelineBusyError` from `create_run` maps to 409 exactly
  as in the existing route; the validator also pre-reports busy targets so the
  UI blocks earlier.
- **Aggregation robustness**: review and diff aggregation never raise on
  missing optional fields; items without derivable run linkage are returned
  with `run_id: null` rather than dropped.
- **Provider unavailability**: validation failures from provider errors are
  recorded as blocking problems (`problem` text truncated), never as silent
  successes; extraction pipelines keep their existing fail-fast ledger
  statuses.

## Testing Strategy

Backend tests are pytest suites in the owning projects
(`LoanOps.Pipelines`, `LoanOps.Eakg`, `LoanOps.AgentApi`), using fixture
issue-tracker/SCM providers, mock graph stores, and the file artifact store;
routes are tested through FastAPI's test client with the process-local key
store seeded for scope cases. Frontend changes are verified by
`npm run build` (typecheck + production build) plus the end-to-end smoke
walkthrough below. Gates after implementation: `mypy --strict` on touched
projects, the provider-boundary and env-var greps,
`scripts/check_project_refs.py`, and `graphify update .` (PowerShell-safe
commands; never `&&`).

Smoke walkthrough (local, zero AWS credentials, fixture/mock providers):
register a Jira fixture ticket and a registered repository as sources;
select `past_experience_ingest` and `code_to_engineering_kg`; validate the
batch (executable); start it; watch run rows go queued → running → succeeded
with log tails; open review rows with quoted `source_span` and `evidence_refs`;
open the diff buckets (new/matched populated); reject one proposal and approve
another; publish the EAKG catalog; confirm the Knowledge Graph stages reflect
the change. A vocabulary-plus-past-experience batch exercises the semantic
family path (deep-link decide via existing layer stages, then
`/ontology/domains/{d}/publish`).

Property-based testing fits the derivation and classification laws below; the
remaining acceptance criteria are covered by example, edge-case, integration,
or smoke tests as classified during prework (UI-rendering criteria 7.2/7.3 and
11.1–11.4 are covered by build plus the smoke walkthrough; the structural
constraint 12.2 by the grep gates).

## Correctness Properties

Library: `hypothesis`, added as a dev dependency of `LoanOps.Eakg` and
`LoanOps.Pipelines` via uv; property tests run with at least 200 generated
examples each (configured above the 100-example floor) and fixed seeds for
reproducibility.

### Property 1: Diff buckets partition attributable items

For every generated multiset of attributable review items (each carrying an
arbitrary combination of: newly-introduced-by-batch flag, changed
content-hash/revision versus prior state, duplicate-suppression signal, and a
recorded reject decision), the diff aggregator assigns every item to exactly
one bucket of `{new, updated, matched, rejected}`, the four buckets are
mutually exclusive, and their union equals the full item multiset; sub-totals
per family equal the per-family bucket row counts.
**Validates: Requirements 9.1**
**Validates: Requirements 9.2**

### Property 2: Executable flag equivalence

For every generated combination of independent gate results (any subset of
sources invalid, any subset of source/pipeline pairs incompatible, any subset
of layer gates violated, any subset of target pipelines busy), batch
validation reports `executable: true` if and only if no gate is violated, and
reports every violated gate with an identifiable reason entry.
**Validates: Requirements 5.1**
**Validates: Requirements 5.4**
**Validates: Requirements 6.2**

### Property 3: Past-experience issue filtering set equality

For every generated subset of issue keys drawn from a fixture issue set (plus
generated unknown keys), ingestion with `issue_keys = S` ingests exactly the
issues that are both requested and resolvable by the provider, and ingestion
without the parameter ingests every resolvable issue; unknown keys never
appear among ingested issues nor fail the run.
**Validates: Requirements 3.3**
**Validates: Requirements 3.4**

### Property 4: Batch terminal status derivation

For every generated multiset of terminal run statuses drawn from
`{succeeded, partial, failed}`, batch status equals `succeeded` when all runs
succeeded, `partial` when at least one succeeded or partially succeeded and at
least one failed, and `failed` when all runs failed; non-terminal multisets
never produce a terminal batch status.
**Validates: Requirements 6.4**
**Validates: Requirements 6.5**

### Property 5: Compatibility matrix totality

For every generated pair of source kind and catalogued pipeline id, the
validator returns exactly one verdict (compatible or blocked-with-reason),
and every pipeline declared compatible with a source kind remains compatible
under any parameter values — compatibility depends only on kind and pipeline
id.
**Validates: Requirements 5.1**
**Validates: Requirements 11.3**

Each property maps one-to-one to a property test module
(`test_ingest_diff_properties.py`, `test_ingest_validate_properties.py`,
`test_past_experience_filter_properties.py`,
`test_ingest_batch_status_properties.py`,
`test_ingest_matrix_properties.py`) placed in the corresponding package test
directories; example, integration, and preservation tests for the remaining
criteria live alongside them per the route-table and component breakdown
above.

# Requirements Document

## Introduction

The enterprise EAKG platform already contains extraction pipelines, a pipeline
control plane with an execution ledger, review and governance workflows, and
publish paths into the Knowledge Graph. What is missing is a governed,
user-facing **Knowledge Ingestion Studio**: a place where an internal user adds
source references (Jira tickets, GitLab merge requests/repositories, document
URLs), selects existing extraction pipelines (Engineering Extraction, Past
Experience, Vocabulary, Capability, Process, Relationship Discovery), validates
source and pipeline compatibility, starts and monitors pipeline runs, reviews
extracted entities and proposed relationships with source evidence, inspects a
knowledge diff (new / updated / matched / rejected), and publishes approved
knowledge into the existing Knowledge Graph.

This spec formalizes that feature. It mandates reuse of the existing pipeline
catalog (`PipelineSpec`), execution ledger, artifact store, provider factories,
review workflow, and publishers. It adds only thin orchestration surfaces
(`/ingest/*` routes, a source registry, ingestion batches, a compatibility
validator, and a diff aggregator) plus Knowledge Studio UI stages. No new
databases, graph engines, orchestration frameworks, external capabilities, or
environment variables are introduced. The plan this spec is derived from was
approved interactively, including: studio placement inside the existing
Knowledge Studio (option 1a), persisted sources grouped into reviewable
ingestion batches (option 2a), per-target publish actions surfaced separately
(3a), a dedicated `pipelines.run` API-key scope (1a), polling-based run
monitoring (2a), and validation that blocks execution (3a).

## Glossary

- **Knowledge Ingestion Studio**: the feature described by this spec; the union
  of the Studio UI stages and the Ingestion API surfaces.
- **Studio UI**: the existing Knowledge Studio React application under
  `apps/web_ui/src/studio/`, extended with Ingest, Runs, and Diff stages.
- **Ingestion API**: the new `/ingest/*` FastAPI route group in the Agent API
  backed by the new `packages.eakg.ingest` modules.
- **Source Registry**: the persisted store of source references and their
  validation results, implemented as artifact-store KV rows.
- **Source Reference**: a typed pointer to an external knowledge source; kinds
  are `jira_issue`, `gitlab_mr`, `gitlab_repo`, and `doc_url`.
- **Ingestion Batch**: a reviewable unit grouping selected source references,
  selected pipelines, parameter overrides, and the run identifiers produced by
  executing those pipelines.
- **Pipeline Control Plane**: the existing ADR-033 catalog and runner
  (`packages.pipelines.catalog` / `packages.pipelines.runner`) plus its
  `/pipelines/*` HTTP routes.
- **Extraction Pipelines**: the catalogued pipelines this feature selects
  among: engineering extraction (`code_to_engineering_kg`), past experience
  (`past_experience_ingest`), vocabulary (`semantic_vocabulary` and semantic
  layer pipelines), capability proposals (`capability_proposals`), process
  extraction (`process_extraction`), and relationship discovery
  (`relationship_discovery`).
- **Run Ledger**: the existing pipeline run rows persisted through the EAKG
  artifact store (`put/get/list_pipeline_runs`) with status, heartbeat,
  report, error, and log path.
- **API Key Store**: the existing process-local key store with named scopes;
  this feature adds the `pipelines.run` scope alongside
  `ontology.review` / `ontology.publish` / `ontology.admin`.
- **Review Workflow**: the existing decision surfaces for extracted knowledge:
  semantic candidate decide/publish, EAKG proposal decide and catalog publish,
  and process approve in the GraphStore.
- **Knowledge Diff**: the per-batch aggregation of extracted knowledge into the
  buckets new, updated, matched, and rejected.
- **Knowledge Graph**: the existing graph destinations: semantic domain packs,
  the EAKG capability catalog, process graphs, and past-experience graphs in
  the GraphStore.
- **Evidence**: source grounding attached to extracted items: verbatim quotes,
  verified `source_span` strings, `evidence_refs`, locators, or page/section
  provenance already produced by the extractors.
- **Artifact Store**: the existing EAKG Postgres/file artifact store used for
  KV persistence of sources, batches, and run rows.

## Requirements

### Requirement 1: Source Reference Management

**User Story:** As an internal user, I want to add, list, and remove source
references of the supported kinds so that I can build ingestion batches from
Jira tickets, GitLab merge requests or repositories, and document URLs.

#### Acceptance Criteria

1.1 WHEN a user submits a source reference, THE Ingestion API SHALL persist it
in the Artifact Store with its kind (`jira_issue`, `gitlab_mr`, `gitlab_repo`,
or `doc_url`), its raw reference, a unique source identifier, `created_by`,
and a creation timestamp.

1.2 WHEN a user lists source references, THE Ingestion API SHALL return every
persisted source reference with its kind, reference, identifier, and last
validation outcome when one exists.

1.3 WHEN a user submits a source reference without an API key carrying the
`ontology.review` scope, THE Ingestion API SHALL reject the mutation with HTTP
401 or 403.

1.4 THE Ingestion API SHALL reject source reference payloads that contain
personal data fields beyond the reference itself.

### Requirement 2: Source Validation

**User Story:** As an internal user, I want each source reference validated
against its real backing system before runs start, so that dead references
never reach pipeline execution.

#### Acceptance Criteria

2.1 WHEN validation is requested for a `jira_issue` or `gitlab_mr` source
reference, THE Source Registry SHALL verify its existence through the
configured issue tracker or SCM provider and record an ok or blocking outcome
with a `validated_at` timestamp.

2.2 WHEN validation is requested for a `gitlab_repo` source reference, THE
Source Registry SHALL verify repository registration through the existing
repository registry and record an ok or blocking outcome.

2.3 WHEN validation is requested for a `doc_url` source reference, THE Source
Registry SHALL resolve the URL to a known crawled page or space through the
existing crawl manifest or docs data and record an ok or blocking outcome.

2.4 IF a source reference cannot be resolved by its backing provider, THEN THE
Source Registry SHALL record a blocking problem naming the source kind and
reference.

### Requirement 3: Pipeline Catalog Coverage

**User Story:** As an internal user, I want all six families of extraction
pipelines selectable in the studio, so that one surface drives engineering,
past-experience, vocabulary, capability, process, and relationship discovery
extraction.

#### Acceptance Criteria

3.1 THE Pipeline Control Plane SHALL expose catalog entries that wrap the
existing extractors for past experience (`past_experience_ingest`),
capability proposals (`capability_proposals`), relationship discovery
(`relationship_discovery`), and process extraction (`process_extraction`),
in addition to the already catalogued engineering extraction and vocabulary
pipelines.

3.2 THE Pipeline Control Plane SHALL preserve existing catalog entries and
their parameters, downstream declarations, and approved-layer requirements
unchanged when the new entries are added.

3.3 WHERE a past-experience run receives an `issue_keys` parameter, THE
Pipeline Control Plane SHALL restrict ingestion to the referenced issues and
WHERE that parameter is absent SHALL ingest every resolvable issue.

3.4 WHEN a pipeline entrypoint cannot resolve a required parameter such as an
unknown repository identifier, THE Pipeline Control Plane SHALL fail the run
with an explanatory error rather than partially executing.

### Requirement 4: Run Start Authorization

**User Story:** As a platform owner, I want every pipeline run started through
HTTP to require a scoped API key, so that ingestion cannot be triggered
anonymously.

#### Acceptance Criteria

4.1 WHEN a pipeline run start is requested without an API key, THE Pipeline
Control Plane SHALL respond with HTTP 401.

4.2 WHEN a pipeline run start is requested with an API key lacking the
`pipelines.run` scope, THE Pipeline Control Plane SHALL respond with HTTP 403
naming the missing scope.

4.3 WHEN a pipeline run start is requested with a valid `pipelines.run` key,
THE Pipeline Control Plane SHALL record the key's label as `triggered_by` and
create and dispatch the run as it does today.

4.4 WHEN a run key is minted through the existing key registration endpoint,
THE API Key Store SHALL accept `pipelines.run` as a grantable scope.

### Requirement 5: Compatibility Validation

**User Story:** As an internal user, I want the batch validated against a
source-and-pipeline compatibility matrix before execution, so that I never
start runs that cannot use my sources.

#### Acceptance Criteria

5.1 WHEN batch validation is requested, THE Ingestion API SHALL evaluate
every selected source reference against every selected pipeline entry and
return a per-pair ok or blocked verdict with a reason for each blocked pair.

5.2 WHEN batch validation is requested, THE Ingestion API SHALL reject a
pipeline selection whose declared approved-layer requirements are unmet in the
semantic layer state.

5.3 WHEN batch validation is requested, THE Ingestion API SHALL reject a
pipeline selection that already has an active run in the Run Ledger.

5.4 WHEN batch validation completes, THE Ingestion API SHALL store the report
on the batch and derive an `executable` flag that is true only when every
source validates, every pair is compatible, no layer gate is violated, and no
target pipeline is busy.

### Requirement 6: Ingestion Batch Lifecycle

**User Story:** As an internal user, I want a persisted batch that groups my
sources, pipelines, parameters, and produced runs, so that review and diff are
anchored to one reviewable unit.

#### Acceptance Criteria

6.1 WHEN a user creates a batch, THE Ingestion API SHALL persist it with its
domain, selected source identifiers, selected pipeline identifiers, parameter
overrides, `created_by`, timestamps, and a status of `draft`.

6.2 IF a run start is requested for a batch whose stored validation report is
absent or not executable, THEN THE Ingestion API SHALL refuse execution with
an HTTP 4xx error that identifies the blocking reason.

6.3 WHEN runs are started for an executable batch, THE Ingestion API SHALL
create and dispatch one run per selected pipeline through the existing runner,
link the produced run identifiers to the batch, and set the batch status to
`running`.

6.4 WHEN every run linked to a batch reaches a terminal status, THE Ingestion
API SHALL set the batch status to `succeeded`, `partial`, or `failed` derived
from the linked run statuses.

6.5 WHEN a batch is requested by identifier, THE Ingestion API SHALL return
the batch with its embedded live run rows read from the Run Ledger.

### Requirement 7: Run Monitoring

**User Story:** As an internal user, I want to monitor batch-linked runs with
status, progress, logs, and failures, so that I know what happened without
leaving the studio.

#### Acceptance Criteria

7.1 WHEN a batch detail or run list is requested, THE Ingestion API SHALL
expose each linked run's status, heartbeat timestamp, duration, error text,
report summary, and log tail as already provided by the Run Ledger.

7.2 WHILE any run linked to the visible batch is queued or running, THE
Studio UI SHALL poll run state every few seconds and SHALL stop polling when
all linked runs are terminal.

7.3 IF a run fails, THEN THE Studio UI SHALL surface the run's stored error
text and remaining log tail.

### Requirement 8: Evidence-Backed Review

**User Story:** As a reviewer, I want batch-scoped extracted entities and
proposed relationships listed with their source evidence, so that I can approve
or reject knowledge with the ground truth in front of me.

#### Acceptance Criteria

8.1 WHEN batch review is requested, THE Ingestion API SHALL return extracted
entities and proposed relationships attributable to the batch's linked runs,
each tagged with its originating run identifier and knowledge family.

8.2 WHEN batch review is requested, THE Ingestion API SHALL include each
item's Evidence: verbatim quotes or verified `source_span` strings for
past-experience items, `evidence_refs` for EAKG proposals, locators or
page/section provenance for process and semantic items.

8.3 WHEN a reviewer decides an EAKG proposal or approves a process through the
Ingestion API, THE Ingestion API SHALL require the `ontology.review` or
`ontology.publish` scope respectively and SHALL record the reviewer identity
resolved from the API key.

8.4 WHEN a reviewer decides a semantic-layer candidate, THE Studio UI SHALL
delegate to the existing ontology decide endpoint rather than duplicating that
decision path.

8.5 THE Ingestion API SHALL NOT approve, publish, or auto-decide any extracted
item on the user's behalf.

### Requirement 9: Knowledge Diff

**User Story:** As a reviewer, I want a per-batch knowledge diff showing new,
updated, matched, and rejected entities and relationships, so that I can see
exactly what this ingestion changes before publishing.

#### Acceptance Criteria

9.1 WHEN a batch diff is requested, THE Ingestion API SHALL classify each
attributable knowledge item into exactly one of the buckets new, updated,
matched, or rejected.

9.2 WHEN a batch diff is requested, THE Ingestion API SHALL classify an item
as updated only when an existing identifier's content hash or revision changed,
as matched only when content is unchanged or duplicate-suppressed, as new only
when first introduced by the batch's runs, and as rejected only when a recorded
decision rejects a batch-produced item.

9.3 WHEN a batch diff is requested, THE Ingestion API SHALL return entity and
relationship sub-totals per knowledge family plus evidence pointers for each
row.

9.4 WHEN a batch diff is requested for a domain with semantic releases, THE
Ingestion API SHALL anchor its semantic-family comparison at the domain's
active release version at batch start.

### Requirement 10: Governed Publish

**User Story:** As a reviewer, I want separate publish actions per Knowledge
Graph destination, so that approval and publication stay explicit and scoped.

#### Acceptance Criteria

10.1 WHEN a publish action is requested for the EAKG capability catalog, THE
Ingestion API SHALL require the `ontology.publish` scope and SHALL invoke the
existing approved-catalog publisher.

10.2 WHEN a publish action is requested for a process graph, THE Ingestion API
SHALL require the `ontology.publish` scope and SHALL invoke the existing
process approval path in the GraphStore.

10.3 WHEN a publish action is requested for a semantic domain, THE Studio UI
SHALL invoke the existing semantic domain publish endpoint.

10.4 THE Ingestion API SHALL NOT cascade publication across Knowledge Graph
destinations automatically.

### Requirement 11: Studio UI Integration

**User Story:** As an internal user, I want ingestion as stages inside the
existing Knowledge Studio, so that I follow one governed flow from source to
published knowledge.

#### Acceptance Criteria

11.1 THE Studio UI SHALL present Ingest, Runs, and Diff stages inside the
existing Knowledge Studio navigation, reusing its domain selector, reviewer
identity, and API key input.

11.2 WHILE the stored batch validation is not executable, THE Studio UI SHALL
disable batch execution and SHALL show the blocking validation reasons.

11.3 WHEN a user selects pipelines in the Ingest stage, THE Studio UI SHALL
mark source-and-pipeline pairs that the compatibility validation blocks and
SHALL prevent their inclusion in an executable batch.

11.4 WHEN a batch's runs complete, THE Studio UI SHALL present its review
items with expandable Evidence and its diff buckets, each with approve,
reject, or publish actions gated by the studio API key.

### Requirement 12: Local-First Operation

**User Story:** As a developer, I want the entire ingestion flow to run
locally on fixture and mock providers, so that no AWS credentials are needed
to develop or demo the feature.

#### Acceptance Criteria

12.1 THE Knowledge Ingestion Studio SHALL operate end to end with fixture
issue tracker, mock SCM, file-backed artifact store, and mock graph store
providers selected through existing settings.

12.2 THE Knowledge Ingestion Studio SHALL NOT introduce new environment
variables, databases, graph engines, orchestration frameworks, or external
capability providers.

12.3 THE Knowledge Ingestion Studio SHALL preserve all existing studio,
pipeline, ontology, and vocab surfaces and their behaviors unchanged.

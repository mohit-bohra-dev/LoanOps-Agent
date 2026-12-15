# Requirements Document

## Introduction

Enterprise engineering teams accumulate durable knowledge inside AI coding sessions (Cursor agent conversations): which Jira issue was investigated, which APIs and source files were touched, which merge request fixed the problem, and which lesson was learned. Today that knowledge evaporates when the session closes, because the enterprise capability knowledge graph (EAKG) and the past-experience graph only ingest Jira issues, merge requests, and pre-existing learning nodes — never the agent session itself.

This feature adds an approval-gated **Conversation-to-Knowledge workflow**. A past Cursor agent conversation becomes a first-class `past:ConversationSession` entity in the graph, linked to existing organisational resources (Jira issues, merge requests, source code units, API operations, documentation, capabilities) through typed `past:SessionLink` edges. Extracted learnings hang off the session. Read-only MCP tools let any internal agent search past learnings and reverse-query which sessions touched a given resource. A developer confirms a capture, a steward approves it, and only approved learnings become visible to MCP consumers. No new infrastructure is introduced: the same GraphStore, EAKG artifact store, MCP server, FastAPI backend, and Studio UI are reused.

Scope boundaries:

- No second knowledge graph, MCP server, vector store, database, or orchestration framework.
- No new `loanops:` classes for Commit, File, or Jira items; `past:` owns Issue, MergeRequest, Session; `loanops:` owns CodeUnit, APIOperation, Documentation, Evidence.
- The chat-memory `ConversationSession` in `session_store` is a different concept; the Python model for the graph session is named `CursorSession` to avoid the clash.
- LLM prose is never accepted as verified evidence; steward approval gates all published visibility.

## Glossary

- **Conversation Session**: A `past:ConversationSession` graph entity representing one completed agent conversation from Cursor. Not the runtime chat `session_store.ConversationSession`.
- **CursorSession**: The Python model (`packages.eakg.learnings`) representing a Conversation Session, its metadata, and its Resource Links.
- **Resource Link**: A `past:SessionLink` graph edge node connecting one Conversation Session to exactly one organisational resource, carrying a Relationship Type, evidence reference, and sequence order.
- **Relationship Type**: One of `referenced`, `used`, `modified`, `produced`, `validated_by`, `related_to`, describing how a session engaged a resource. A mention alone is always `referenced`, never a stronger type.
- **Resource Type**: The kind of resource a Resource Link points at: `jira`, `merge_request`, `commit`, `source_file`, `api`, `doc`, `adr`, `capability`, `test`.
- **Conversation Learning**: A `past:ConversationLearning` graph entity (subclass of `past:Learning`) holding the problem, root cause, and solution knowledge extracted from one Conversation Session.
- **Learning Record**: The Python model (`LearningRecord`) representing a submitted Conversation Learning together with its session context and derived references.
- **Learnings Graph**: The GraphStore named graph `learnings` that holds all session, Resource Link, and Conversation Learning triples. It is isolated from the `past-experience` named graph and never replaced by past-experience ingestion.
- **GraphStore**: The SPARQL-backed graph storage provider (`get_graph_store()`, ADR-026) used by both the past-experience graph and the Learnings Graph.
- **Steward**: A human reviewer, distinct from the developer who submitted a learning, who approves or rejects pending Conversation Learnings and Conversation Sessions.
- **Developer**: The internal user whose Cursor conversation was captured and who must explicitly confirm a submission before it is stored.
- **Verified Evidence**: A quoted source span of at least 8 characters that appears verbatim in a referenced source, or a structural fact derivable from code, git, or tool-call data. LLM prose is never Verified Evidence.
- **Unverified Claim**: An extracted statement lacking Verified Evidence; it is retained in an `unverified_claims` collection and never marked verified.
- **Learning API**: The FastAPI surface (`/learnings/*`, `/sessions/*`) in the Agent API application that accepts captures, serves queries, and applies decisions.
- **MCP Server**: The existing Streamable HTTP MCP server exposing read-only LoanOps tools, including the new learning and session search tools.
- **Studio**: The Knowledge Studio React UI in `apps/web_ui`, extended with a Learnings stage containing a Session Timeline panel.
- **Session Timeline**: The ordered display of a Conversation Session's Resource Links and extracted Conversation Learnings, ordered by link sequence.
- **Capture Hook**: The Cursor-side hook and capture script that observes session start, prompts, tool calls, and diffs, and assembles a CursorSession payload.
- **Capture Skill**: The Cursor skill (`cursor-learning-workflow`) providing `collect` and `submit` capture commands plus `/learn*` slash commands.
- **Artifact Store**: The existing `EakgArtifactStore` (file or Postgres backend) providing proposal, decision, and key-value persistence for the Learnings API.
- **Governance**: The existing semantic governance module (`packages.eakg.semantic.governance`) that records learning decisions and enforces reviewer identity rules.
- **SHACL Validation**: Shape-constraint validation over RDF payloads, applied at learning approval time using `learnings.shapes.ttl`.
- **Ontology Module**: The capability KG ontology module (`packages.capability_kg.ontology`) that loads and serves RDF vocabulary files such as `past.ttl`.

## Requirements

### Requirement 1 — Session vocabulary and shapes

**User Story**

As a knowledge-graph engineer, I want the Conversation Session, Resource Link, and Conversation Learning vocabulary declared as RDF schema and SHACL shapes, so that sessions, typed links, and learnings are first-class, validated graph citizens that reuse existing resource classes.

#### Acceptance Criteria

1.1 THE Ontology Module SHALL declare `past:ConversationSession`, `past:SessionLink`, and `past:ConversationLearning` (as a subclass of `past:Learning`) in `past.ttl` together with their predicates (`sessionId`, `source`, `developer`, `repositoryId`, `branch`, `startedAt`, `endedAt`, `transcriptRef`, `sessionStatus`, `linksSession`, `linksResource`, `relationshipType`, `evidenceRef`, `sequence`, `observedAt`, `webUrl`, `resourceKey`, `resourceLabel`, `extractedFrom`, `kind`, `title`, `problem`, `solution`, `failedApproach`, `evidenceStatus`), and mirror predicates (`past:referenced`, `past:used`, `past:modified`, `past:produced`, `past:validatedBy`, `past:relatedTo`) on the Conversation Session.

1.2 THE Ontology Module SHALL declare in `past.ttl` the existing past-experience classes and predicates already emitted by `past_experience.py` (`past:Issue`, `past:MergeRequest`, `past:RootCause`, `past:Learning`, `issueKey`, `fixedBy`, `affects`, `causedBy`, `sourceRef`, `sourceSpan`, `reviewState`), without changing their IRIs.

1.3 THE Ontology Module SHALL introduce no new Commit, File, Issue, or Jira class under either the `past:` or `loanops:` namespaces, and SHALL represent commit links by reusing `loanops:Evidence` together with a commit SHA and web URL.

1.4 THE Ontology Module SHALL load and bind `past.ttl` and `shapes/learnings.shapes.ttl` from the capability KG package so that vocabulary constants in `ontology.py` expose the new session classes and predicates to Python callers.

1.5 THE SHACL Validation shapes SHALL require each Conversation Session to have a `sessionId` and a `sessionStatus`, and to carry a `repositoryId` whenever one is known.

1.6 THE SHACL Validation shapes SHALL require each Resource Link to have exactly one target resource (`linksResource`) and one Relationship Type drawn from the allowed set.

1.7 THE SHACL Validation shapes SHALL require an approved Conversation Learning to have a `title`, a `kind`, a `reviewState`, an `extractedFrom` link to a Conversation Session, and at least one Verified Evidence reference, and SHALL reject any `sourceSpan` shorter than 8 characters when present.

### Requirement 2 — Session models and graph persistence

**User Story**

As a platform engineer, I want typed Python models and deterministic RDF emission for captured sessions, so that every session, Resource Link, and Conversation Learning is stored once, idempotently, in an isolated Learnings Graph that joins existing resource IRIs.

#### Acceptance Criteria

2.1 THE Learnings module (`packages.eakg.learnings`) SHALL define `CursorSession`, `SessionResourceLink`, `ExternalLink`, and `LearningRecord` models with the field shapes used by the capture, API, and MCP surfaces, and SHALL name the session model `CursorSession` so it never collides with the chat-session-store `ConversationSession` type.

2.2 THE Learnings module SHALL restrict every Resource Link `relationship_type` to the closed set of Relationship Types and every link `resource_type` to the closed set of Resource Types.

2.3 WHEN a captured session is persisted, THEN the Learnings module SHALL emit RDF into the Learnings Graph named graph `learnings` containing the Conversation Session node, one Resource Link node per Resource Link (ordered by `sequence`), and the Relationship Type mirror predicates on the session, and SHALL leave the `past-experience` named graph untouched.

2.4 WHEN a Resource Link targets a Jira issue or merge request, THEN the Learnings module SHALL reference the existing `past:Issue` or `past:MergeRequest` IRIs (`{PAST_NS}issue/{slug}`, `{PAST_NS}mr/{slug}`) instead of minting duplicate nodes.

2.5 WHEN a Resource Link targets a source file that matches an onboarded code unit, THEN the Learnings module SHALL reference the existing `loanops:CodeUnit` IRI; WHEN no onboarded code unit matches, THEN the module SHALL mint an `loanops:Evidence` stub node carrying the file path.

2.6 WHEN a Resource Link targets an API that is onboarded in the capability graph, THEN the Learnings module SHALL reference the existing `loanops:APIOperation`, `loanops:API`, or `loanops:ApiSurface` IRI; WHEN the API has never been onboarded, THEN the module SHALL mint a stub API operation node.

2.7 WHEN a Resource Link targets documentation, an ADR, or a capability, THEN the Learnings module SHALL reference the existing `loanops:Documentation` node, the existing ADR documentation node, or the onboarded `loanops:Capability` node respectively, minting stub nodes only when no existing node resolves.

2.8 WHEN a Conversation Learning is persisted, THEN the Learnings module SHALL attach it to its Conversation Session with `past:extractedFrom`, and WHEN the learning kind is `fix` and a merge-request Resource Link has Relationship Type `produced` or `modified`, THEN the module SHALL additionally emit `past:fixedBy` from the learning to that merge request node.

2.9 WHEN the same session is submitted twice, THEN the Learnings module SHALL upsert by session identifier: existing Resource Links are merged, new links are appended with fresh sequence numbers, and no duplicate Conversation Learning is created.

2.10 WHEN a learning hash matches the idempotency key of an already stored learning, THEN the Learnings module SHALL skip creating a duplicate learning and SHALL report the existing learning identifier.

2.11 WHEN any captured text is persisted, THEN the Learnings module SHALL scrub personally identifiable information and secrets from the payload before writing it to the Learnings Graph or the Artifact Store.

### Requirement 3 — Session and learning queries

**User Story**

As an internal engineer, I want to search approved learnings and reverse-query sessions by resource, so that I can find prior work relevant to my current task.

#### Acceptance Criteria

3.1 WHEN `search_learnings` is executed with a query, THEN the Learnings module SHALL return only Conversation Learnings whose review state is approved, and SHALL include each learning's `references[]` projection and originating session identifier.

3.2 WHEN `search_sessions` is executed with a resource key, resource IRI, or free-text query, THEN the Learnings module SHALL return every Conversation Session linked to that resource via Resource Links, each result carrying the session identifier, status, developer, repository, branch, and the Relationship Types observed for that resource.

3.3 WHEN `search_sessions` is filtered by a Relationship Type, THEN the Learnings module SHALL return only sessions whose Resource Link to the matching resource carries that Relationship Type.

3.4 WHEN `get_session_timeline` is executed for a session identifier, THEN the Learnings module SHALL return the Conversation Session summary, its Resource Links ordered by ascending `sequence`, and its extracted Conversation Learnings with evidence statuses.

3.5 WHEN `find_similar_issues` is executed, THEN the past-experience query SHALL additionally merge approved Conversation Learnings of kind `fix` into its ranked results with `entry_type="learning"`, without removing or re-ranking existing issue and merge-request entries.

3.6 WHEN the Learnings Graph is empty, THEN every learning and session query SHALL return an empty result set rather than an error.

### Requirement 4 — Read-only MCP tools

**User Story**

As an agent consumer on the MCP boundary, I want learning and session search exposed as read-only MCP tools, so that any internal agent can ground answers in prior approved sessions without gaining write access.

#### Acceptance Criteria

4.1 THE MCP Server SHALL expose `search_learnings`, `search_sessions`, and `get_session_timeline` as read-only annotated tools routed through the existing tools client and scope allow-lists (`eakg.read`).

4.2 THE Tools layer (`EAKG_TOOL_NAMES`, `_READ_ONLY_TOOLS`, ModularToolsClient dispatch) SHALL register the three new tools so that role-scoped clients list and dispatch them like existing EAKG read tools.

4.3 WHEN an MCP learning or session tool returns results, THEN each referenced resource SHALL include a clickable `resource_url` and its Relationship Type when known.

4.4 WHEN an unauthenticated or under-scoped caller invokes any of the three tools, THEN the MCP Server SHALL reject the call before dispatch, consistent with existing tool authorization.

4.5 WHEN a learning is not approved, THEN the MCP learning and session tools SHALL omit it from results.

### Requirement 5 — Capture inference and evidence validation

**User Story**

As the developer whose session is being captured, I want link typing and evidence validation to be automatic but conservative, so that the stored graph claims only what the transcript, tool calls, and git data actually show.

#### Acceptance Criteria

5.1 WHEN a resource is only mentioned in a prompt, transcript, commit message, or URL, THEN the capture inference (`infer_session_links`) SHALL type the Resource Link as `referenced` and SHALL NOT promote it to a stronger Relationship Type without corroborating evidence.

5.2 WHEN a tool call reads, opens, or searches a file path, THEN the capture inference SHALL type the resulting Resource Link as `used` and SHALL attach the tool-call reference as the evidence reference.

5.3 WHEN a git diff, file write, or patch application targets a file, THEN the capture inference SHALL type the Resource Link as `modified`.

5.4 WHEN the session creates a commit, merge request, or new test file, THEN the capture inference SHALL type the Resource Link as `produced`.

5.5 WHEN the session runs a test, eval, or verification tool, THEN the capture inference SHALL type the verified target Resource Link as `validated_by`.

5.6 WHEN a steward or a later `/learn` command attaches a resource without observational evidence, THEN the Learnings module SHALL type that Resource Link as `related_to`.

5.7 WHEN a learning is extracted, THEN the extraction SHALL obtain its structured fields from the chat provider in JSON mode, and WHEN the chat provider fails, THEN the extraction SHALL use only the developer-supplied draft without inventing quotes or fields.

5.8 WHEN a claimed quoted span is shorter than 8 characters or does not appear verbatim in its referenced source, THEN the evidence validation (`validate_evidence`) SHALL classify the claim as an Unverified Claim and SHALL never mark it verified.

5.9 WHEN a Resource Link's resource IRI or URL cannot be resolved from the issue tracker, SCM provider, or onboarded graph, THEN the resolution step SHALL persist the link with an empty IRI or URL plus a non-fatal resolution note rather than dropping or failing the capture.

5.10 WHEN a proposed learning duplicates an existing learning or a past-experience issue precedent, THEN the duplicate detection SHALL flag the candidate and SHALL never auto-merge it.

### Requirement 6 — Learning API

**User Story**

As a developer or steward using the Agent API, I want endpoints to preview, submit, list, and decide learnings and sessions, so that captured knowledge enters the graph only through a confirmed, reviewed, auditable path.

#### Acceptance Criteria

6.1 THE Learning API SHALL provide `POST /learnings/extract` returning a preview containing validated links, inferred Relationship Types, resolved resource references, and duplicate flags, without persisting anything.

6.2 THE Learning API SHALL provide `POST /learnings/submissions` that requires `developer_confirmed=true`, persists the session upsert, its Resource Links, and the learning proposal with `pending_review` review state, is idempotent for repeated identical submissions, and emits an audit event.

6.3 WHEN `POST /learnings/submissions` is called without `developer_confirmed=true`, THEN the Learning API SHALL reject the request with a client error and SHALL persist nothing.

6.4 THE Learning API SHALL provide `GET /learnings` and `GET /learnings/{id}` returning each learning with its session summary, `resources[]`, and derived `references[]`.

6.5 THE Learning API SHALL provide `GET /sessions`, `GET /sessions/{id}`, and `GET /sessions/{id}/timeline` returning session listings, session detail, and the ordered Session Timeline payload used by the Studio.

6.6 WHEN a steward approves or rejects a learning via `POST /learnings/{id}/decide`, THEN the Learning API SHALL apply governance decision recording, SHALL run SHACL Validation over the approved learning triples, and SHALL flip the review state of both the Conversation Learning and its Conversation Session consistently.

6.7 WHEN SHACL Validation fails on approval, THEN the Learning API SHALL reject the decision with the validation report and SHALL leave the learning in `pending_review`.

6.8 WHEN the approver identity equals the submitting developer identity, THEN Governance SHALL reject the approval as self-approval.

6.9 THE Learning API SHALL authenticate callers with an `X-API-Key` header whose hashed value is persisted in the Artifact Store key-value space with an in-memory cache, and WHEN the backing store fails, THEN the API SHALL fall back to in-memory verification and SHALL emit an audit warning.

6.10 WHEN a learning is not approved, THEN the Learning API list and detail endpoints SHALL mark it `pending_review` or `rejected` accordingly and the MCP-visible approved set SHALL exclude it.

### Requirement 7 — Studio Learnings stage

**User Story**

As a knowledge steward using the Studio UI, I want a learnings stage with resource rows, evidence badges, and a Session Timeline, so that I can review and decide captured learnings without using curl.

#### Acceptance Criteria

7.1 THE Studio SHALL include a `learnings` stage in its stage list and navigation wiring (types, api client, KnowledgeStudio shell).

7.2 THE Learnings stage SHALL list submitted Conversation Learnings with their session context, review state, and steward Approve and Reject actions.

7.3 THE Learnings stage SHALL render each Resource Link row with its resource label, clickable resource URL when present, and a Relationship Type chip distinguishing `referenced`, `used`, `modified`, `produced`, `validated_by`, and `related_to`.

7.4 THE Learnings stage SHALL render Verified Evidence and Unverified Claim badges per learning based on the learning's evidence status.

7.5 WHEN a learning's session timeline is opened, THEN the Learnings stage SHALL display the Conversation Session title and branch followed by its Resource Links in sequence order and its extracted Conversation Learnings, and SHALL display a verification-pending notice while the learning is not approved.

7.6 WHEN the Studio stage list or API client changes, THEN the web UI typecheck SHALL pass with the new stage and payload types.

### Requirement 8 — Cursor capture hooks, skill, and commands

**User Story**

As a Cursor user, I want session capture, slash commands, and explicit-resource flags, so that submitting a learning is one command and never loses context the agent observed.

#### Acceptance Criteria

8.1 THE Capture Hook SHALL run on session start and write a session-state file under `.cursor/state/sessions/` keyed by the conversation identifier, exporting the session identifier and transcript path in the environment on a best-effort, fail-open basis.

8.2 THE Capture Hook SHALL run before each prompt submission to refresh repository, branch, and HEAD state and to append newly mentioned issue keys and merge requests as `referenced` links.

8.3 THE Capture Hook SHALL run after each agent response and at session stop to update session status and to harvest tool-call file paths as `used` links and observed diffs as `modified` links.

8.4 WHEN any Capture Hook step fails, THEN the hook SHALL degrade gracefully without failing the Cursor conversation (`failClosed: false`).

8.5 THE Capture Skill `collect` command SHALL assemble a CursorSession with its Resource Links using the capture inference rules, SHALL accept `--jira`, `--mr`, `--commit`, `--doc`, `--file`, and `--api` resource flags together with a `--rel` Relationship Type flag defaulting to `referenced`, SHALL tolerate a missing transcript, and SHALL redact secrets from the payload.

8.6 WHEN `--rel` is given a value outside the Relationship Type set, THEN the Capture Skill SHALL reject the invocation with a usage error before any payload is built.

8.7 THE Capture Skill `submit` command SHALL POST the assembled session and learning to `POST /learnings/submissions` with `developer_confirmed=true` only after an explicit developer confirmation prompt.

8.8 THE `/learn-search` command SHALL invoke the MCP learning and session search tools plus `find_similar_issues` and SHALL display Relationship Types and resource URLs from the results.

8.9 THE `/learn` command SHALL run collect, extraction preview, duplicate check, and timeline preview, and SHALL submit only after the developer confirms.

8.10 THE `/learn-fix` and `/learn-decision` commands SHALL submit specialized learning captures where the fix variant prefers merge-request Resource Links typed `produced` or `modified` and emits `past:fixedBy` on the primary merge request.

8.11 THE repository ignore configuration SHALL exclude `.cursor/state/` from version control.

### Requirement 9 — Tests, quality gates, and documentation

**User Story**

As the platform owner, I want the workflow covered by tests, gates, and documentation, so that the new session hub cannot regress the existing provider, scope, and eval invariants.

#### Acceptance Criteria

9.1 THE test suite SHALL cover vocabulary and SHACL shape validity, session-to-Issue/MergeRequest/CodeUnit graph joins, Relationship Type conservation (mention stays `referenced`), Session Timeline ordering, the quoted-span evidence gate, idempotent session merge, Learnings Graph isolation from `past-experience`, MCP approved-only visibility, reverse `search_sessions`, capture flags including `--rel`, and the API decision path including SHACL blocking and no-self-approval.

9.2 WHEN the full project gates run (`scripts/check_project_refs.py`, provider boundary contract tests, pytest, ruff, mypy --strict, and the web UI typecheck), THEN they SHALL pass with the new modules included.

9.3 WHEN source files change, THEN the knowledge-graph refresh (`graphify update .`) SHALL be run so the workspace graph includes the new modules.

9.4 THE documentation SHALL add `docs/CURSOR_LEARNING_WORKFLOW.md` describing capture, submission, review, and query flows, and ADR-040 recording the session-hub, typed Resource Link, resource-reuse, and no-auto-publish decisions.

9.5 THE project tracking files (TASKS.md, logs.md, CONTEXT.md) SHALL be updated to record the delivered workflow, without altering any eval threshold.

9.6 THE implementation SHALL introduce no new backend environment variable, no concrete provider import outside `packages/common/providers/`, and no direct `os.environ` or `os.getenv` access outside `packages/common/settings.py`.

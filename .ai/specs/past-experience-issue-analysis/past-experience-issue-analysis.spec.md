# Technical Specification: past-experience-issue-analysis

**Related User Stories**: [past-experience-issue-analysis.story.md](./past-experience-issue-analysis.story.md)  
**Created**: 2026-12-04  
**Status**: Accepted (amended 2026-12-22 by ADR-041 Link Discovery)  

> **ADR-041 Amendment (2026-12-22):** Replaces the sole title/description `fixedBy` join rule with:
> - `packages/eakg/link_discovery/` (`LinkDiscoveryService`, deterministic strategies, source-class independence scoring, sticky decision precedence).
> - Two-graph write model: `past-experience` (batch ingest, no `fixedBy`) + `past-experience-links` (upsert-only `past:IssueMrLink` + confirmed `past:fixedBy`).
> - Composite MR identity `{project_id}!{iid}` (`past:mr/{project_id}-{iid}`).
> - Provider extensions: `issue_tracker.get_remote_links`, `scm.{find_merge_requests_by_branch_key,search_commits_for_issue,get_related_issues_for_mr}`, `MergeRequestRecord.{project_id,iid,source_branch,commit_messages}`.
> - Studio manual confirm/reject (`POST /ingest/links`, `POST /ingest/links/{id}/decide`) and secret-gated GitLab webhook (`POST /webhooks/gitlab/merge-request`).
> - New settings: `PAST_EXPERIENCE__JIRA_PROJECT_TO_GITLAB`, `SCM__WEBHOOK_SECRET`.

---

## Overview

This document describes the **technical approach** for implementing the feature defined in [past-experience-issue-analysis.story.md](./past-experience-issue-analysis.story.md).

**Purpose**: Define HOW we will build read-only past-experience issue analysis across `provider_contracts`, `LoanOps.Common`, `LoanOps.Eakg`, `LoanOps.McpServer`, and `LoanOps.Eval`, using synthetic fixtures and zero external credentials.

**Audience**: Software architects, senior developers, technical leads.

---

## Architecture

### High-Level Architecture

The system adds two read-only external capability contracts (`issue_tracker` and `scm`) in `provider_contracts` and re-exports them through `LoanOps.Common`. A domain module in `LoanOps.Eakg` (`packages/eakg/past_experience.py`) ingests resolved issues and linked merge requests into `GraphStore` (`get_graph_store()`) reusing existing EAKG application/capability IRIs, extracts `RootCause` and `Learning` nodes via `get_chat_provider()` guarded by a verbatim quoted-source check, and serves ranked precedent queries through `find_similar_issues` on `LoanOps.McpServer`.

```
+-----------------------------------------------------------------------------+
| LoanOps.McpServer (server.py + policy.py)                                   |
|  - @mcp.tool find_similar_issues (annotations=_READ_ONLY)                   |
|  - _READ_ONLY_TOOLS + EAKG_TOOL_NAMES (scope: eakg.read)                    |
+--------------------------------------+--------------------------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
| LoanOps.Eakg (packages/eakg/past_experience.py)                             |
|  1. Map query/issue_key -> EAKG capabilities (search_capabilities / EAKG)   |
|  2. Query GraphStore named graph (past-experience) for resolved Issues      |
|  3. Join fixedBy -> MergeRequest, causedBy -> RootCause, derivedFrom ->     |
|     Learning, affects -> EAKG Capability IRI                                |
|  4. Rank + compute "what differs" + confidence + citations; or abstain      |
+-------------------+----------------------------------+----------------------+
                    |                                  |
                    v                                  v
+-----------------------------------+  +--------------------------------------+
| LoanOps.Common Providers          |  | Ingestion & Extraction Pipeline      |
|  - get_issue_tracker_provider()   |  |  - Deterministic fixedBy / affects   |
|  - get_scm_provider()             |  |  - LLM RootCause/Learning +          |
|  - get_graph_store()              |  |    verbatim sourceSpan gate          |
|  - get_chat_provider()            |  +--------------------------------------+
+-------------------+---------------+
                    |
                    v
+-----------------------------------+
| provider_contracts                |
|  - issue_tracker (ABC/Fixture/Mock|
|  - scm (ABC/Fixture/Mock)         |
+-----------------------------------+
```

### Component Design

#### 1. `provider_contracts.issue_tracker` & `provider_contracts.scm`

**Purpose**: Provide vendor-neutral, strictly read-only async contracts for querying resolved issues and linked merge requests.

**Responsibilities**:
- Define `AbstractIssueTrackerProvider` (`search_resolved_issues`, `get_issue`) and `AbstractScmProvider` (`find_merge_requests_for_issue`, `get_merge_request`, `get_changed_files`).
- Provide `FixtureIssueTrackerProvider` and `FixtureScmProvider` reading JSON fixtures from configurable directories (`data/fixtures/jira`, `data/fixtures/gitlab`).
- Provide `MockIssueTrackerProvider` and `MockScmProvider` for deterministic unit/contract tests.

**Dependencies**: Standard library (`abc`, `dataclasses`, `json`, `pathlib`, `typing`). No external vendor SDKs in v1.

#### 2. `LoanOps.Common` Provider Re-exports, Settings, & Scopes

**Purpose**: Enforce the LoanOps + `provider_contracts` lockstep boundary (ADR-031/provider-contracts-lockstep).

**Responsibilities**:
- Re-export `issue_tracker` and `scm` types in `packages/common/providers/issue_tracker.py` and `packages/common/providers/scm.py`.
- Add `IssueTrackerConfig` (`backend: Literal["fixtures", "mock"] = "fixtures"`, `fixtures_dir: str = "data/fixtures/jira"`) and `ScmConfig` (`backend: Literal["fixtures", "mock"] = "fixtures"`, `fixtures_dir: str = "data/fixtures/gitlab"`) to `Settings`.
- Add `get_issue_tracker_provider()` (17th `get_*`) and `get_scm_provider()` (18th `get_*`) in `factory.py`.
- Add `MockIssueTrackerProvider` and `MockScmProvider` to `testing.py`.
- Add `"find_similar_issues"` to `EAKG_TOOL_NAMES` in `scopes.py`.

#### 3. `LoanOps.Eakg` Past-Experience Ingestion, Extraction, & Query (`past_experience.py`)

**Purpose**: Ingest issue/MR precedent into `GraphStore`, extract grounded `RootCause`/`Learning` nodes, and answer similarity queries.

**Responsibilities**:
- **Ingest (`ingest_past_experience`)**: Pull resolved bugs from `get_issue_tracker_provider()`, find fixing MRs via `get_scm_provider()` (deterministic key match in MR title/description), map MR changed files to EAKG capability IRIs, and write Turtle triples to `named_graph_iri("past-experience")` via `get_graph_store().replace_named_graph(...)`.
- **Extract (`extract_root_cause_and_learning`)**: Prompt `get_chat_provider()` with issue/MR text to propose `RootCause` and `Learning` JSON; verify `sourceSpan` exists verbatim in the referenced source text; drop any candidate failing the quote check.
- **Query (`find_similar_issues`)**: Resolve target EAKG capability (from explicit `capability_id` or `search_capabilities(query)`), query `GraphStore` for resolved issues affecting that capability (or all resolved issues if capability match is broad), rank by capability match, symptom similarity, and recency, compute `"what differs"` and `confidence`, attach `jira:`, `gitlab:`, `eakg:` citations, or abstain when no resolved precedent matches.

#### 4. `LoanOps.McpServer` Tool Registration & Policy

**Purpose**: Expose `find_similar_issues` as a read-only MCP tool gated by `eakg.read` scope.

**Responsibilities**:
- Register `@mcp.tool(name="find_similar_issues", annotations=_READ_ONLY)` in `server.py`.
- Add `"find_similar_issues"` (and fix the existing missing `"query_sop_knowledge"`) in `_READ_ONLY_TOOLS` in `policy.py`.

### Data Flow

```
[Fixtures: data/fixtures/jira/*.json + gitlab/*.json]
        │
        ▼ (ingest_past_experience)
[FixtureIssueTrackerProvider] + [FixtureScmProvider]
        │  deterministic key match (MR title/desc contains issue key) -> fixedBy
        │  file-path -> EAKG capability IRI -> affects
        ▼
[extract_root_cause_and_learning via get_chat_provider()]
        │  verbatim sourceSpan check against sourceRef text
        │  fail -> drop node; pass -> attach reviewState ("auto" | "reviewed")
        ▼
[get_graph_store().replace_named_graph("https://loanops.local/ontology/namedGraph/past-experience", ttl)]
        │
        ▼ (runtime query: find_similar_issues)
[Query text / Jira key] ──▶ [EAKG search_capabilities] ──▶ [SPARQL SELECT on past-experience + EAKG]
                                                                    │
                                                                    ▼
                                               [Rank + "what differs" + citations / abstain]
```

---

## Algorithms & Logic

### 1. Deterministic File-to-Capability Mapping & Graph Ingestion

**Purpose**: Satisfy FR-001 and FR-002 deterministically without LLM guessing on structural edges.

**Approach**:
1. Fetch resolved issues (`status in {"Resolved", "Done", "Closed"}`) from `IssueTrackerProvider`.
2. For each issue `I`, fetch MRs from `ScmProvider.find_merge_requests_for_issue(I.key)` where `I.key` appears in MR `title` or `description` (case-insensitive word/key boundary) and `state == "merged"`. Emit `fixedBy` edge `issue_iri -> mr_iri`.
3. For each MR's `changed_files`, match file paths or controller/app tokens against known EAKG application/capability records (e.g., `escrow`, `fees`, controller/path tokens from `escrow.openapi.json` / `fees.openapi.json`). Emit `affects` edge `issue_iri -> capability_iri` and `mr_iri -> capability_iri`.
4. Serialize all nodes and edges as Turtle and atomically replace `named_graph_iri("past-experience")`.

**Pseudocode**:
```
function ingest_past_experience(issue_tracker, scm, graph_store, eakg_capabilities):
    triples = []
    for issue in await issue_tracker.search_resolved_issues():
        triples.append(issue_triples(issue))
        mrs = await scm.find_merge_requests_for_issue(issue.key)
        for mr in mrs:
            if mr.state != "merged": continue
            triples.append(mr_triples(mr))
            triples.append((issue.iri, "past:fixedBy", mr.iri))
            files = await scm.get_changed_files(mr.id)
            for cap_iri in match_files_to_capabilities(files, eakg_capabilities):
                triples.append((issue.iri, "past:affects", cap_iri))
                triples.append((mr.iri, "past:affects", cap_iri))
    await graph_store.replace_named_graph(named_graph_iri("past-experience"), to_turtle(triples))
```

**Complexity**:
- Time: $O(B \cdot (M + F \cdot C))$ where $B$ = resolved bugs, $M$ = MRs per bug, $F$ = changed files per MR, $C$ = EAKG capabilities.
- Space: $O(B + M_{total} + E)$ triples in memory before single `replace_named_graph` call.

### 2. Quoted-Source Gate for `RootCause` and `Learning` Extraction

**Purpose**: Satisfy FR-005, FR-006, and SC-002 (zero fabricated root causes or learnings).

**Approach**:
Given source segments `sources: dict[str, str]` (mapping `sourceRef` like `"jira:ESC-101#comment-1"` or `"gitlab:MR-42#note-2"` or `"jira:ESC-101#description"` to exact text), ask `get_chat_provider()` to extract structured JSON `{root_cause: {summary, category, sourceRef, sourceSpan}, learning: {lesson, preventionRule, sourceRef, sourceSpan}}`.

**Pseudocode**:
```
function verify_quoted_span(source_ref: str, source_span: str, sources: dict[str, str]) -> bool:
    if not source_ref or not source_span or len(source_span.strip()) < 8:
        return False
    raw_text = sources.get(source_ref)
    if raw_text is None:
        return False
    # Exact substring check (normalizing only surrounding whitespace)
    return source_span.strip() in raw_text
```

- If `RootCause` fails `verify_quoted_span`, drop BOTH `RootCause` and any `Learning` derived from it.
- If `RootCause` passes but `Learning` fails `verify_quoted_span`, store `RootCause` only and drop `Learning`.
- Assign `reviewState`: preserve fixture `reviewState` (`"reviewed"` | `"auto"`) when provided; default LLM-extracted nodes to `"auto"`.
- At query time: if `reviewState == "reviewed"`, cite as confirmed root cause; if `"auto"`, include with `review_state: "auto"` and `review_note: "not reviewed"`.

**Complexity**:
- Time: $O(|S|)$ substring search per extracted node.
- Space: $O(|S|)$ for source text map per issue.

### 3. Precedent Ranking, "What Differs", & Abstention

**Purpose**: Satisfy FR-003, FR-004, and SC-001.

**Pseudocode**:
```
function rank_precedents(query_text, matched_cap_iris, candidates):
    query_tokens = tokenize(query_text)
    scored = []
    for c in candidates:
        cap_score = 1.0 if c.capability_iri in matched_cap_iris else 0.0
        cand_tokens = tokenize(c.summary + " " + c.description + " " + c.root_cause_summary)
        overlap = jaccard(query_tokens, cand_tokens)
        if cap_score == 0.0 and overlap < 0.15:
            continue
        recency = recency_decay(c.resolved_at)  # 0..1 over 365 days
        total = 0.50 * cap_score + 0.35 * overlap + 0.15 * recency
        diff = compute_what_differs(query_tokens, cand_tokens, c)
        scored.append((total, c, diff))
    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored or scored[0][0] < 0.20:
        return abstention_response(query_text, matched_cap_iris)
    return top_k_response(scored[:top_k])
```

**Complexity**:
- Time: $O(B \cdot T)$ where $B$ = resolved issues in graph and $T$ = average token count per issue.
- Space: $O(B)$.

---

## Data Model

### Provider Data Structures (`provider_contracts`)

```python
@dataclass(frozen=True)
class IssueComment:
    id: str
    author_role: str          # synthetic role/handle, zero PII
    body: str
    created_at: str           # ISO-8601

@dataclass(frozen=True)
class IssueRecord:
    key: str                  # e.g. "ESC-101"
    summary: str
    description: str
    status: str               # "Resolved" | "Open" | ...
    resolution: str | None    # e.g. "Fixed"
    app_hint: str | None      # e.g. "escrow" | "fees"
    environment: str | None   # e.g. "prod"
    resolved_at: str | None   # ISO-8601
    comments: tuple[IssueComment, ...] = ()
    linked_keys: tuple[str, ...] = ()
    # Optional pre-seeded fixture metadata for deterministic testing
    root_cause_seed: dict[str, str] | None = None
    learning_seed: dict[str, str] | None = None

@dataclass(frozen=True)
class MergeRequestNote:
    id: str
    author_role: str
    body: str
    created_at: str

@dataclass(frozen=True)
class MergeRequestRecord:
    id: str                   # e.g. "MR-401"
    title: str
    description: str
    state: str                # "merged" | "opened" | "closed"
    web_url: str              # synthetic URL e.g. "https://gitlab.local/escrow/merge_requests/401"
    changed_files: tuple[str, ...] = ()
    notes: tuple[MergeRequestNote, ...] = ()
    merged_at: str | None = None
```

### Validation Rules

- **No PII**: `author_role` uses synthetic role identifiers (`"eng-1"`, `"ops-2"`), never real names or emails.
- **Resolved filter**: Only issues with `status.lower() in {"resolved", "done", "closed"}` are eligible as precedent (`Open` issues are excluded at ingest/query time).
- **Quoted-source invariant**: `RootCause.source_span` and `Learning.source_span` MUST be non-empty (`>= 8` chars) and appear verbatim in the text identified by `source_ref`.
- **Review state**: `review_state` MUST be `"auto"` or `"reviewed"`.

### RDF / GraphStore Vocabulary (`https://loanops.local/ontology/past#`)

Reuses EAKG IRIs (`https://loanops.local/ontology/app/<app>` / `https://loanops.local/ontology/capability/<cap>`) as objects of `past:affects` and `past:appliesTo`:
- `past:Issue` (`past:issueKey`, `past:summary`, `past:description`, `past:status`, `past:resolvedAt`, `past:environment`, `past:fixedBy`, `past:affects`, `past:causedBy`)
- `past:MergeRequest` (`past:mrId`, `past:title`, `past:state`, `past:changedFile`, `past:affects`)
- `past:RootCause` (`past:summary`, `past:category`, `past:sourceRef`, `past:sourceSpan`, `past:reviewState`)
- `past:Learning` (`past:lesson`, `past:preventionRule`, `past:sourceRef`, `past:sourceSpan`, `past:reviewState`, `past:derivedFrom`, `past:appliesTo`)

---

## API Design

### Provider Protocols

```python
class AbstractIssueTrackerProvider(ABC):
    @abstractmethod
    async def search_resolved_issues(
        self, query: str | None = None, *, limit: int = 50
    ) -> list[IssueRecord]: ...

    @abstractmethod
    async def get_issue(self, key: str) -> IssueRecord | None: ...

class AbstractScmProvider(ABC):
    @abstractmethod
    async def find_merge_requests_for_issue(
        self, issue_key: str
    ) -> list[MergeRequestRecord]: ...

    @abstractmethod
    async def get_merge_request(self, mr_id: str) -> MergeRequestRecord | None: ...

    @abstractmethod
    async def get_changed_files(self, mr_id: str) -> list[str]: ...
```

### MCP Tool Signature (`LoanOps.McpServer`)

```python
@mcp.tool(
    name="find_similar_issues",
    annotations=_READ_ONLY,
)
async def find_similar_issues(
    query: str,
    capability_id: str | None = None,
    top_k: int = 5,
) -> str:
    """Find past resolved bugs, fixing MRs, root causes, and learnings for a new issue."""
```

Returns JSON string with:
```json
{
  "abstained": false,
  "reason": null,
  "matched_capabilities": ["eakg:escrow/annual-analysis"],
  "results": [
    {
      "issue_key": "ESC-101",
      "summary": "...",
      "confidence": 0.86,
      "what_differs": "...",
      "merge_requests": [{"id": "MR-401", "title": "...", "changed_files": ["..."]}],
      "root_cause": {"summary": "...", "category": "rounding", "review_state": "reviewed", "review_note": null, "source_ref": "...", "source_span": "..."},
      "learning": {"lesson": "...", "prevention_rule": "...", "review_state": "reviewed"},
      "citations": ["jira:ESC-101", "gitlab:MR-401", "eakg:escrow/annual-analysis"]
    }
  ]
}
```

---

## Technical Decisions

### Decision 1: Separate `issue_tracker` and `scm` Provider Contracts
**Context**: NFR-004 requires isolating external Jira and GitLab access so live adapters can drop in later without changing domain code, and `AGENTS.md` requires `provider_contracts` lockstep.
**Decision**: Add two distinct ABCs (`AbstractIssueTrackerProvider`, `AbstractScmProvider`) in `provider_contracts` with `fixture` and `mock` implementations, re-exported in `LoanOps.Common`.
**Alternatives Considered**:
1. Combine Jira and GitLab into one `PastExperienceSourceProvider` — rejected: Jira and GitLab have independent auth, rate limits, and deployment lifecycles when live adapters are added.
2. Read JSON fixture files directly in `LoanOps.Eakg` — rejected: violates `AGENTS.md` ("Adding a new external capability must add a Provider Protocol first") and forces domain rewrites for live Jira/GitLab.
**Consequences**: + Clean drop-in for live Jira/GitLab adapters later; + enforces `check_project_refs.py` and `test_provider_boundaries.py`. − Requires approval for two new provider protocols and backend-selector env vars.

### Decision 2: Dedicated `past-experience` Named Graph Reusing EAKG IRIs
**Context**: FR-001/FR-002 connect issues and MRs to existing EAKG capabilities.
**Decision**: Store `Issue`, `MergeRequest`, `RootCause`, and `Learning` triples in `named_graph_iri("past-experience")` via `get_graph_store()`, linking to existing EAKG capability/application IRIs via `past:affects` and `past:appliesTo`.
**Alternatives Considered**:
1. Create a second standalone SQLite/JSON index — rejected: duplicates graph traversal and breaks unified EAKG capability queries.
2. Mutate the core EAKG capability named graph — rejected: `replace_named_graph` on the EAKG graph would be overwritten by EAKG rebuilds.
**Consequences**: + Clean lifecycle separation (past-experience ingests never clobber EAKG); + SPARQL joins across named graphs work natively.

### Decision 3: Verbatim Substring Gate for `RootCause` and `Learning`
**Context**: FR-005/SC-002 forbid storing ungrounded LLM claims.
**Decision**: Require `sourceSpan` (>= 8 chars) to match verbatim (`source_span.strip() in source_text`) in the text referenced by `sourceRef`. Reject candidates that fail.
**Alternatives Considered**:
1. Fuzzy/embedding similarity check — rejected: allows subtle hallucinations and violates "verbatim span" requirement.
2. Store all LLM outputs with a warning — rejected: pollutes the KG with ungrounded claims.
**Consequences**: + Zero fabricated root causes stored; − paraphrased LLM outputs are dropped (mitigated by explicit prompt instructions to quote verbatim).

---

## File Structure

### New Files to Create

- `provider_contracts/provider_contracts/issue_tracker/__init__.py` — Exports ABC, records, errors, fixture & mock providers.
- `provider_contracts/provider_contracts/issue_tracker/_base.py` — `AbstractIssueTrackerProvider`, `IssueRecord`, `IssueComment`, `IssueTrackerError`.
- `provider_contracts/provider_contracts/issue_tracker/fixture.py` — `FixtureIssueTrackerProvider` reading JSON from disk.
- `provider_contracts/provider_contracts/issue_tracker/mock.py` — `MockIssueTrackerProvider` for tests.
- `provider_contracts/provider_contracts/issue_tracker/tests/test_contract.py` — Contract tests for fixture & mock.
- `provider_contracts/provider_contracts/scm/__init__.py` — Exports ABC, records, errors, fixture & mock providers.
- `provider_contracts/provider_contracts/scm/_base.py` — `AbstractScmProvider`, `MergeRequestRecord`, `MergeRequestNote`, `ScmError`.
- `provider_contracts/provider_contracts/scm/fixture.py` — `FixtureScmProvider` reading JSON from disk.
- `provider_contracts/provider_contracts/scm/mock.py` — `MockScmProvider` for tests.
- `provider_contracts/provider_contracts/scm/tests/test_contract.py` — Contract tests for fixture & mock.
- `projects/LoanOps.Common/packages/common/providers/issue_tracker.py` — Re-export from `provider_contracts`.
- `projects/LoanOps.Common/packages/common/providers/scm.py` — Re-export from `provider_contracts`.
- `data/fixtures/jira/issues.json` — 7 synthetic Jira bugs (escrow/fees, rounding x2, stale-cache, no-MR, no-root-cause, open/abstain, reviewed vs auto).
- `data/fixtures/gitlab/merge_requests.json` — Synthetic GitLab MRs linked to resolved bugs and `escrow`/`fees` files.
- `projects/LoanOps.Eakg/packages/eakg/past_experience.py` — Ingestion, quoted-source extraction, SPARQL query, ranking, abstention.
- `projects/LoanOps.Eakg/packages/eakg/tests/test_past_experience.py` — Unit & integration tests for ingest, quote gate, ranking, abstention.
- `scripts/demo_past_experience.py` — Zero-credential end-to-end demo script on fixtures.

### Files to Modify

- `projects/LoanOps.Common/packages/common/settings.py` — Add `IssueTrackerConfig`, `ScmConfig`, and fields on `Settings`.
- `projects/LoanOps.Common/packages/common/providers/factory.py` — Add `get_issue_tracker_provider()` and `get_scm_provider()`.
- `projects/LoanOps.Common/packages/common/providers/testing.py` — Add `MockIssueTrackerProvider`, `MockScmProvider`.
- `projects/LoanOps.Common/packages/common/scopes.py` — Add `"find_similar_issues"` to `EAKG_TOOL_NAMES`.
- `projects/LoanOps.McpServer/packages/mcp_server/policy.py` — Add `"find_similar_issues"` and `"query_sop_knowledge"` to `_READ_ONLY_TOOLS`.
- `projects/LoanOps.McpServer/packages/mcp_server/server.py` — Register `@mcp.tool(name="find_similar_issues", annotations=_READ_ONLY)`.
- `projects/LoanOps.McpServer/packages/mcp_server/tests/` — Add policy & tool tests for `find_similar_issues` and `query_sop_knowledge`.
- `projects/LoanOps.Tools/packages/tools/` — Wire `find_similar_issues` tool call handling if needed by `ModularToolsClient` / `LocalToolsClient`.
- `data/golden.jsonl` — Add golden cases (precedent hit, root-cause/learning traceability, abstention).
- `decisions.md` — Add `ADR-039` documenting issue-to-capability linking and quoted-source `RootCause`/`Learning` nodes.

---

## Edge Cases & Error Handling

1. **Issue matches multiple capabilities or no capability**:
   - *Handling*: If `capability_id` is omitted and `search_capabilities` returns multiple hits, include top 3 matched capability IRIs in the candidate filter. If 0 capabilities match, fall back to symptom token search across all resolved issues in `past-experience`; if top score `< 0.20`, abstain.
2. **Resolved bug has no linked MR or MR has no changed files**:
   - *Handling*: Still ingest the `Issue` node; return `merge_requests: []` and `mr_status: "no_linked_mr"` in the result (Story 1, Scenario 3).
3. **LLM returns a paraphrase instead of a verbatim quote**:
   - *Handling*: `verify_quoted_span()` fails; node is dropped and not written to `GraphStore`.
4. **All matching bugs are `Open` or have `auto`-only root causes**:
   - *Handling*: `Open` bugs are filtered out before ranking -> triggers abstention if no `Resolved` bugs match. `auto`-only root causes are returned with `review_state: "auto"` and `review_note: "not reviewed"`.
5. **External credentials absent**:
   - *Handling*: Default `ISSUE_TRACKER__BACKEND=fixtures` and `SCM__BACKEND=fixtures` read local JSON files with zero network calls or credentials.

---

## Security Considerations

- **Read-only enforcement**: `AbstractIssueTrackerProvider` and `AbstractScmProvider` expose no write/mutate methods. `find_similar_issues` is registered with `annotations=_READ_ONLY` and listed in `_READ_ONLY_TOOLS`.
- **Scope enforcement**: Restricted to `eakg.read` (`EAKG_TOOL_NAMES`). Roles without `eakg.read` (e.g., `customer`) are denied by `assert_tool_allowed()`.
- **No PII**: Synthetic fixtures use role handles (`eng-1`, `ops-2`) and synthetic loan/escrow examples only.
- **SPARQL safety**: All string literals interpolated into SPARQL queries use `_sparql_literal()` escaping.

---

## Performance Considerations

- **Target (NFR-001 / SC-004)**: `< 2s` per `find_similar_issues` query on local fixtures.
- **Strategy**: In-memory `FakeGraphStore` / local `HttpSparqlGraphStore` holds `< 200` triples for the fixture set; single SPARQL SELECT + linear token scoring executes in `< 50ms`.

---

## Testing Strategy

| Story / Requirement | Test Location | Verification |
|---|---|---|
| NFR-004 (Contracts) | `provider_contracts/provider_contracts/{issue_tracker,scm}/tests/test_contract.py` | Fixture & mock contract compliance |
| Lockstep invariants | `scripts/check_project_refs.py`, `contract_tests/test_provider_boundaries.py` | Zero banned imports, zero `os.environ` outside `settings.py` |
| FR-001, FR-002 | `LoanOps.Eakg/packages/eakg/tests/test_past_experience.py` | Deterministic `fixedBy` and `affects` edges reusing EAKG IRIs |
| FR-005, FR-006, SC-002 | `LoanOps.Eakg/packages/eakg/tests/test_past_experience.py` | Verbatim span accepted; paraphrased/no-root-cause rejected; `auto` flagged `"not reviewed"` |
| FR-003, FR-004, SC-001 | `LoanOps.Eakg/packages/eakg/tests/test_past_experience.py` + `data/golden.jsonl` | Ranking order, `"what differs"`, `jira:`/`gitlab:`/`eakg:` citations, abstention on open/no-precedent |
| FR-007, SC-004 | `LoanOps.McpServer/packages/mcp_server/tests/` | `find_similar_issues` & `query_sop_knowledge` allowed for `eakg.read`, denied for `customer` |
| FR-008, SC-003 | `scripts/demo_past_experience.py` + eval gate | Zero-credential end-to-end run; eval gate passes with unmodified thresholds |

---

## Configuration

### Environment Variables

| Variable | Type | Required | Description | Default |
|---|---|---|---|---|
| `ISSUE_TRACKER__BACKEND` | `Literal["fixtures", "mock"]` | No | Issue tracker provider backend selector | `"fixtures"` |
| `ISSUE_TRACKER__FIXTURES_DIR` | `str` | No | Path to synthetic Jira fixture directory | `"data/fixtures/jira"` |
| `SCM__BACKEND` | `Literal["fixtures", "mock"]` | No | SCM provider backend selector | `"fixtures"` |
| `SCM__FIXTURES_DIR` | `str` | No | Path to synthetic GitLab fixture directory | `"data/fixtures/gitlab"` |

---

## Dependencies

### External Libraries
No new third-party runtime dependencies required for the fixtures build.

### Internal Dependencies
- `loanops-common` (`Settings`, `get_graph_store`, `get_chat_provider`, `get_issue_tracker_provider`, `get_scm_provider`, `scopes`)
- `loanops-eakg` (`search_capabilities`, `EakgConfig`)
- `loanops-mcp-server` (`FastMCP`, `policy.py`, `server.py`)

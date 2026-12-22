---
name: past-experience-issue-analysis
overview: Build read-only issue-tracker and SCM provider contracts, synthetic Jira/GitLab fixtures, GraphStore ingestion with quoted-source RootCause/Learning extraction, find_similar_issues MCP tool, and golden eval cases.
todos:
  - id: p0-approvals
    content: "Obtain explicit human approval for new providers (issue_tracker, scm), backend-selector env vars, and ADR-039"
    status: completed
  - id: p1-provider-contracts
    content: "Add issue_tracker and scm ABCs, fixture providers, mocks, and contract tests in provider_contracts"
    status: completed
  - id: p1-synthetic-fixtures
    content: "Create synthetic Jira and GitLab fixtures under data/fixtures/jira and data/fixtures/gitlab tied to escrow and fees"
    status: completed
  - id: p1-common-reexport
    content: "Re-export issue_tracker and scm in LoanOps.Common, add settings, factory getters, testing mocks, and scopes"
    status: completed
  - id: p2-ingest-graph
    content: "Implement deterministic resolved-issue and MR ingestion into GraphStore reusing EAKG IRIs"
    status: completed
  - id: p2-rootcause-learning
    content: "Implement LLM-assisted RootCause and Learning extraction with verbatim sourceSpan gate and reviewState flag"
    status: completed
  - id: p3-mcp-tool
    content: "Register find_similar_issues on LoanOps.McpServer, update _READ_ONLY_TOOLS (incl. query_sop_knowledge), and add policy tests"
    status: completed
  - id: p4-eval-and-gates
    content: "Add golden cases, zero-credential demo script, ADR-039, and run all CI gates and evals"
    status: completed
isProject: false
---

# past-experience-issue-analysis - Implementation Plan

## Status

| Field | Value |
|-------|-------|
| **Status** | Accepted — ADR-039 complete; ADR-041 Link Discovery implementing (2026-12-22) |
| **Version** | 1.0.0 |
| **Created** | 2026-12-04 |
| **User Stories** | [past-experience-issue-analysis.story.md](./past-experience-issue-analysis.story.md) |
| **Technical Spec** | [past-experience-issue-analysis.spec.md](./past-experience-issue-analysis.spec.md) |

---

## Implementation Phases

### Phase 0: Approvals Gate
**Todos in this phase**: `p0-*`

Per `AGENTS.md`, obtain explicit approval before implementing:
- Two new external capability providers (`issue_tracker`, `scm`)
- Backend-selector env vars (`ISSUE_TRACKER__BACKEND`, `ISSUE_TRACKER__FIXTURES_DIR`, `SCM__BACKEND`, `SCM__FIXTURES_DIR`)
- `ADR-039` for issue-to-capability linking and quoted-source `RootCause`/`Learning` nodes

---

### Phase 1: Provider Contracts, Fixtures, and `LoanOps.Common` Lockstep
**Todos in this phase**: `p1-*`

1. **`p1-provider-contracts`**:
   - Create `provider_contracts/provider_contracts/issue_tracker/{_base.py,fixture.py,mock.py,__init__.py,tests/test_contract.py}`.
   - Create `provider_contracts/provider_contracts/scm/{_base.py,fixture.py,mock.py,__init__.py,tests/test_contract.py}`.
   - Run `uv run pytest provider_contracts/provider_contracts/issue_tracker/tests provider_contracts/provider_contracts/scm/tests`.
2. **`p1-synthetic-fixtures`**:
   - Create `data/fixtures/jira/issues.json` with 7 synthetic bugs tied to `escrow` and `fees` EAKG apps (2 rounding bugs with different MRs, 1 stale-cache bug, 1 bug with no linked MR, 1 bug with no stated root cause, 1 open bug with no precedent, and mixed `reviewed`/`auto` states).
   - Create `data/fixtures/gitlab/merge_requests.json` with linked MRs, changed files matching `escrow`/`fees` controllers/paths, and MR notes.
3. **`p1-common-reexport`**:
   - Add `packages/common/providers/issue_tracker.py` and `packages/common/providers/scm.py`.
   - Add `IssueTrackerConfig` and `ScmConfig` to `packages/common/settings.py`.
   - Add `get_issue_tracker_provider()` and `get_scm_provider()` to `packages/common/providers/factory.py`.
   - Add `MockIssueTrackerProvider` and `MockScmProvider` to `packages/common/providers/testing.py`.
   - Add `"find_similar_issues"` to `EAKG_TOOL_NAMES` in `packages/common/scopes.py`.
   - Run `mypy --strict projects/LoanOps.Common`, `contract_tests/test_provider_boundaries.py`, and `scripts/check_project_refs.py`.

---

### Phase 2: GraphStore Ingestion & Quoted-Source Extraction
**Todos in this phase**: `p2-*`

1. **`p2-ingest-graph`**:
   - Create `projects/LoanOps.Eakg/packages/eakg/past_experience.py`.
   - Implement `ingest_past_experience()` writing `Issue`, `MergeRequest`, `fixedBy`, and `affects` triples to `named_graph_iri("past-experience")` via `get_graph_store()`, reusing EAKG IRIs.
2. **`p2-rootcause-learning`**:
   - Implement `extract_root_cause_and_learning()` using `get_chat_provider()` with `verify_quoted_span()` verbatim check and `reviewState` (`auto` | `reviewed`).
   - Implement `find_similar_issues()` with capability match, symptom similarity, recency ranking, `"what differs"`, confidence, `jira:`/`gitlab:`/`eakg:` citations, and abstention.
   - Add comprehensive unit tests in `projects/LoanOps.Eakg/packages/eakg/tests/test_past_experience.py`.

---

### Phase 3: MCP Query Tool & Policy
**Todos in this phase**: `p3-*`

1. **`p3-mcp-tool`**:
   - Register `@mcp.tool(name="find_similar_issues", annotations=_READ_ONLY)` in `projects/LoanOps.McpServer/packages/mcp_server/server.py`.
   - Add `"find_similar_issues"` and `"query_sop_knowledge"` to `_READ_ONLY_TOOLS` in `projects/LoanOps.McpServer/packages/mcp_server/policy.py`.
   - Wire `find_similar_issues` in `projects/LoanOps.Tools/packages/tools/` if needed for client dispatch.
   - Add policy tests verifying `eakg.read` roles succeed and `customer` role is denied.

---

### Phase 4: Eval, Demo, ADR, & Final Gates
**Todos in this phase**: `p4-*`

1. **`p4-eval-and-gates`**:
   - Add golden cases to `data/golden.jsonl` (precedent match, root cause + learning traceability, abstention).
   - Create `scripts/demo_past_experience.py` running end-to-end with zero credentials.
   - Append `ADR-039` to `decisions.md`.
   - Run `uv run python scripts/check_project_refs.py`, `pytest` on touched packages and contract tests, `mypy --strict`, eval gate, and `graphify update .`.

---

## Quick Command Reference

```powershell
uv run pytest provider_contracts/provider_contracts/issue_tracker/tests provider_contracts/provider_contracts/scm/tests
uv run pytest projects/LoanOps.Common/packages/common/providers/contract_tests
uv run mypy --strict projects/LoanOps.Common projects/LoanOps.Eakg projects/LoanOps.McpServer
uv run python scripts/check_project_refs.py
```

## Notes

_Implementation starts after `p0-approvals` is confirmed._

# past-experience-issue-analysis

## Overview

Build a read-only knowledge graph capability that maps a new issue to its affected enterprise capability (EAKG), then returns past resolved Jira bugs, their fixing GitLab merge requests, root causes, and learnings as cited precedent.

This directory contains the specification and implementation plan for `past-experience-issue-analysis`. The feature extends the LoanOps Enterprise Application Knowledge Graph (EAKG) with deterministic issue-to-MR-to-capability ingestion, quoted-source-gated `RootCause` and `Learning` extraction, and a read-only MCP query tool (`find_similar_issues`), backed by synthetic fixtures and zero-credential local execution.

> This README is the front door for the spec. It absorbs the executive summary, so there is no separate `SUMMARY.md`.

## Executive Summary

**Status**: Draft · **Version**: 1.0.0 · **Created**: 2026-12-04

`past-experience-issue-analysis` adds two read-only provider contracts (`issue_tracker` and `scm`) in `provider_contracts` (lockstep with `LoanOps.Common`), ingests synthetic Jira/GitLab fixtures into `GraphStore` reusing existing EAKG IRIs, extracts `RootCause` and `Learning` nodes through a verbatim-quote verification gate, and exposes `find_similar_issues` on `LoanOps.McpServer` under the `eakg.read` scope.

### What Gets Implemented

- **Read-Only IssueTracker & SCM Contracts** — `AbstractIssueTrackerProvider` and `AbstractScmProvider` in `provider_contracts`, fixture-backed and mock implementations, contract tests, and `LoanOps.Common` re-exports/factories (`get_issue_tracker_provider()`, `get_scm_provider()`).
- **Synthetic Escrow & Fees Fixtures** — 7 synthetic Jira bugs and linked GitLab MRs under `data/fixtures/jira/` and `data/fixtures/gitlab/`, tied to `escrow` and `fees` EAKG apps, covering shared root causes, stale-cache, missing-MR, no-root-cause, and abstention cases.
- **GraphStore Ingestion & Quoted-Source Extraction** — Deterministic `fixedBy` and `affects` RDF/Turtle ingestion reusing EAKG IRIs, plus LLM-assisted `RootCause` / `Learning` extraction with a mandatory verbatim `sourceSpan` gate and `reviewState` (`auto` | `reviewed`).
- **MCP Query Tool & Eval Gate** — `find_similar_issues` registered on `LoanOps.McpServer` (`_READ_ONLY_TOOLS`, `EAKG_TOOL_NAMES`), plus fixing the `query_sop_knowledge` `_READ_ONLY_TOOLS` gap, golden eval cases, and a zero-credential demo script.

### Core Approach

1. **Provider-first lockstep**: Define `issue_tracker` and `scm` ABCs + fixture adapters + mocks in `provider_contracts` before any domain code.
2. **Reuse EAKG IRIs**: Write `Issue`, `MergeRequest`, `RootCause`, and `Learning` triples into a dedicated named graph via `get_graph_store()` referencing existing EAKG capability/application IRIs—no second catalog.
3. **Zero-hallucination extraction**: Require `sourceSpan` to appear verbatim in source text; drop ungrounded candidates. Surface `auto` nodes with a `"not reviewed"` flag and only cite `reviewed` nodes as confirmed root causes.
4. **Deterministic ranking + abstention**: Rank by capability match, symptom token/similarity overlap, and recency; abstain when no resolved precedent matches.

### Key Files

- **New**:
  - `provider_contracts/provider_contracts/issue_tracker/{_base.py,fixture.py,mock.py,__init__.py,tests/test_contract.py}`
  - `provider_contracts/provider_contracts/scm/{_base.py,fixture.py,mock.py,__init__.py,tests/test_contract.py}`
  - `projects/LoanOps.Common/packages/common/providers/{issue_tracker.py,scm.py}`
  - `data/fixtures/jira/*.json`, `data/fixtures/gitlab/*.json`
  - `projects/LoanOps.Eakg/packages/eakg/past_experience.py`, `projects/LoanOps.Eakg/packages/eakg/tests/test_past_experience.py`
  - `scripts/demo_past_experience.py`
- **Modified**:
  - `projects/LoanOps.Common/packages/common/settings.py`, `factory.py`, `testing.py`, `scopes.py`
  - `projects/LoanOps.McpServer/packages/mcp_server/{server.py,policy.py}`
  - `projects/LoanOps.Tools/packages/tools/` (expose `find_similar_issues` via `ModularToolsClient` / MCP)
  - `data/golden.jsonl`, `decisions.md` (ADR-039)

### Testing Strategy (at a glance)

Contract tests in `provider_contracts` for both new providers; `test_provider_boundaries.py` and `scripts/check_project_refs.py` for lockstep invariants; unit tests for deterministic GraphStore ingest, quoted-source gate rejection, ranking/abstention, and MCP role/policy denial; golden eval cases run with zero credentials.

## Documents

### User Stories ([past-experience-issue-analysis.story.md](./past-experience-issue-analysis.story.md))
**Purpose**: User stories and business requirements (WHAT/WHY)  
**Contents**: Prioritized P1–P3 user stories, FR-001..FR-008, NFR-001..NFR-004, SC-001..SC-004, edge cases, and out-of-scope boundaries.

### Technical Specification ([past-experience-issue-analysis.spec.md](./past-experience-issue-analysis.spec.md))
**Purpose**: Technical design and architecture (HOW)  
**Contents**: Component design, data flow, ranking & quoted-source algorithms, RDF/Pydantic models, provider signatures, technical decisions, file structure, security, and test mapping.

### Implementation Plan ([past-experience-issue-analysis.plan.md](./past-experience-issue-analysis.plan.md))
**Purpose**: Phased implementation plan with Cursor `p{N}-slug` todos  
**Contents**: YAML frontmatter todo tracker, phase-by-phase tasks, verification commands, and sign-off checklists.

## Quick Reference

### What This Provides

- **Precedent Lookup** — `find_similar_issues(query, capability_id=None, top_k=5)` returning ranked past resolved bugs, fixing MRs, confidence, "what differs", and `jira:`/`gitlab:`/`eakg:` citations.
- **Grounded Root Causes & Learnings** — Verbatim-quote-verified `RootCause` and `Learning` nodes with `auto`/`reviewed` state.
- **Zero-Credential Local Demo** — Synthetic fixtures for `escrow` and `fees` capabilities runnable offline.

### What This Doesn't Provide (Out of Scope)

- **Live Jira / GitLab API Adapters** — Deferred behind the same provider protocols.
- **Review Queue UI / Workflow** — Deferred until live data exists; v1 uses `reviewState` flag only.
- **CI/Pipeline Data & Fuzzy `relatedTo` Auto-Merge** — Deferred to keep v1 deterministic.
- **Mutating Actions** — Strictly read-only.

## Architecture Summary

```
New Issue / Key ──▶ EAKG Capability Match ──▶ GraphStore (past resolved Issues)
                                                  │
                    ┌─────────────────────────────┼─────────────────────────────┐
                    ▼                             ▼                             ▼
           GitLab Fix MR + Files         RootCause (quoted span)       Learning (prevention rule)
                    │                             │                             │
                    └─────────────────────────────┴─────────────────────────────┘
                                                  ▼
                        Rank (capability, symptom similarity, recency) + "what differs"
                                                  ▼
                       Cited Answer (jira:, gitlab:, eakg:) or Explicit Abstention
```

## Status

| Field | Value |
|-------|-------|
| **Status** | Draft |
| **Version** | 1.0.0 |
| **Created** | 2026-12-04 |
| **Type** | Feature Specification |

See [past-experience-issue-analysis.plan.md](./past-experience-issue-analysis.plan.md) to get started with `p1-*` todos once approvals are confirmed.

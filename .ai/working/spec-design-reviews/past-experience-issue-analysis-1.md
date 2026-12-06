# Spec Design Review: past-experience-issue-analysis (Iteration 1)

**Feature**: `past-experience-issue-analysis`  
**Story**: [past-experience-issue-analysis.story.md](../../specs/past-experience-issue-analysis/past-experience-issue-analysis.story.md)  
**Iteration**: 1  
**Strictness**: `normal`  
**Date**: 2026-12-04  

---

## Verdict

- **Verdict**: `pass`
- **Overall Score**: `4.8 / 5.0`
- **mustFixCount**: `0`
- **shouldFixCount**: `0`
- **Rationale**: All functional/non-functional requirements and success criteria map cleanly to operational spec sections, `provider_contracts` lockstep and EAKG IRI reuse are sound, algorithms include pseudocode and complexity, and all `p{N}-*` plan todos are concrete and verifiable.

---

## Pass Scores

| Pass | Dimension | Score | Justification |
|---|---|---|---|
| 1 | Requirement Coverage | 5 | Every `FR-001`..`FR-008`, `NFR-001`..`NFR-004`, and `SC-001`..`SC-004` maps to specific design mechanisms and test paths. |
| 2 | Architectural Soundness | 5 | Separate `issue_tracker` and `scm` contracts in `provider_contracts`, dedicated `past-experience` named graph reusing EAKG IRIs, and verbatim quote gate are coherent and well-justified. |
| 3 | Buildability | 5 | Spec meets the depth bar (pseudocode, complexity, dataclasses, signatures, file list, config) and plan decomposes into verifiable `p0-*`..`p4-*` todos. |
| 4 | Testability | 5 | Every requirement and acceptance scenario maps to contract tests, boundary checks, unit tests, MCP policy tests, and golden eval cases. |
| 5 | Consistency | 4 | README, spec, story, and plan agree on scope, files, and deferrals; minor note to keep `p0-approvals` gated before Phase 1 code edits. |

---

## Requirement Coverage

- `FR-001` (Map issue to capability) → `ADDRESSED` → `spec.md › Algorithms & Logic › 1. Deterministic File-to-Capability Mapping`
- `FR-002` (Retrieve past resolved bugs + MRs) → `ADDRESSED` → `spec.md › Component Design › 1 & 3`
- `FR-003` (Ranked list with confidence + what differs) → `ADDRESSED` → `spec.md › Algorithms & Logic › 3. Precedent Ranking`
- `FR-004` (Verifiable citations + abstention) → `ADDRESSED` → `spec.md › API Design & Algorithms › 3`
- `FR-005` (Extract RootCause/Learning + verbatim span gate) → `ADDRESSED` → `spec.md › Algorithms & Logic › 2. Quoted-Source Gate`
- `FR-006` (`auto` vs `reviewed` reviewState) → `ADDRESSED` → `spec.md › Algorithms & Logic › 2 & Data Model`
- `FR-007` (Read-only + role scoping) → `ADDRESSED` → `spec.md › Security Considerations & Component Design › 4`
- `FR-008` (Zero-credential local fixtures) → `ADDRESSED` → `spec.md › Configuration & Edge Cases`
- `NFR-001`..`NFR-004` → `ADDRESSED` → `spec.md › Performance, Security, Testing Strategy, Technical Decisions`
- `SC-001`..`SC-004` → `ADDRESSED` → `spec.md › Testing Strategy`

---

## Required Changes

No blocking changes (`mustFixCount = 0`).

---

## Strengths

- Strict adherence to `provider_contracts` lockstep and `AGENTS.md` approval gates (`p0-approvals`).
- Reuses existing EAKG IRIs via `named_graph_iri("past-experience")` instead of creating a parallel catalog.
- Deterministic `verify_quoted_span` gate prevents LLM-fabricated root causes from entering the graph.

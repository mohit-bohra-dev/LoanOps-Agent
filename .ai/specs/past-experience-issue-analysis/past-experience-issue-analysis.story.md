# Feature Specification: Past-Experience Issue Analysis

**Feature Branch**: `feat/past-experience-issue-analysis`  
**Created**: 2026-12-04  
**Status**: Draft  
**Input**: User description: "Build a read-only knowledge graph capability that maps a new issue to its affected enterprise capability, then returns past resolved Jira bugs, their fixing GitLab merge requests, root causes, and learnings as cited precedent."

---

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Find Similar Past Resolved Bugs for a New Issue (Priority: P1)

As an internal engineer, ops analyst, or product manager investigating a new issue, I want to submit a problem description or issue key and receive a ranked list of similar past resolved bugs affecting the same business capability, along with their fixing code changes and explicit citations, so that I can reuse proven fixes instead of investigating from scratch.

**Why this priority**: Returning cited precedent (past resolved bugs + fixing merge requests) for a capability is the core value proposition and delivers an independently usable MVP even before root-cause or learning enrichment is added.

**Independent Test**: Submit a symptom description matching a seeded capability (e.g., escrow rounding discrepancy) with zero external credentials and verify that the system returns the matching past resolved bugs, their linked merge request references, a confidence score, a "what differs" comparison, and valid source citations (`jira:`, `gitlab:`, `eakg:`), while abstaining when no precedent exists.

**Acceptance Scenarios**:

1. **Given** past resolved bugs and their fixing merge requests have been indexed for a capability, **When** a user queries with a new issue symptom affecting that capability, **Then** the system returns ranked matching bugs with their fixing merge requests, confidence level, "what differs" summary, and `jira:`, `gitlab:`, and `eakg:` citations.
2. **Given** a user queries an issue whose capability or symptom has no resolved precedent, **When** the system evaluates candidates, **Then** it abstains from fabricating precedent and clearly states that no matching resolved precedent was found.
3. **Given** a resolved bug has no linked fixing merge request, **When** it is returned as precedent, **Then** the system still surfaces the resolved bug and explicitly indicates that no fixing merge request is linked.

---

### User Story 2 - Surface Quoted-Source Root Causes and Learnings (Priority: P2)

As an internal engineer or incident reviewer, I want each returned past bug to include its extracted root cause and prevention learning—only when backed by an exact quote from the original issue or merge request discussion, and clearly marked with its review status—so that I can trust the diagnosis and avoid repeating the same mistake.

**Why this priority**: Root causes and prevention rules dramatically speed up triage and prevent recurrence, but they depend on having the P1 issue-to-capability-to-fix graph in place first.

**Independent Test**: Run root-cause and learning extraction on seeded bug/MR texts (including one bug with no stated root cause and fixtures with `reviewed` vs. `auto` states) and verify that only verbatim-quoted root causes are stored, ungrounded claims are rejected, `auto` items are flagged "not reviewed", and `reviewed` items are citeable as root causes.

**Acceptance Scenarios**:

1. **Given** a resolved bug or merge request comment contains an explicit root-cause statement, **When** extraction runs, **Then** the resulting root cause and learning carry a verbatim source quote and source reference.
2. **Given** a resolved bug has no stated root cause in its text, **When** extraction runs, **Then** no root-cause record is stored for that bug.
3. **Given** a root cause has `auto` review status, **When** it is included in an answer, **Then** it is surfaced with a "not reviewed" flag rather than being presented as an authoritative reviewed root cause.

---

### User Story 3 - Enforce Read-Only Access and Role Scoping (Priority: P3)

As a platform security owner, I want the past-experience query capability to be strictly read-only and restricted to authorized internal roles, so that no external issue tracker or source control state is ever modified and unauthorized roles cannot access internal engineering precedent.

**Why this priority**: Read-only enforcement and role-based access control are mandatory platform invariants, layered cleanly onto the P1/P2 query surface.

**Independent Test**: Invoke the query capability with an authorized role (e.g., `eakg.read` scope) and verify it succeeds; invoke with an unauthorized role (e.g., `customer`) and verify it is denied.

**Acceptance Scenarios**:

1. **Given** a caller holds an authorized internal role with capability-graph read access, **When** they invoke the past-experience query tool, **Then** the query executes in read-only mode and returns results.
2. **Given** a caller holds a role without capability-graph read access, **When** they attempt to invoke the past-experience query tool, **Then** the system denies the request.

---

### Edge Cases

- What happens when a new issue description matches multiple capabilities or no capability at all?
- How does the system handle a resolved bug whose linked merge request cannot be found or has no changed files?
- What occurs when an extraction model returns a paraphrase instead of a verbatim quote from the source text?
- How should the system behave when all matching past bugs are still open (not resolved) or have `auto`-only root causes?
- What if external issue-tracker or source-control credentials are absent in local or offline environments?

---

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST map an incoming issue description or issue key to its affected enterprise capability in the capability catalog.
- **FR-002**: System MUST retrieve past resolved bugs associated with the affected capability and their linked fixing merge requests and changed files.
- **FR-003**: Users MUST be able to query for similar past issues and receive a ranked list ordered by capability match, symptom similarity, and recency, including a confidence indicator and a "what differs" comparison.
- **FR-004**: System MUST attach verifiable citations (`jira:`, `gitlab:`, `eakg:`) to every returned precedent item and MUST abstain when no resolved precedent exists.
- **FR-005**: System MUST extract root causes and prevention learnings from issue and merge request text and reject any candidate whose quoted source span does not appear verbatim in the source text.
- **FR-006**: System MUST track a review state (`auto` vs. `reviewed`) on extracted root causes and learnings, surfacing `auto` items with a "not reviewed" flag and permitting only `reviewed` items to be cited as confirmed root causes.
- **FR-007**: System MUST operate in strictly read-only mode (no writes to issue trackers or source control) and enforce role-based access control for the query capability.
- **FR-008**: System MUST run end-to-end against local synthetic fixtures with zero external credentials.

### Non-Functional Requirements

- **NFR-001**: System MUST return past-experience query results within 2 seconds on the local fixture dataset.
- **NFR-002**: System MUST contain zero personally identifiable information (PII) in fixtures, extracted nodes, or responses.
- **NFR-003**: System MUST preserve existing evaluation quality gates without lowering any threshold.
- **NFR-004**: System MUST isolate external issue-tracker and source-control access behind replaceable contracts so live adapters can be added later without changing domain logic.

### Key Entities *(include if feature involves data)*

- **Resolved Issue**: A past bug report that has reached a resolved state, carrying a key, summary, symptom description, resolution, timestamps, comments, and links to fixing changes.
- **Fix Merge Request**: A source-control merge request linked to a resolved issue, carrying a title, description, merge state, changed file paths, and review notes.
- **Capability**: An existing enterprise capability in the capability catalog that owns or exposes the files/operations affected by a fix.
- **Root Cause**: A concise diagnosis of why a resolved issue occurred, categorized and anchored by a verbatim source quote, source reference, and review state (`auto` or `reviewed`).
- **Learning**: A reusable lesson and prevention rule derived from a root cause and applied to a capability, anchored by a verbatim source quote, source reference, and review state.

---

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 100% of factual precedent items returned in evaluation cases include valid `jira:`, `gitlab:`, or `eakg:` citations, and 0% fabricate precedent on the abstention case.
- **SC-002**: 100% of stored root-cause and learning records pass verbatim-quote verification against their source text (0% ungrounded claims stored).
- **SC-003**: End-to-end demo and evaluation suite execute with zero external credentials and pass all existing and newly added evaluation gates without threshold reductions.
- **SC-004**: Authorized roles can query similar issues in under 2 seconds on local fixtures, while 100% of unauthorized-role attempts are denied.

---

## Dependencies & Constraints

### External Dependencies

- Existing enterprise capability catalog (for capability and application identity).
- Existing graph store and chat capabilities for storing relationships and assisting with text extraction.

### Business Constraints

- Read-only in v1: no automated issue updates, merge request comments, or auto-fix actions.
- Local-first: must work out of the box with zero external Jira or GitLab credentials.
- No PII in any synthetic fixture data or test cases.

---

## Out of Scope

The following are explicitly OUT OF SCOPE for this feature:

- Live Jira and GitLab API adapters and credential provisioning — deferred to a follow-up build behind the same contracts.
- Interactive review-queue UI or approval workflow for `auto`-extracted root causes — deferred until live data is connected; v1 uses a review-state flag only.
- CI/pipeline failure data and fuzzy `relatedTo` auto-merging across issues — deferred to keep v1 deterministic and high-precision.
- Any mutating actions (auto-fixes, creating tickets, posting MR comments) — violates v1 read-only constraint.

---

## Open Questions

1. **Q**: Does the production Jira instance have a dedicated structured root-cause or postmortem field that should take precedence over text extraction when live adapters are added?  
   **Status**: open  
   **Answer**: Deferred to live-adapter integration; v1 supports text extraction with quoted-source verification.

2. **Q**: How many historical resolved bugs exist per capability in production data (to size future human review load)?  
   **Status**: open  
   **Answer**: To be measured once live adapters are connected.

---

## Stakeholders & Reviewers

- **Product Owner**: LoanOps Platform Owner
- **Technical Lead**: LoanOps Architecture Lead
- **Other Stakeholders**: Engineering, Operations, Security/Governance

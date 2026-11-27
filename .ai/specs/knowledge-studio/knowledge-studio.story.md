# Knowledge Studio — Story

**Feature**: knowledge-studio  
**Created**: 2026-11-25  
**Status**: Approved  
**Original request**: Stage-based Knowledge Studio UI for ontology pipeline review, inspired by Talisman's Ontology Pipeline Studio; reuse existing semantic services.

## User Scenarios & Testing

### P1 — Review a vocabulary candidate with evidence

**As a** domain steward  
**I want** to open a candidate, see its definition and source quotes, and approve or reject it with a reason  
**So that** only evidence-backed terms enter the controlled vocabulary

**Independent test**: Open Studio → Vocabulary → select pending term → open evidence → Approve. Candidate status becomes approved; history records reviewer and time.

**Acceptance**:

1. **Given** a domain with pending vocabulary candidates  
   **When** the steward opens the Vocabulary stage  
   **Then** candidates list with status, confidence, evidence count, and proposer
2. **Given** a selected candidate with evidence  
   **When** the steward opens evidence  
   **Then** quotes and page references are visible
3. **Given** a pending candidate and a valid review credential  
   **When** the steward rejects with a reason  
   **Then** status is rejected and the reason is in history

### P1 — Walk the pipeline stages without rebuilding discovery

**As a** knowledge engineer  
**I want** stages for sources, vocabulary, metadata, taxonomy, thesaurus, ontology, graph, RDF, validation, and releases  
**So that** I follow the same order as the ontology pipeline method

**Independent test**: Open Studio → click each stage → each loads without error for a known domain.

**Acceptance**:

1. **Given** Studio is open  
   **When** the engineer selects each stage in order  
   **Then** each stage shows its content or an empty-state message
2. **Given** an earlier layer has no approved terms  
   **When** a later stage is selected  
   **Then** an advisory hint appears; the stage is still usable

### P1 — Inspect the knowledge graph with provenance

**As a** steward  
**I want** to explore entities and relationships visually and see where a fact came from  
**So that** I can trust or challenge extracted relationships

**Independent test**: Open Graph → click a fact edge → inspector shows page id and quote hash.

**Acceptance**:

1. **Given** a domain with extracted relation facts  
   **When** the steward opens Graph  
   **Then** nodes and edges render and can be panned/zoomed
2. **Given** a fact edge with provenance  
   **When** the steward selects it  
   **Then** evidence fields (page, quote hash, ontology version) are shown

### P2 — Export RDF and check validation before publish

**As a** steward  
**I want** to view Turtle for a draft or release and see SHACL / validation status  
**So that** I know why publish may be blocked

**Independent test**: Open RDF → select draft → copy Turtle; open Validation → see matrix rows; attempt Publish when blocked → error explains why.

### P2 — Publish, diff, and roll back a release

**As a** domain owner  
**I want** to publish an approved pack, compare versions, and roll back if needed  
**So that** versioned packs stay governed

**Independent test**: With approved candidates and passing validation, Publish → new version active → Diff against previous → Rollback restores prior active version.

### P3 — Trigger discovery and AI assist without auto-approve

**As a** steward  
**I want** to start a layer discovery run or AI assist manually  
**So that** new proposals appear for review without silent approval

**Independent test**: Sources → Run discovery for vocabulary → run appears queued; Governance → Run assist → proposals only, nothing approved.

## Edge Cases

- What happens when two stewards decide the same candidate (revision conflict)?
- What if the agent API is unreachable?
- What if a release has no Turtle stored?
- What if the graph has thousands of nodes — does focus/depth trim the view?
- What if reject is submitted without a reason?

## Requirements

### Functional

- **FR-001**: Studio replaces the Eval portal Semantics and Ontology tabs with one Knowledge Studio entry.
- **FR-002**: Stage bar covers Sources, Vocabulary, Metadata, Taxonomy, Thesaurus, Ontology, Graph, RDF, Validation, Releases.
- **FR-003**: Shared candidate review supports approve, reject (reason required), defer, modify, and merge-into for duplicates.
- **FR-004**: Evidence and decision history are visible for any candidate.
- **FR-005**: Sources stage shows crawl/page provenance and can start per-layer discovery.
- **FR-006**: Taxonomy stage shows hierarchy and unplaced approved terms.
- **FR-007**: Graph stage shows entities/relationships with provenance on fact edges.
- **FR-008**: RDF stage shows draft or release serialization with copy/download and SHACL badge.
- **FR-009**: Validation stage shows the validation matrix, SHACL detail, and competency-question evaluation.
- **FR-010**: Releases stage lists versions, diffs, publish, rollback, governance owners, changelog, and manual assist.
- **FR-011**: Decisions always use revision checks; conflicts force a reload.
- **FR-012**: Assist and discovery never auto-approve or auto-publish.

### Non-Functional

- **NFR-001**: Reuse existing semantic APIs; only add read-only release list, artifact, and graph endpoints.
- **NFR-002**: No new environment variables or external providers.
- **NFR-003**: Synthetic data only in tests; no PII.
- **NFR-004**: Studio remains usable when the API is down (clear empty/error state).

### Key Entities

- **Domain**: Named semantic workspace (e.g. escrow).
- **Candidate**: Proposed term, field, edge, or axiom awaiting review.
- **Release**: Versioned published pack with Turtle and validation report.
- **Fact edge**: Extracted relationship with provenance.

## Success Criteria

- **SC-001**: Steward can complete a pending-candidate review with evidence visible in under two minutes.
- **SC-002**: Graph inspector shows provenance for every fact edge returned by the graph endpoint.
- **SC-003**: Publish remains blocked when validation fails; UI surfaces the blocking reason.
- **SC-004**: Semantics and Ontology tabs are gone; Studio is the single entry.

## Out of Scope

- Authoring new ontology content from scratch in a browser form (beyond competency-question add and candidate modify/merge).
- Live SPARQL query editor in the browser.
- New vector or LLM providers.
- Auto-cascade between layers.
- Mobile-first layout.

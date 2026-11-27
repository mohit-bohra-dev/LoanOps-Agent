# Feature Specification: Vocabulary Multi-Source

**Feature Branch**: `feat/vocabulary-multi-source`  
**Created**: 2026-11-26  
**Status**: Draft  
**Parent**: [SOP Semantic Foundation](../sop-semantic-foundation/README.md) (ADR-036)  
**Input**: User description: "Delta on the governed vocabulary layer: improve candidate precision, generalize evidence across source families, treat code/API identifiers as corroborating evidence, and add missing review actions — without building a second vocabulary platform."

---

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Higher-quality vocabulary review queue (Priority: P1)

As a knowledge steward, I want the vocabulary discovery run to surface a ranked, capped list of high-termhood candidates from SOP content — with nested-term hints and faithfulness checks on AI suggestions — so that my review queue is precise enough to approve a release instead of drowning in noise.

**Why this priority**: Escrow pilot baselines show very low vocabulary precision and high duplicate rate. Without a usable queue, every later multi-source extension makes review worse. P1 alone is a viable MVP.

**Independent Test**: Run vocabulary discovery on the escrow pilot corpus with scoring and queue cap enabled; compare report-only precision@K and evidence-validity against the prior baseline; confirm nested-term hints appear as proposed broader suggestions and that AI labels not present in their evidence quote are flagged and ranked lower.

**Acceptance Scenarios**:

1. **Given** a domain with crawled SOP sections, **When** a steward runs vocabulary discovery, **Then** each candidate carries raw ranking signals and a scoring version, and the number of newly proposed candidates does not exceed the configured queue cap.
2. **Given** AI extraction proposes a preferred label that does not appear in its cited quote, **When** candidates are written, **Then** the candidate is marked as label-generated and ranked below extractive candidates with the same occurrence profile.
3. **Given** a multi-word term that contains a shorter domain term, **When** discovery completes, **Then** a proposed broader/narrower hint links the pair for taxonomy review (proposed only; not auto-approved).
4. **Given** a small dual-annotator gold set with graded labels (term / near-term / not), **When** baselines are computed, **Then** precision@50, precision@100, and evidence-validity are reported without changing any existing eval gate threshold.

---

### User Story 2 - Stable matching across identifier spellings (Priority: P2)

As a knowledge steward, I want identifier-style labels (camelCase, snake_case, and similar) to match the same concept as their human-readable forms, and I want every candidate to record how it was extracted, so that re-runs and prompt changes do not silently create uncontrolled duplicates or hide model/version provenance.

**Why this priority**: Without identifier-aware matching, code and API evidence cannot join SOP vocabulary. Provenance on extraction method is required before trust in AI vs structural candidates.

**Independent Test**: Submit the same concept as a human phrase and as an identifier form; confirm they normalize to one match key. Change the extraction prompt version and confirm the AI cache is invalidated and the candidate records the new extraction metadata. Confirm prior approve/reject decisions remain attached after the match-key migration.

**Acceptance Scenarios**:

1. **Given** source forms `EscrowDeficiency` and `escrow deficiency`, **When** candidates are normalized for matching, **Then** they share one match key while each original source form is preserved.
2. **Given** an existing approved or rejected decision on a concept, **When** identifier-aware normalization is enabled, **Then** that decision remains attached to the same concept identity (no orphaned history).
3. **Given** an AI extraction run, **When** a candidate is written, **Then** reviewers can see extractor identity, prompt version, model identity, and run identity.
4. **Given** a prompt version change for the same section text, **When** discovery re-runs, **Then** the system does not reuse a stale AI cache entry from the prior prompt version.

---

### User Story 3 - Evidence from any registered source family (Priority: P3)

As a knowledge steward, I want every candidate occurrence to cite a general source location (not only a document page), and I want deleted or revoked sources to mark evidence stale without erasing review history, so that code, API, and future adapters can support the same audit trail.

**Why this priority**: Unlocks structured-source corroboration; without a generalized locator, Roslyn/OpenAPI evidence cannot be stored consistently.

**Independent Test**: Persist one SOP occurrence and one non-document occurrence on the same candidate; open the candidate in review and see both locators; revoke access to one source and confirm evidence is stale while prior decisions remain.

**Acceptance Scenarios**:

1. **Given** a candidate found in both a document section and a structured source, **When** a steward opens the candidate, **Then** each occurrence shows source family, source identity, version, and location detail appropriate to that family.
2. **Given** legacy document-only evidence, **When** candidates are loaded, **Then** they remain readable without a migration rewrite of every historical row.
3. **Given** a source is deleted or access is revoked, **When** the steward views affected candidates, **Then** those occurrences are marked unavailable/stale and past approve/reject history is still visible.
4. **Given** a previously rejected term gains evidence from several distinct sources, **When** discovery re-runs, **Then** resurfacing uses distinct-source growth (not document-page count alone).

---

### User Story 4 - Code and API names as evidence, not noise (Priority: P4)

As a knowledge steward, I want application and API identifiers to corroborate existing vocabulary concepts (as hidden search variants) by default, becoming standalone candidates only when unmatched and sufficiently term-like, so that enterprise engineering sources improve coverage without flooding the queue.

**Why this priority**: Multi-source discovery without an "evidence-first" policy recreates the precision problem at larger scale.

**Independent Test**: Run structured extraction against a known application/API corpus for a domain with an approved pack; confirm matched identifiers attach as variants/evidence; unmatched low-score identifiers are dropped; enum-like closed lists appear as allowed-value proposals for metadata review.

**Acceptance Scenarios**:

1. **Given** an identifier that matches an approved concept after normalization, **When** structured extraction runs, **Then** the identifier is attached as corroborating evidence and a hidden search variant — not as a new preferred-term candidate.
2. **Given** an unmatched identifier that fails the termhood/queue filters, **When** extraction completes, **Then** it does not appear in the steward review queue.
3. **Given** generated, test-only, or boilerplate symbols, **When** extraction runs, **Then** they are excluded or heavily down-ranked.
4. **Given** a closed enum or code list in an API schema, **When** extraction runs, **Then** values are proposed as allowed-value candidates for the metadata layer (proposed only).

---

### User Story 5 - Split and alt-label review actions (Priority: P5)

As a knowledge steward, I want to split one ambiguous label into multiple meanings and to attach a candidate as an alternative label on an existing concept, and I want duplicate suggestions to remain suggestions (never silent merges), so that governance matches real terminology work.

**Why this priority**: Completes the review action set called out by terminology practice; depends on a usable queue (P1) but delivers distinct steward value.

**Independent Test**: From the existing review workspace, perform split and add-as-alt-label on fixtures; confirm audit history records actor, prior/new state, and reason; confirm similarity suggestions still require explicit confirmation.

**Acceptance Scenarios**:

1. **Given** one label that represents two meanings with divergent evidence, **When** the steward splits the candidate, **Then** two reviewable concepts exist with evidence partitioned as the steward directed, and the action is audited.
2. **Given** a candidate that is a synonym of an approved concept, **When** the steward chooses "add as alternative label", **Then** the approved concept gains that alternative label and the candidate is closed as merged/attached — without inventing a second preferred term.
3. **Given** two similar labels, **When** the system suggests a duplicate, **Then** no merge occurs until the steward confirms.

---

### Edge Cases

- What happens when the queue cap would drop a rare but high-authority term that appears in only one SOP?
- How does the system behave when AI self-verification disagrees with the first extraction pass?
- What occurs when identifier-aware normalization would collide two previously distinct signatures that already have conflicting decisions?
- How should the system behave when structured extraction returns thousands of unmatched identifiers for a domain with a thin approved pack?
- What if embedding/chat providers are unavailable during few-shot retrieval or self-verification — does structural scoring still produce a usable queue?
- What happens when evidence from a revoked source was the only support for an approved definition?
- How does split behave when the steward cannot decide how to partition overlapping quotes?
- What if graded gold annotators disagree (term vs near-term) on a large share of the sample?

---

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST rank vocabulary candidates using corpus-level termhood signals (including multi-word nesting and contrast against other crawled spaces) and MUST store the raw signal values with a scoring version on each candidate.
- **FR-002**: System MUST cap the number of newly proposed vocabulary candidates per discovery run according to a configured limit.
- **FR-003**: System MUST treat AI-suggested preferred labels that are not present in their cited evidence quote as lower trust (flagged and down-ranked) relative to extractive labels.
- **FR-004**: System MUST support AI extraction with domain few-shot examples drawn from the domain's approved and rejected vocabulary, plus a self-verification step before proposal.
- **FR-005**: System MUST propose nested-term broader/narrower hints as proposed-only suggestions for taxonomy review.
- **FR-006**: System MUST report precision@K (at least K=50 and K=100) and evidence-validity against a dual-annotator graded gold set without lowering existing evaluation gate thresholds.
- **FR-007**: System MUST normalize identifier-style and phrase-style source forms to a shared match key while preserving every original source form.
- **FR-008**: System MUST migrate or remap existing concept identities so prior review decisions remain attached after identifier-aware normalization.
- **FR-009**: System MUST record extraction provenance (method, extractor/prompt version, model identity, run identity) on candidates produced by AI or structural extractors.
- **FR-010**: System MUST invalidate AI extraction caches when the prompt version changes for the same source text.
- **FR-011**: System MUST represent candidate evidence with a source-family-agnostic locator (source family, identity, version, location) while remaining able to read legacy document-page evidence.
- **FR-012**: System MUST mark evidence stale/unavailable when a source is deleted or access is revoked, without erasing review history.
- **FR-013**: System MUST measure evidence growth for reject-resurface rules by distinct sources, not document pages alone.
- **FR-014**: System MUST attach matching code/API identifiers as corroborating evidence and hidden search variants on existing concepts by default.
- **FR-015**: System MUST create standalone vocabulary candidates from structured identifiers only when unmatched and above termhood/queue filters; MUST exclude or down-rank generated, test-only, and boilerplate symbols.
- **FR-016**: System MUST propose closed enum/code-list values as allowed-value candidates for metadata review (proposed only).
- **FR-017**: System MUST document how structured sources are assigned to a vocabulary domain [NEEDS CLARIFICATION: exact mapping rule — registry tag, path heuristic, or steward-selected domain at run time?].
- **FR-018**: Users MUST be able to split one candidate into multiple meanings with audited evidence partition.
- **FR-019**: Users MUST be able to attach a candidate as an alternative label to an existing approved concept via an explicit review action.
- **FR-020**: System MUST never auto-merge candidates based on similarity; duplicate suggestions remain unreviewed until a steward acts.
- **FR-021**: Deferred — System MUST redact personal/customer data and respect source authorization before sending content to extraction models when non-document enterprise sources are enabled [NEEDS CLARIFICATION: which source classifications require local-only models?].

### Non-Functional Requirements

- **NFR-001**: Discovery MUST remain usable when AI providers fail (structural termhood path still produces a capped ranked queue).
- **NFR-002**: Duplicate suggestion lookup MUST scale beyond pairwise in-memory comparison of all labels once structured sources are enabled (steward-facing latency acceptable for interactive review of a single domain).
- **NFR-003**: Changes MUST remain backward compatible with existing semantic pack consumers and the existing review workspace.
- **NFR-004**: No existing evaluation gate threshold may be lowered; new metrics start report-only until baselines exist.
- **NFR-005**: No second vocabulary platform, separate review workspace, or replacement of the governed semantic pack lifecycle.
- **NFR-006**: New external source families (issue trackers, databases, spreadsheets) MUST NOT ship without approved access brokers and privacy controls.

### Key Entities

- **Candidate term**: A term-like expression discovered from one or more sources, not yet (or no longer) authoritative; carries source forms, match key, ranking signals, provenance, and review status.
- **Evidence occurrence**: One cited location supporting a candidate; identifies the source family, source identity/version, and a locator suitable for navigation.
- **Approved concept**: A steward-approved vocabulary concept with preferred label, alternative labels, optional hidden search variants, and definition — published in a versioned vocabulary release.
- **Ranking signal set**: The stored raw features and scoring version used to prioritize human review (not an approval decision).
- **Extraction run**: A single discovery execution with identity, extractor/prompt/model versions, and the set of proposals it produced.
- **Gold judgment**: An expert label (term / near-term / not) on a candidate or term for evaluation, with annotator identity for agreement measurement.
- **Nested-term hint**: A proposed broader/narrower relationship suggested by nesting of multi-word terms; never auto-approved.
- **Review decision**: An audited steward action (approve, reject, defer, merge/attach alt-label, split, modify, comment) with actor, time, prior/new state, and reason.

---

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: On the escrow (or successor) pilot gold set, report-only precision@50 is at least 2× the structural-only baseline recorded for vocabulary precision in the SOP semantic foundation pilot report (baseline ~0.057), without changing gate thresholds.
- **SC-002**: Evidence-validity (share of sampled candidates whose cited quote/locator resolves in the registered source) is ≥95% on the evaluation sample.
- **SC-003**: Dual-annotator agreement on the graded gold set is measured and published with the baseline report (target Cohen's κ ≥ 0.6 or explicit documented disagreement analysis if below).
- **SC-004**: 100% of AI-proposed candidates in a sample run either have preferred label text attested in the cited quote or are explicitly flagged label-generated.
- **SC-005**: After identifier-aware normalization rollout, spot-check of previously decided concepts shows 0 orphaned decisions attributable to match-key remapping.
- **SC-006**: Stewards can complete split and add-as-alt-label on a fixture domain in the existing review workspace without a separate tool.
- **SC-007**: Enabling Roslyn/OpenAPI corroboration on a domain with an approved pack does not increase newly proposed preferred-term candidates above the configured queue cap.

---

## Dependencies & Constraints

### External Dependencies

- Existing governed semantic foundation (vocabulary layer, review workspace, versioned pack publish) — this feature is a delta, not a replacement.
- Registered document crawl for SOP spaces (contrastive scoring needs other crawled spaces).
- Existing application/API extraction outputs for structured corroboration.
- Domain stewards available for dual annotation of the gold set.

### Business Constraints

- Human approval remains mandatory before vocabulary meaning is authoritative.
- Eval gates are sacred: report-only metrics first; no threshold lowering.
- Provider/abstraction and local-first constraints of the platform apply; new enterprise connectors need explicit approval.
- Research literature informs design; ACTER or other public ATE benchmark scores are not LoanOps acceptance targets.

---

## Security & Privacy Considerations

### Privacy Considerations

- What user data is collected? Evidence quotes and structured metadata from registered enterprise sources; must avoid unnecessary customer-level row/cell data.
- How long is data retained? Follow existing semantic proposal/decision and pack retention; stale evidence retained for audit after source revoke.
- Who has access to the data? Same steward/reviewer roles as today's vocabulary review; candidate vs approved access remains separable where already configured.
- Are there regulatory requirements? Source authorization and model/data-processing policy must be respected before sending content to external models (especially deferred JIRA/DB/spreadsheet sources).

---

## Out of Scope

The following are explicitly OUT OF SCOPE for this feature:

- Building a second knowledge-graph or vocabulary platform — must extend the existing governed layer.
- Replacing or duplicating the existing review workspace with a new "Candidate Vocabulary Review" product surface.
- Automatically approving, merging, or publishing AI-generated candidates.
- Fine-tuned token/span tagging models or large labeled ATE corpora as a delivery requirement.
- Synthetic training corpora for term extractors.
- Keyword extractors (RAKE/YAKE/etc.) as the primary candidate generators.
- Qdrant or reintroduction of removed vector backends.
- A new standalone CLI module tree for vocabulary.
- JIRA, database catalog, and spreadsheet adapters (deferred until providers, brokers, and PII controls are approved).
- Training a supervised termhood classifier before ~500 steward decisions exist (later follow-on).
- Changing ACTER or other public benchmark scores into LoanOps gates.

These may be considered for future iterations under separate approvals.

---

## Open Questions

1. **Q**: How is a structured source (application repo, API spec) assigned to a vocabulary domain at run time?  
   **Status**: answered  
   **Answer**: Pipeline params `repository_ids` (allow-list) and optional `domain_source_rule` (repository_id prefix). Symbols live in `semantic.structured_index.{domain}`. Unmatched preferred-term creation requires `allow_unmatched_structured` and a non-empty approved pack.

2. **Q**: Which source classifications, if any, must use only local models when AI extraction is enabled?  
   **Status**: open  
   **Answer**:

3. **Q**: Exact queue-cap default per domain size (fixed N vs function of section count)?  
   **Status**: open  
   **Answer**:

4. **Q**: When normalization remapping finds two prior signatures with conflicting decisions, what is the steward-facing resolution path?  
   **Status**: open  
   **Answer**:

---

## Stakeholders & Reviewers

- **Product Owner**: LoanOps semantic foundation owner
- **Technical Lead**: EAKG / semantic pipeline maintainers
- **Other Stakeholders**: Domain stewards (escrow pilot), Safety/PII reviewers (for deferred sources)

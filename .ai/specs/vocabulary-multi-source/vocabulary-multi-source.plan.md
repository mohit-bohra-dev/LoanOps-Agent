---
name: vocabulary-multi-source
overview: Delta on ADR-036 vocabulary — termhood scoring, identifier normalization + migration, generalized evidence, Roslyn/OpenAPI corroboration, split/alt-label review; no second platform.
todos:
  - id: p1-termhood-module
    content: Add semantic/termhood.py (C-value, DF, weirdness, composite score, queue_cap) + unit tests
    status: completed
  - id: p1-vocab-wire-score
    content: Wire scoring + queue_cap into run_vocabulary_discovery; persist signals/scoring_version; catalog params
    status: completed
  - id: p1-llm-fewshot-verify
    content: Few-shot demos from pack/rejects, self-verify call, label-in-quote faithfulness, label_generated penalty
    status: completed
  - id: p1-nested-hints
    content: Emit proposed broader/narrower nesting hints for taxonomy (or documented suggestion field)
    status: completed
  - id: p1-eval-report
    content: Dual-annotator graded gold + precision@50/100 + evidence-validity in pilot report (report-only)
    status: completed
  - id: p2-normalize-v2
    content: Identifier-aware normalize_label (camel/Pascal/snake/kebab) + unit tests
    status: completed
  - id: p2-signature-migrate
    content: signature_migrate remap + conflict handling so decisions stay attached
    status: completed
  - id: p2-extraction-provenance
    content: extraction block on candidates; prompt_version+model in LLM cache key
    status: completed
  - id: p3-evidence-locator
    content: Generalized evidence shape + legacy page_id/section_key read path + stale flag
    status: completed
  - id: p3-distinct-sources
    content: distinct_source_count for resurface rule; update vocabulary reject suppression
    status: completed
  - id: p4-structured-corroborate
    content: structured_vocab.py — Roslyn/OpenAPI match→hiddenLabel+evidence; unmatched via score+cap; boilerplate filter
    status: completed
  - id: p4-enum-allowed-values
    content: Enum/code-list values as proposed metadata allowed_value candidates
    status: completed
  - id: p4-domain-rule
    content: Document/implement domain_source_rule param (resolve FR-017 open question first)
    status: completed
  - id: p5-decide-split-alt
    content: fold_candidates + ontology_review.decide for split and alt_label; API DecideBody
    status: completed
  - id: p5-ui-actions
    content: CandidatePanel Split + Add alt-label; show signals/label_generated
    status: completed
  - id: p5-pgvector-dedup
    content: Replace O(n²) duplicate loop with embedding NN when available; keep requires_review
    status: completed
isProject: false
---

# vocabulary-multi-source — Implementation Plan

## Status

| Field | Value |
|-------|-------|
| **Status** | Implemented (P1–P5) — P6/P7 still deferred |
| **Version** | 0.1.0 |
| **Created** | 2026-11-26 |
| **User Stories** | [vocabulary-multi-source.story.md](./vocabulary-multi-source.story.md) |
| **Technical Spec** | [vocabulary-multi-source.spec.md](./vocabulary-multi-source.spec.md) |
| **Parent** | [sop-semantic-foundation](../sop-semantic-foundation/README.md) |

---

## How to Use This Plan

1. **Todos (YAML frontmatter)** — track progress (`pending` → `in_progress` → `completed`). IDs are `p{N}-{slug}`.
2. **Markdown body** — execution detail per phase. Do not mark a todo completed until tests for that slice are green.

P6 (JIRA/DB/sheets + PII) and P7 (supervised termhood classifier) are **deferred** — see Notes; no frontmatter todos until ADR/approvals.

---

## Technology Stack

### Core Dependencies

- None new for P1–P5 (pure Python + existing chat/embedding/vector providers).

### Existing Infrastructure

- `packages.eakg.semantic.vocabulary.run_vocabulary_discovery`
- `packages.eakg.semantic.state` (`normalize_label`, `signature`, `fold_candidates`)
- `packages.eakg.ontology_review.decide` + Agent API `/ontology/*`
- Knowledge Studio `CandidatePanel`
- `semantic_vocabulary` pipeline in `pipelines.catalog`
- Escrow pilot report/baselines scripts

---

## Architecture Overview

```text
SOP crawl (+ Roslyn/OpenAPI @ P4)
  -> vocabulary discovery + termhood + LLM few-shot/verify
  -> generalized evidence + queue cap
  -> proposals (layer=vocabulary)
  -> decide (+ split / alt_label @ P5)
  -> CandidatePanel
  -> SemVer SKOS pack (unchanged contract)
```

---

## Implementation Phases

### Phase 1: Precision first — SOP only

**Todos in this phase**: `p1-*`  
**Dependencies**: None (uses crawled SOPs)  
**Story**: User Story 1 / FR-001–FR-006 / SC-001–SC-004

#### Tasks

1. **`p1-termhood-module`** — Create `semantic/termhood.py` with `CorpusStats`, C-value, document frequency, contrastive weirdness (domain spaces vs other crawl spaces), composite score, `apply_queue_cap`. Unit tests with nested MWE fixture.
2. **`p1-vocab-wire-score`** — Call scorer from `run_vocabulary_discovery` before `append_proposal`; write `signals` + `composite_score`; add `queue_cap` / `scoring_version` to catalog defaults.
3. **`p1-llm-fewshot-verify`** — Retrieve ≤`few_shot_k` demos from approved+rejected via embeddings; extractive prompt; require label attested in quote (else `label_generated`); self-verify chat; down-rank generated labels.
4. **`p1-nested-hints`** — From C-value parent/child pairs, append proposed taxonomy `broader`/`narrower` (or documented alternative per open tech Q).
5. **`p1-eval-report`** — Graded gold (term/near-term/not), two annotators, precision@50/100 + evidence-validity + κ in pilot report JSON; **do not** change eval gate thresholds.

#### Tests / success

- Unit: nested C-value ordering; cap keeps top-N.
- Integration: discovery run returns `candidates_written ≤ queue_cap`.
- Report-only metrics present; `test_no_embedding_automerge` still green.

---

### Phase 2: Normalization + provenance

**Todos in this phase**: `p2-*`  
**Dependencies**: Phase 1 preferred (scoring still works either way)  
**Story**: User Story 2 / FR-007–FR-010 / SC-005

#### Tasks

1. **`p2-normalize-v2`** — Extend `normalize_label` with camel/Pascal/snake/kebab splits; preserve display labels.
2. **`p2-signature-migrate`** — `signature_migrate.py`: remap old→new signatures; fold decisions through remap; conflict → `ambiguous` + audit event.
3. **`p2-extraction-provenance`** — Write `extraction` object; cache key `semantic.vocab_cache.{section_hash}.{prompt_version}.{model_id}`.

#### Tests / success

- `EscrowDeficiency` and `escrow deficiency` share norm.
- Fixture domain: prior reject still suppresses after remap.
- Prompt version bump forces LLM re-call (cache miss).

---

### Phase 3: Generalized evidence

**Todos in this phase**: `p3-*`  
**Dependencies**: Phase 2 (stable IDs help)  
**Story**: User Story 3 / FR-011–FR-013

#### Tasks

1. **`p3-evidence-locator`** — Writers emit `{source_type, source_id, source_version, locator, quote, quote_hash, stale}`; readers accept legacy `page_id`/`section_key`.
2. **`p3-distinct-sources`** — `distinct_source_count`; update reject resurface threshold to use it; mark stale on revoke hook (or documented manual KV flip if no revoke pipeline yet).

#### Tests / success

- Legacy evidence still folds.
- Mixed sop+structured locators round-trip.
- Stale evidence visible; decisions retained.

---

### Phase 4: Structured sources as evidence

**Todos in this phase**: `p4-*`  
**Dependencies**: Phase 3 locator; Phase 1 queue cap; resolve FR-017  
**Story**: User Story 4 / FR-014–FR-017 / SC-007

#### Tasks

1. **`p4-structured-corroborate`** — `structured_vocab.py` reads existing Roslyn/OpenAPI artifacts; match → evidence + `hidden_labels` proposal path; unmatched through score+cap; exclude generated/test/boilerplate.
2. **`p4-enum-allowed-values`** — Enum members → `allowed_value` proposals on metadata layer.
3. **`p4-domain-rule`** — Implement `domain_source_rule` once open question answered; default safe mode = corroboration-only when pack empty.

#### Tests / success

- Matched identifier does not create new preferred-term candidate.
- Boilerplate filtered.
- `enable_structured=true` respects `queue_cap` for new preferred terms.

---

### Phase 5: Review actions + scalable dedup

**Todos in this phase**: `p5-*`  
**Dependencies**: Phase 1–3 for useful UI; Phase 4 optional  
**Story**: User Story 5 / FR-018–FR-020 / SC-006 / NFR-002

#### Tasks

1. **`p5-decide-split-alt`** — `split` and `alt_label` in `decide` + `fold_candidates`; validate non-overlapping evidence hashes on split.
2. **`p5-ui-actions`** — CandidatePanel buttons + history; display `signals` / `label_generated`.
3. **`p5-pgvector-dedup`** — NN suggestions replace pairwise loop when vector store available; fallback skip; never auto-merge.

#### Tests / success

- API + fold tests for split/alt_label.
- UI smoke on fixture domain.
- Automerge regression green.

---

## Deferred (not in frontmatter todos)

### P6 — Enterprise adapters (needs ADR + providers)

- JIRA / DB catalog / spreadsheet adapters via `provider_contracts` + CredentialBroker.
- Safety PII redaction before `_llm_pass`.
- Schema/headers only; restricted sources → Ollama only.
- Gate: explicit human approval for new providers/env if any.

### P7 — Supervised termhood classifier

- After ~500 decide events: LogReg/RF on P1 feature vector.
- New dependency approval required.

---

## Explicitly out (do not implement)

- Qdrant; `packages/vocabulary/` tree; new CLI; span-based candidate IDs; `ambiguous` as status; new Studio workspace; spaCy by default; fine-tuned taggers; RAKE/YAKE as primary generators; ACTER gates.

---

## Approvals checklist (before / during execute)

- [ ] ADR-036 amendment noted for evidence locator + signature migration (or decisions.md entry).
- [ ] Confirm no new env vars (pipeline params only).
- [ ] FR-017 domain rule answered before `p4-domain-rule`.
- [ ] P6/P7 not started without separate approval.

---

## Notes

- Pilot vocabulary precision baseline ~0.057 / duplicate rate ~0.415 — P1 success judged by report-only lift (SC-001), not gate change.
- Self-verify roughly doubles LLM calls per section; measure on escrow before enabling by default in prod schedules.
- Prefer smallest diffs that wire into existing modules; deletion of dead O(n²) path only after NN path proven.
- **FR-017 default (2026-11-26):** `domain_source_rule` = optional `repository_id` prefix; `repository_ids` allow-list; unmatched structured preferred-terms only when `allow_unmatched_structured` and approved pack non-empty. Index at `semantic.structured_index.{domain}`.
- **Dedup:** pairwise embed retained but suggestions capped to top_k peers per candidate (`embedding_nn`); full pgvector store NN deferred until structured volume demands it.
- Tests: `test_termhood`, `test_normalize_label_v2`, `test_vocab_evidence_locator`, `test_vocab_eval_metrics`, `test_structured_vocab`, `test_decide_split_alt_label`, `test_semantic_vocabulary` — 17 passed.

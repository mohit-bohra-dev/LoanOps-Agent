# Technical Specification: Vocabulary Multi-Source

**Related User Stories**: [vocabulary-multi-source.story.md](./vocabulary-multi-source.story.md)  
**Parent**: [sop-semantic-foundation](../sop-semantic-foundation/README.md) (ADR-036)  
**Created**: 2026-11-26  
**Status**: Draft  
**Version**: 0.1.0

---

## Overview

This document describes **HOW** to implement the delta defined in [vocabulary-multi-source.story.md](./vocabulary-multi-source.story.md).

**Purpose**: Extend the existing ADR-036 vocabulary layer — not a second platform — with termhood scoring, identifier-aware normalization + signature migration, generalized evidence locators, structured-source corroboration (Roslyn/OpenAPI), and missing review actions (`split`, explicit alt-label attach). LLM prompting follows ACM Computing Surveys findings (doi:10.1145/3787584): few-shot domain demos, extractive-only labels, self-verification, faithfulness to source spans.

**Audience**: EAKG / semantic pipeline maintainers, Knowledge Studio UI owners, reviewers of ADR amendments.

**Non-goals (technical)**: new `packages/vocabulary/` tree; new CLI; Qdrant; spaCy dependency (default); fine-tuned taggers; JIRA/DB/sheet adapters (P6 deferred).

---

## Architecture

### High-Level Architecture

Reuse `semantic_vocabulary` pipeline entry → `run_vocabulary_discovery` → `append_proposal` / event-sourced `fold_candidates` → Knowledge Studio `CandidatePanel` → SemVer SKOS pack via `semantic/release.py`. Add scoring, normalization, evidence, structured corroboration, and decide actions as **in-place extensions** of those modules.

```text
Crawled SOPs (+ later Roslyn/OpenAPI artifacts)
        |
        v
 run_vocabulary_discovery (extended)
   structural candidates
   + statistical termhood (C-value, DF, weirdness)
   + LLM few-shot + self-verify + faithfulness gate
   + queue cap by composite score
        |
        v
 SemanticCandidate proposals (layer=vocabulary)
   + signals{} + extraction{} + generalized evidence
        |
        v
 ontology_review.decide (+ split, alt_label)
        |
        v
 CandidatePanel (existing) + action buttons
        |
        v
 semantic pack SemVer / SKOS (unchanged publish contract)
```

### Component Design

#### TermhoodScorer

**Purpose**: Compute and attach ranking features; produce a composite score used only for prioritization and queue capping (FR-001, FR-002).

**Responsibilities**:
- Tokenize candidate labels into word n-grams (1–4) after `normalize_label`.
- Compute C-value for multi-word terms; document frequency; source-family count; contrastive weirdness vs other crawled spaces.
- Persist raw features + `scoring_version` on each candidate dict.
- Rank and truncate to `queue_cap` before `append_proposal`.

**Interfaces**:
```python
def score_candidates(
    candidates: list[dict[str, Any]],
    *,
    corpus_stats: CorpusStats,
    scoring_version: str = "termhood-v1",
) -> list[dict[str, Any]]:
    """Mutate/return candidates with signals + composite_score. O(N log N) sort."""

def apply_queue_cap(
    scored: list[dict[str, Any]], *, queue_cap: int
) -> list[dict[str, Any]]:
    """Keep top queue_cap by composite_score; stable tie-break by signature."""
```

**Dependencies**: `normalize_label` (shared); crawl manifest / section texts for corpus stats; no new provider.

---

#### LlmVocabExtract (extended `_llm_pass`)

**Purpose**: Evidence-grounded AI proposals with few-shot + self-verification (FR-003, FR-004, FR-009, FR-010).

**Responsibilities**:
- Retrieve up to K few-shot demos from approved pack + rejected list via embedding similarity to section text (pgvector or in-memory embed of labels/definitions).
- Extractive-only system prompt; require `quote` verbatim and `pref_label` attested in quote.
- Second verification call per candidate: `{term, quote, section}` → `{accept: bool, reason}`.
- Cache key includes `section_hash` **and** `prompt_version` (and model id).
- Write `extraction` block and `label_generated` flag.

**Dependencies**: `get_chat_provider()`, `get_embedding_provider()`, artifact store KV cache, active pack reader.

---

#### NormalizeLabel (extended)

**Purpose**: Shared match key for phrase and identifier forms (FR-007, FR-008).

**Responsibilities**:
- Split camelCase / PascalCase / snake_case / kebab-case before lowercasing and non-alnum collapse.
- Preserve original `sourceForm` / `label` display strings unchanged.
- Emit migration map old_signature → new_signature for existing proposals/decisions.

---

#### EvidenceLocator

**Purpose**: Source-family-agnostic occurrence records (FR-011–FR-013).

**Responsibilities**:
- Canonical evidence dict with `source_type`, `source_id`, `source_version`, `locator`, optional offsets, `stale`.
- Back-compat: synthesize locator from legacy `page_id` / `section_key` / `quote` on read.
- Distinct-source counting for resurface rules.

---

#### StructuredCorroboration

**Purpose**: Roslyn + OpenAPI → hiddenLabels / evidence; rare standalone candidates (FR-014–FR-017).

**Responsibilities**:
- Read existing engineering/OpenAPI artifacts from artifact store.
- Match normalized identifiers to folded vocabulary concepts; attach evidence + `hidden_labels`.
- Filter generated/test/boilerplate; score unmatched; respect queue cap.
- Enum members → `allowed_value` proposals (`layer=metadata_schema` or kind on vocabulary per existing SEMANTIC_KINDS — prefer metadata layer).

---

#### ReviewActions

**Purpose**: `split` and explicit alt-label attach (FR-018–FR-020); scale dedup suggestions (NFR-002).

**Responsibilities**:
- Extend `ontology_review.decide` + `fold_candidates` for `split` and `alt_label` (or `merge` with `patch.alt_label_only`).
- Replace O(n²) cosine loop with pgvector nearest-neighbour over concept embeddings when available; keep embedding suggestions `requires_review=True`.
- Extend `CandidatePanel` actions only — no new workspace.

### Data Flow

```text
docs.crawl_manifest + SOP bodies
        -> section split (existing)
        -> structural regex candidates (existing)
        -> CorpusStats (new) over all loaded sections + other spaces
        -> TermhoodScorer
        -> LlmVocabExtract (few-shot from pack + rejects)
        -> faithfulness + self-verify filter
        -> optional StructuredCorroboration merge
        -> apply_queue_cap
        -> arts.append_proposal(semantic:vocabulary:{domain})
        -> steward decide (existing + split/alt_label)
        -> publish semantic pack (existing)
```

**Description**: Structural and statistical paths run even if chat/embed fail (NFR-001). Structured corroboration is additive and must not bypass the queue cap for new preferred-term proposals (SC-007).

---

## Algorithms & Logic

### C-value and contrastive weirdness (FR-001)

**Purpose**: Rank multi-word and domain-specific terms; surface nested parent/child hints (FR-005).

**Approach**: Classical C-value on candidate n-grams observed in the domain section corpus; weirdness = (relative freq in domain spaces) / (relative freq in other crawled spaces + ε).

**Pseudocode**:
```
for each candidate c with tokens t1..tn (n>=1):
  f = freq(c) in domain corpus
  if n == 1:
    cvalue = log2(1+n) * f
  else:
    nested = candidates that contain c as contiguous subsequence
    if nested:
      cvalue = log2(n) * (f - sum(freq(p) for p in nested)/|nested|)
    else:
      cvalue = log2(n) * f
  weird = (f/N_domain) / ((f_other/N_other) + eps)
  signals = {c_value, doc_freq, source_family_count, weirdness, ...}
  composite = weighted_sum(signals)  # weights versioned in scoring_version
sort by composite desc; emit broader hints for (parent, child) where child ⊂ parent tokens
```

**Complexity**: Building n-gram freq map O(T) over corpus tokens; scoring O(C); sort O(C log C). Nested hint emission O(C²) worst-case on multi-word set — acceptable for C ≤ few thousand; if larger, index by first token.

### Faithfulness + self-verification (FR-003, FR-004)

**Pseudocode**:
```
demos = top_k_similar(embed(section), approved∪rejected, k=4)
items = chat(extractive_prompt, demos, section)  # JSON list
kept = []
for item in items:
  if quote not in section_text: drop; continue
  if normalize(pref_label) not in normalize(quote):
    item.label_generated = True
  verdict = chat(verify_prompt, item.pref_label, quote, section)
  if not verdict.accept: drop; continue
  kept.append(item)
# down-rank label_generated in composite (penalty weight)
```

**Complexity**: O(1) chat calls per section for extract + O(K) verify calls (K = raw items, typically small); cache by `(section_hash, prompt_version, model_id)`.

### Signature migration (FR-007, FR-008)

**Pseudocode**:
```
new_norm = normalize_label_v2(label)  # with identifier split
new_sig = signature(domain, kind, label, layer=vocabulary)  # uses v2 norm
old_sig = legacy_signature_v1(...)
if old_sig != new_sig:
  write remap row {old_sig, new_sig, domain, at}
  on fold: treat decisions addressed to old_sig as applying to new_sig
  on conflict (two old_sigs -> one new_sig with divergent terminal statuses):
    mark candidate ambiguous=True; status stays proposed; emit migration_conflict event
```

**Complexity**: O(P + D) over proposals/decisions once per domain migration run.

### Structured match-or-corroborate (FR-014–FR-016)

**Pseudocode**:
```
for symbol in roslyn_or_openapi_stream(domain_rule):
  if is_boilerplate(symbol): continue
  norm = normalize_label_v2(symbol.name)
  hit = fold_index_by_norm.get(norm) or nn_search(norm)
  if hit:
    attach_evidence(hit, locator=symbol.locator)
    add_hidden_label(hit, symbol.source_form)
  else:
    cand = make_vocab_candidate(... source=structured ...)
    score(cand); buffer.append(cand)
apply_queue_cap(buffer); append_proposal survivors
for enum_member in enums:
  append_proposal metadata allowed_value (proposed)
```

**Complexity**: O(S log V) with norm index; NN optional.

### Split action (FR-018)

**Pseudocode**:
```
decide(action="split", candidate_id=A, patch={
  "children": [
    {"label": L1, "evidence_quote_hashes": [...]},
    {"label": L2, "evidence_quote_hashes": [...]}
  ]
})
-> create proposals C1, C2 with partitioned evidence
-> mark A status=split (new terminal) or merged-into-multi; audit event
```

---

## Data Model

### Candidate extensions (proposal JSON)

Additive fields on existing proposal dicts written by `run_vocabulary_discovery` / structured corroboration:

| Field | Type | Validation |
|---|---|---|
| `source_forms` | `list[str]` | Non-empty after first occurrence; originals preserved |
| `signals` | `object` | Must include `scoring_version` when composite used |
| `composite_score` | `float` | Finite; used only for ranking |
| `label_generated` | `bool` | Default false |
| `extraction` | `object` | `{method, extractor_version, prompt_version?, model?, run_id, created_at}` |
| `duplicate_of_suggestions` | `list` | Existing; each `requires_review=true` |
| `evidence[]` | see locator | At least one non-stale preferred for approve UX |

### Evidence locator (FR-011)

```json
{
  "source_type": "sop_page | roslyn_symbol | openapi_schema | openapi_operation | ...",
  "source_id": "string",
  "source_version": "string",
  "locator": {
    "page_id": "...",
    "section_key": "...",
    "symbol_fqn": "...",
    "file": "...",
    "line": 0,
    "operation_id": "...",
    "path": "..."
  },
  "quote": "exact span or identifier form",
  "quote_hash": "16-hex",
  "start_offset": null,
  "end_offset": null,
  "stale": false
}
```

**Relationships**: Many evidence rows → one candidate; candidate → zero/one approved concept via decisions; hidden_labels on approved concept updated on alt_label / corroboration publish path.

**Back-compat**: Readers treat `{page_id, section_key, quote, quote_hash}` as `source_type=sop_page`, `source_id=page_id`.

### Decision events

Extend `ontology.decision` actions:

| Action | Payload | Fold effect |
|---|---|---|
| `split` | `children[]` with labels + evidence hashes | Parent → `split`; children proposed |
| `alt_label` | `merge_into`, `alt_label` | Parent → `merged`; target gains alt_label in fold/modify |

Keep `ambiguous` as **bool flag**, not a status (existing model).

### CorpusStats / migration remap

- KV: `semantic.vocab_stats.{domain}.{run_id}` (optional debug).
- KV: `semantic.signature_remap.{domain}` → list of `{old, new, at}`.

---

## API Design

No new top-level routers. Extend existing Agent API ontology routes.

### Decide body extensions

`POST /ontology/candidates/{candidate_id}/decide` ([ontology_routes.py](../../../projects/LoanOps.AgentApi/apps/agent_api/ontology_routes.py)):

```python
class DecideBody(BaseModel):
    action: str  # + "split" | "alt_label"
    reviewer: str
    reason: str | None = None
    merge_into: str | None = None  # required for alt_label
    patch: dict[str, Any] | None = None  # split.children or alt_label string
```

### Pipeline params (`semantic_vocabulary`)

Extend defaults in [catalog.py](../../../projects/LoanOps.Pipelines/packages/pipelines/catalog.py):

| Param | Type | Default | Notes |
|---|---|---|---|
| `queue_cap` | int | 200 | FR-002; open question on formula |
| `scoring_version` | str | `termhood-v1` | |
| `prompt_version` | str | `candidate-term-extraction-v2` | cache key |
| `few_shot_k` | int | 4 | 0 disables demos |
| `self_verify` | bool | true | |
| `enable_structured` | bool | false | P4 gate |
| `domain_source_rule` | str \| null | null | FR-017 clarification |

Function surface (Python):

```python
async def run_vocabulary_discovery(params: dict[str, Any]) -> dict[str, Any]: ...
def normalize_label(label: str) -> str: ...  # v2 behavior
def evidence_source_key(ev: dict[str, Any]) -> str: ...
def distinct_source_count(evidence: list[dict[str, Any]]) -> int: ...
```

---

## Technical Decisions

### Decision: Delta on ADR-036 modules, not new package

**Context**: Attached enterprise ATE SPEC proposed `packages/vocabulary/`; repo already has vocabulary discovery, event sourcing, SKOS release, CandidatePanel.  
**Decision**: Implement only under `projects/LoanOps.Eakg/packages/eakg/semantic/` (+ review/API/UI touchpoints).  
**Alternatives**: Greenfield vocabulary package — rejected: duplicates IDs/provenance and violates NFR-005.  
**Consequences**: + reuse governance/packs; − must carefully migrate signatures/evidence shapes.

### Decision: Pure-Python termhood; no spaCy in P1

**Context**: Noun chunks help ATE; spaCy adds model download and dep approval.  
**Decision**: N-grams + regex structural (existing) + C-value/weirdness without spaCy.  
**Alternatives**: spaCy noun chunks — deferred pending approval.  
**Consequences**: + local-first; − slightly noisier MWEs until classifier/P7.

### Decision: Identifiers corroborate by default

**Context**: Flooding review with every property name destroys precision (pilot 0.057).  
**Decision**: Match → hiddenLabel + evidence; unmatched only if score + cap allow.  
**Alternatives**: All identifiers as concepts — rejected. Separate technical scheme — deferred (open Q).  
**Consequences**: + queue stays bounded; − stewards must publish seed vocab before structured value appears.

### Decision: pgvector NN for dedup at P5; keep suggestions non-merging

**Context**: O(n²) embed loop in `_duplicate_suggestions` will not scale (NFR-002); ADR-034 removed Qdrant.  
**Decision**: Use existing embedding provider + vector store NN when structured enabled; never auto-merge (FR-020).  
**Alternatives**: Keep O(n²) — rejected for P4+.  
**Consequences**: + scales; − needs embedder availability (fallback: skip suggestions).

### Decision: Report-only eval metrics

**Context**: NFR-004 / sacred gates.  
**Decision**: Add precision@K + evidence-validity to pilot report JSON only.  
**Alternatives**: Immediate gate — rejected until dual-annotator gold exists.  
**Consequences**: + honest baselines; − no CI fail on precision yet.

### Decision: P6/P7 deferred behind approvals

**Context**: JIRA/DB/sheets need providers + CredentialBroker + PII; supervised termhood needs ~500 decisions.  
**Decision**: Spec documents contracts only; no implementation todos required to ship P1–P5.  
**Consequences**: Clear ADR checklist for later.

---

## File Structure

### Modified files

| File | Change |
|---|---|
| [projects/LoanOps.Eakg/packages/eakg/semantic/state.py](../../../projects/LoanOps.Eakg/packages/eakg/semantic/state.py) | `normalize_label` v2; evidence helpers; fold `split` / `alt_label`; remap-aware fold |
| [projects/LoanOps.Eakg/packages/eakg/semantic/vocabulary.py](../../../projects/LoanOps.Eakg/packages/eakg/semantic/vocabulary.py) | scoring, queue cap, few-shot+verify, faithfulness, extraction block, cache key |
| [projects/LoanOps.Eakg/packages/eakg/ontology_review.py](../../../projects/LoanOps.Eakg/packages/eakg/ontology_review.py) | decide actions `split`, `alt_label` |
| [projects/LoanOps.AgentApi/apps/agent_api/ontology_routes.py](../../../projects/LoanOps.AgentApi/apps/agent_api/ontology_routes.py) | DecideBody docs / validation |
| [projects/LoanOps.Pipelines/packages/pipelines/catalog.py](../../../projects/LoanOps.Pipelines/packages/pipelines/catalog.py) | new default params |
| [apps/web_ui/src/studio/components/CandidatePanel.tsx](../../../apps/web_ui/src/studio/components/CandidatePanel.tsx) | Split + Add alt-label UI; show signals / label_generated |
| [apps/web_ui/src/studio/api.ts](../../../apps/web_ui/src/studio/api.ts) | decide payloads |
| [apps/web_ui/src/studio/types.ts](../../../apps/web_ui/src/studio/types.ts) | candidate field types |
| Pilot report script / baselines | precision@K, evidence-validity, κ |

### New files

| File | Purpose |
|---|---|
| `projects/LoanOps.Eakg/packages/eakg/semantic/termhood.py` | CorpusStats, C-value, weirdness, composite score, queue cap |
| `projects/LoanOps.Eakg/packages/eakg/semantic/structured_vocab.py` | Roslyn/OpenAPI corroboration + enum → allowed_value |
| `projects/LoanOps.Eakg/packages/eakg/semantic/signature_migrate.py` | one-shot / lazy remap of signatures |
| `projects/LoanOps.Eakg/packages/eakg/tests/test_termhood.py` | unit tests |
| `projects/LoanOps.Eakg/packages/eakg/tests/test_normalize_label_v2.py` | identifier split + migration |
| `projects/LoanOps.Eakg/packages/eakg/tests/test_vocab_evidence_locator.py` | back-compat + stale + distinct sources |
| `projects/LoanOps.Eakg/packages/eakg/tests/test_vocab_llm_faithfulness.py` | quote/label gates + cache key |
| `projects/LoanOps.Eakg/packages/eakg/tests/test_structured_vocab.py` | corroboration / boilerplate filter |
| `projects/LoanOps.Eakg/packages/eakg/tests/test_decide_split_alt_label.py` | fold + decide |

---

## Implementation Details

### `normalize_label` v2

```python
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

def normalize_label(label: str) -> str:
    s = str(label).replace("_", " ").replace("-", " ")
    s = _CAMEL.sub(" ", s)
    return _WS.sub(" ", s.lower()).strip()
```

Callers of `signature(...)` automatically pick up new digests → must run migration before production discovery with v2.

### LLM cache key

```python
cache_key = (
  f"semantic.vocab_cache.{section['section_hash']}."
  f"{prompt_version}.{model_id}"
)
```

### Reject resurface

Replace `evidence_page_count + 3` check with `distinct_source_count(evidence) >= prior.distinct_source_count + 3` (or keep page count as sop-only fallback when all evidence is `sop_page`).

### Nested hints

Write proposed candidates with `kind` in `{broader, narrower}` and `relation` payload pointing at parent/child labels, `layer=taxonomy` **or** keep on vocabulary as suggestions in `duplicate_of_suggestions`-like `nesting_suggestions` — **prefer taxonomy layer proposals** to match SEMANTIC_KINDS and CandidatePanel layer filter (FR-005).

---

## Integration Points

| System | Method | Auth / notes |
|---|---|---|
| Artifact store | proposals/decisions/KV | existing |
| Chat / embedding providers | factory only | no concrete imports; SSO failure → structural-only |
| Vector store (pgvector) | NN for few-shot + dedup | ADR-034; optional degrade |
| Roslyn / OpenAPI artifacts | read existing EAKG extract outputs | no new scanner in P4 |
| Knowledge Studio | CandidatePanel | existing `/ontology/*` scopes |
| Safety / PII | **P6 only** | wire before non-SOP LLM |

---

## Edge Cases & Error Handling

| Story edge question | Handling |
|---|---|
| Queue cap drops rare authoritative term | Store full scored list under KV debug key; stewards can raise `queue_cap` or `force`; never auto-approve dropped terms |
| Self-verify disagrees with extract | Drop candidate; count `llm_verify_rejected` in run stats |
| Migration signature conflicts | `ambiguous=True`, leave `proposed`, `migration_conflict` audit; steward resolves via split/merge |
| Thousands unmatched identifiers | `enable_structured` + queue_cap; boilerplate filter; if approved pack empty, structured preferred-term proposals disabled (corroboration-only mode) |
| Embed/chat unavailable | Skip few-shot, verify, NN dedup; structural+termhood still runs (NFR-001) |
| Revoked source only support for definition | Mark evidence stale; pack publish validation already report-only for missing definitions — surface warning in review UI |
| Split with overlapping quotes | Allow quote hash in at most one child; API 400 if overlap or empty child |
| Annotator disagreement | Report κ; gold uses adjudication pass or exclude disputed items from precision denominator (document in report) |

Error types: `GovernanceError` (existing), `ValidationError` for bad split payload, soft-fail LLM → stats counters (existing pattern).

---

## Security Considerations

- No new public unauthenticated surface; reuse `ontology.review` / `ontology.publish` scopes.
- P1–P5 stay on already-crawled SOP + existing engineering artifacts (authorized via current registry).
- Do not log full SOP bodies in run stats; keep quotes clipped (`_clip`).
- P6: require Safety PII redaction before `_llm_pass`; restricted sources → local chat provider only (FR-021).
- Embedding auto-merge remains forbidden (existing regression test).

Ties to NFR-005/006 and story Security section.

---

## Performance Considerations

- Termhood O(T + C log C) on pilot-sized corpora (tens of sections) — target &lt; 30s structural path without LLM (NFR-001).
- Few-shot + verify multiplies LLM calls; mitigate with section cache keyed by prompt version; measure token delta on escrow re-run (report-only).
- P5 NN dedup: batch embed missing labels; top-k search per candidate — avoid full pairwise.
- Queue cap bounds proposal write amplification (SC-007).

---

## Testing Strategy

| Layer | Scenarios | Maps to |
|---|---|---|
| Unit | C-value nested example; weirdness polarity; normalize camel/snake; faithfulness drop; cache key change; distinct_source_count; boilerplate filter; split partition; alt_label fold | FR-001–FR-020 |
| Unit | LLM failure → structural still scores + caps | NFR-001 |
| Integration | `run_vocabulary_discovery` dry_run + small fixture store writes signals/extraction | FR-001, FR-009 |
| Integration | decide split/alt_label via review API | FR-018, FR-019, SC-006 |
| Regression | `test_no_embedding_automerge` remains green | FR-020 |
| Report-only | Pilot script emits precision@50/100, evidence-validity, κ | FR-006, SC-001–SC-003 |
| Coverage target | New modules ≥ existing eakg semantic test density; all new branches in normalize/score/decide covered | — |

Do **not** add ACTER benchmark CI.

---

## Configuration

No new environment variables (ADR-036 constraint). All knobs are pipeline params (see API Design). Optional later: governance KV for domain→source rules (FR-017).

---

## Dependencies

### External libraries

- None new for P1–P5 (pure Python + existing providers).
- spaCy explicitly **not** added by default.
- P7 may propose sklearn — separate approval.

### Internal

- `packages.eakg.semantic.*`, `ontology_review`, `artifact_store`, `pipelines.catalog`, Agent API ontology routes, Knowledge Studio CandidatePanel.
- Parent spec: sop-semantic-foundation / ADR-036 (+ governance amendment).

---

## Deployment / Migration

1. Ship `normalize_label` v2 behind migration helper: run `signature_migrate` per domain **before** enabling discovery writes in prod stores.
2. Evidence writer emits new shape; readers accept legacy.
3. UI can deploy after API accepts new actions (feature-detect: hide buttons if API 400).
4. Rollback: set `queue_cap` high, `self_verify=false`, `enable_structured=false`; packs remain valid; remap KV retained for audit.

---

## Open Technical Questions

1. Domain assignment rule for structured sources (FR-017) — registry metadata vs run param.
2. Default `queue_cap` formula vs fixed 200.
3. Whether nested hints write `layer=taxonomy` proposals or vocabulary-side suggestion field.
4. Terminal status name for split parent: new `split` in `SEMANTIC_STATUSES` vs reuse `merged`.
5. Whether corroboration may update **approved** pack hiddenLabels immediately or only via new proposal/decision (prefer proposal to preserve HITL).

---

## References

- Parent: [sop-semantic-foundation](../sop-semantic-foundation/README.md), ADR-036 in `decisions.md`
- Existing code: `semantic/vocabulary.py`, `semantic/state.py`, `semantic/release.py`, `CandidatePanel.tsx`
- Research inform (not requirements): Tran et al., *Recent Advances in Automatic Term Extraction: A Comprehensive Survey*, ACM Computing Surveys (2026), https://doi.org/10.1145/3787584 (few-shot/self-verify, extractive faithfulness, nested terms, privacy, precision@K)
- Implementation plan: [vocabulary-multi-source.plan.md](./vocabulary-multi-source.plan.md)

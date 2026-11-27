# Second-Pass Critical Review — Enterprise Vocabulary & Ontology Pipeline

**Status**: Architecture decision document (read-only; no runtime code changed)  
**Date**: 2026-11-27  
**Inputs**: `docs/architecture/VOCAB_PIPELINE_ARCHITECTURE_REVIEW.md` + live source under `projects/`  
**Constraints**: ADR-034 (pgvector only), ADR-036 (governed semantic layers), no duplicate platforms

This pass **challenges** the first review. Claims are classified against code. The revised plan is smaller and more implementation-ready than the first.

---

## A. Critical Review Summary

| First-review claim | Verdict | Evidence / discrepancy |
|---|---|---|
| Six-layer ADR-036 pipeline ships | **Confirmed** | `semantic/discover.py` `LAYER_PIPELINES`; catalog entries in `pipelines/catalog.py` |
| Vocab extracts from SOPs with termhood + queue_cap + no auto-merge | **Confirmed** | `vocabulary.run_vocabulary_discovery`, `termhood.py`, `_duplicate_suggestions` sets `requires_review: True` |
| `fold_candidates` drops `hidden_labels` on subsequent proposals | **Confirmed** | `state.py` L321–337: merges evidence/alt_labels/definition; **never updates `hidden_labels`** on `existing` |
| `fold_candidates` drops `source_forms`, `label_generated`, `extraction`, `signals`, `composite_score` | **Confirmed** | Fields written in `vocabulary.py` / scored dicts; **absent from `SemanticCandidate` dataclass** (L187–213) and `to_dict()` |
| `alt_labels` overwritten not unioned | **Partially confirmed** | L328–329 **replaces** list when incoming `alt_labels` truthy; does not union with prior |
| `kg_extract` SHACL call broken | **Confirmed** | `validate_graph` → `tuple[bool, str]` (`shacl_validate.py` L25–38); `kg_extract.py` L411–412 calls `.get("conforms")`; exception swallowed L421–422 → GraphDB write skipped or incorrectly gated |
| No producer for `semantic.structured_index.{domain}` | **Confirmed** | `structured_vocab._load_index` reads KV only; no writer under `onboard.py` / extractors |
| Qdrant removed; use pgvector | **Confirmed** | ADR-034; `VectorStoreConfig.provider` Literal `ai_search\|pgvector`; boundary test bans `qdrant_client` |
| `query_sop_knowledge` registered but unreachable | **Confirmed** | In `mcp_server/server.py` L508+; **absent** from `policy._READ_ONLY_TOOLS` (L13–26), `scopes.SCOPE_TOOLS`, AgentCore `_SSE_ANSWER_TOOLS` |
| Docs embed unchanged check broken by global `crawl_hash` | **Confirmed** | `docs/ingest.py` L148–152 requires `old.crawl_hash ==` **manifest-global** `crawl_hash` |
| Pipeline `POST /pipelines/{id}/runs` unauthenticated | **Confirmed** | `pipeline_routes.py` L60–80 — no API key |
| `POST /ontology/keys` open | **Confirmed** | Intentional local mint in tests; still a production hazard |
| `CAPABILITY_KG__APPROVED_ONLY` defaults false → leak risk | **Confirmed** | `settings.py` L308 `approved_only: bool = False` |
| Docs expansion hardcodes `("escrow", "hardship")` | **Confirmed** | `docs/service.py` `_expand_query_terms` L341 |
| Need generic `SourceAdapter` protocol in Phase 1 | **Incorrect / premature** | Only one structured consumer exists. A **concrete index builder** is enough; a plugin Protocol before ≥3 adapters is over-architecture |
| Must upload SKOS packs to GraphDB in Phase 1 | **Partially confirmed / premature** | Agents today expand via **KV packs** (`active_version` / `ontology.release.*`) and `ontology_concepts` pgvector — not SPARQL over SKOS. GraphDB upload is valuable for SPARQL term tools later, not for first precision fix |
| Invent `loanops:representsConcept` for SQL↔SKOS | **Missing evidence / risky** | Core ontology already has `mentionsConcept`, `derivedFrom`, `hasEvidence`, `implementedByCodeUnit`, `documentedBy` (`ontology.ttl` / `ontology.py`). Prefer **reuse + `skos:hiddenLabel`** before new predicates |
| Dedicated vocab pgvector namespace (Phase 3) | **Partially confirmed / overstated** | In-batch NN already in `vocabulary._duplicate_suggestions`; approved labels already in `ontology_concepts`. **Reuse** that namespace for pack blocking before creating `vs_vocab_*` |
| Phase 0 must include MCP wiring + auth + approved_only + precision + fold + SHACL + docs hash | **Partially confirmed** | Correct that hardening precedes adapters; **over-bundled**. Vocab-critical P0 ≠ agent-runtime P0. Split milestones |
| SQL/GraphQL/React/JIRA/Excel as Phase 2 equal citizens | **Incorrect prioritization** | Value/risk order: **OpenAPI+Roslyn index producer ≫ SQL schema ≫ PDF/DOCX ≫ React ≫ GraphQL ≫ JIRA/Excel** |
| Unified multi-kind source registry required now | **Outdated relative to need** | EAKG registry + `docs.crawl_manifest` already watermark differently. A third mega-registry is optional; **document conventions** first |
| spaCy / Docling needed soon | **Incorrect for now** | `spacy` installed but **unused** by `vocabulary.py`; MarkItDown present; Docling absent — keep deferred |
| Eval/gold missing | **Incorrect** | Gold exists: `data/eval/semantic/escrow_*.gold.jsonl`; metrics in `semantic/eval_metrics.py`; pilot scripts present. Gap is **running/using** them as a gate, not inventing them |
| First review “18 pipelines” | **Missing evidence / sloppy** | Catalog has a fixed set; count varies by how aliases are counted. Prefer listing IDs over a brittle number |

### Important discrepancies (takeaways)

1. **Fold bug is worse for structured corroboration than for SOP-only runs** — corroboration’s whole point (`hidden_labels` + evidence) dies on the second proposal for the same signature (`structured_vocab.py` L144–156 → `fold_candidates` else-branch).
2. **First review over-weighted platform generality** (SourceAdapter, GraphDB SKOS upload, new predicates, new vector namespaces) relative to **fixing broken existing paths**.
3. **Agent/MCP defects are real but orthogonal** to “can we extract multi-source vocabulary.” Do them in a parallel security/runtime track, not as blockers for the structured-index builder—except auth before connecting high-credential sources.
4. **Knowledge already has connection predicates**; do not invent a parallel ontology vocabulary for linking.

---

## B. Corrected Architecture

### B.1 Thesis (refined)

Keep **one** ADR-036 candidate/evidence pipeline. Add **thin, concrete extractors** that either:

- feed **unstructured** sections into `run_vocabulary_discovery`, or  
- write **`semantic.structured_index.{domain}`** for corroboration.

Do **not** build a generic plugin framework yet. Do **not** fold vocabulary into `code_to_eakg`. Do **not** reintroduce Qdrant.

### B.2 Recommended architecture

```mermaid
flowchart TB
  subgraph sources [Sources]
    docs["Confluence / SOP MD"]
    code["Roslyn / Tree-sitter"]
    oas["OpenAPI cache"]
    sql["SQL schema later"]
    gated["JIRA / Excel gated"]
  end

  subgraph ingest [Ingestion existing plus thin builders]
    crawl["crawl_confluence_spaces"]
    eakg["code_to_eakg / spec_cache"]
    idxBuild["structured_index_build NEW"]
  end

  subgraph contract [Common contract ADR-036]
    cand["SemanticCandidate + EvidenceLocator"]
    fold["fold_candidates FIXED"]
  end

  subgraph process [Shared processing]
    score["termhood + queue_cap"]
    nn["in-batch embed NN + later ontology_concepts blocking"]
    llm["grounded extract + optional relation_check"]
  end

  subgraph gov [Governance]
    decide["ontology_review.decide"]
    shacl["pySHACL on publish + fixed kg_extract"]
    pack["ontology.release KV SemVer SKOS"]
  end

  subgraph models [Separate models linked lightly]
    skos["SKOS pack KV then optional GraphDB"]
    eng["EAKG GraphDB named graphs"]
    cap["Capability KG"]
    proc["Process graph"]
    pgv["pgvector docs / api_ops / ontology_concepts"]
  end

  subgraph runtime [Approved-only consumption]
    expand["DocsService._expand_query_terms"]
    mcp["MCP tools scoped"]
    agent["AgentCore"]
  end

  docs --> crawl --> cand
  code --> eakg --> idxBuild
  oas --> eakg
  oas --> idxBuild
  idxBuild -->|"KV structured_index"| process
  sql -.-> idxBuild
  gated -.->|"after PII ADR"| crawl
  cand --> fold --> score --> nn --> llm --> decide --> shacl --> pack
  pack --> skos
  pack --> expand
  pack --> pgv
  eng --> idxBuild
  skos -. "hiddenLabel / mentionsConcept / hasEvidence" .-> eng
  expand --> agent
  mcp --> agent
  pgv --> mcp
  eng --> mcp
  cap --> mcp
```

### B.3 Structured vs unstructured interfaces

| Track | Interface (practical) | Output |
|---|---|---|
| Unstructured | Existing crawl → sections → `run_vocabulary_discovery` | Preferred-term **candidates** |
| Structured | Concrete builder → `semantic.structured_index.{domain}` → `run_structured_corroboration` | **Evidence + hiddenLabels** (default); unmatched only with flags |

A shared `typing.Protocol` is optional sugar **after** Roslyn/OpenAPI and SQL builders exist and share ≥3 identical methods. Until then: **functions + KV contract** already documented in `structured_vocab.py` module docstring.

### B.4 Vector vs lexical vs identity vs ontology

| Mechanism | Role | Auto-approve/merge? |
|---|---|---|
| `normalize_label` + `signature` | **Concept identity** within a layer | No — still steward for publish |
| Lexical / string | Blocking / exact form match | No |
| Embedding cosine (in-batch or `ontology_concepts`) | Retrieval / duplicate **suggestion** | **Never** (ADR-036) |
| SKOS broader/related / OWL | **Ontological** relations after approve | Human or explicit decide |

### B.5 Payment Schedule linking (corrected)

Do **not** invent `representsConcept` first.

Recommended mapping using **existing** conventions:

1. SKOS concept in pack: prefLabel `Payment Schedule`, hiddenLabel `PaymentSchedule`.
2. Code/API/SQL identifiers enter as structured symbols → corroboration attaches evidence + hiddenLabel (after fold fix).
3. Doc sections: `loanops:mentionsConcept` (already in `ontology.ttl`).
4. Engineering nodes already carry `hasEvidence`, `implementedByCodeUnit`, `operationId`, etc.
5. Optional later: explicit `loanops:documentedBy` / `derivedFrom` between ApiOperation IRI and SKOS concept IRI — only after steward or high-confidence normalize match under written policy.

---

## C. Revised Gap Analysis

| Capability | Existing State | Evidence | Actual Gap | Recommendation | Priority |
|---|---|---|---|---|---|
| SOP vocab discovery | Working | `vocabulary.py` | Low precision vs gold | Tune after fold/index; measure with existing gold | P1 |
| Termhood / queue_cap | Working | `termhood.py` | — | Keep | — |
| Fold preserves corroboration fields | **Broken** | `state.fold_candidates` | hidden_labels not merged; ranking fields not modeled | Fix fold + extend `SemanticCandidate` | **P0** |
| Structured corroboration consumer | Working if index present | `structured_vocab.py` | Empty index in practice | Builder from interface + OpenAPI | **P0/P1** |
| Structured index producer | Missing | — | Cannot use EAKG symbols | `structured_index_build` function + optional catalog job | **P0/P1** |
| KG GraphDB write path | Broken | `kg_extract.py` + `validate_graph` | Silent failure | Fix tuple handling + RDF shape fields | **P0** |
| Docs incremental embed | Broken/wasteful | `ingest.py` L148–152 | Full re-embed | Compare per-page version/content_hash only | **P0** |
| Duplicate suggestions | Working (in-batch) | `_duplicate_suggestions` | Untyped; no pack-wide NN | Optional relation_check; reuse `ontology_concepts` for approved blocking | P1/P2 |
| Generic SourceAdapter framework | Missing | — | Not required yet | **Do not build** until 3rd adapter | Avoid |
| SKOS→GraphDB | Missing | release KV only | SPARQL term resolve later | Defer until MCP SPARQL term tool | P2 |
| New link predicate | Missing | — | — | Reuse ontology predicates | Avoid |
| SQL schema extract | Missing | Db client is query-only | No INFO_SCHEMA adapter | After index builder + fold | P2 |
| PDF/DOCX | Missing | MarkItDown HTML-only | — | Opt-in MarkItDown files after docs hash fix | P2 |
| React/FE symbols | Missing | tree-sitter routes only | Noise risk | Defer; backend identifiers first | P3 |
| GraphQL | Missing | — | — | Defer | P3 |
| JIRA / Excel | Stub / missing | `wiki/tools.py` | Auth + PII | Policy ADR before code | P3 |
| query_sop_knowledge | Registered, blocked | policy/scopes/agent | Unreachable | Wire + domain-scope KV | **P0-runtime** |
| Pipeline/key auth | Open locally | `pipeline_routes`, key mint | Credential risk for multi-source | Auth before SQL/JIRA connectors | **P0-runtime** |
| approved_only default | False | `settings.py` | Pending edges in MCP | Default true for agent roles or filter in tools | **P0-runtime** |
| Domain list in expansion | Hardcoded | `service.py` L341 | New domains ignored | Read `ontology.domains` | P1 |
| Vocab eval harness | Exists unused as gate | `eval_metrics.py`, gold JSONL | No CI/process gate | Scripted report in milestone Definition of Done | P1 |
| SourceAdapter mega-registry | Missing | — | First review over-scoped | Document watermark conventions per source | P2 |

---

## D. Revised Implementation Roadmap

### Guiding order

1. **Make corroboration and fold truthful** (vocab correctness).  
2. **Fix KG upload + docs incremental** (downstream truthfulness).  
3. **Runtime safety track in parallel** (MCP/auth/approved_only).  
4. **Only then** add SQL/PDF adapters.  
5. **Defer** GraphDB SKOS upload, generic protocols, GraphQL, React, JIRA/Excel.

### Backlog

| ID | Objective | Modules / files | Technical changes | Deps | Acceptance criteria | Tests | Pri | Size |
|---|---|---|---|---|---|---|---|---|
| **V0.1** | Fold preserves multi-source fields | `semantic/state.py`, Studio types if needed | Add optional fields to `SemanticCandidate` + `to_dict`; on merge **union** `hidden_labels`, `source_forms`, `alt_labels`; keep latest `signals`/`composite_score`/`label_generated`/`extraction` by score or explicit rules | — | Second corroboration proposal keeps hiddenLabels; UI sees composite_score after fold | `test_structured_vocab.py`, new fold unit tests | P0 | M |
| **V0.2** | Fix kg_extract SHACL + write | `semantic/kg_extract.py`, possibly RDF emission | `conforms, report = validate_graph(g)`; quarantine on false; ensure DocSection/BusinessConcept satisfy `core.shapes.ttl` | — | Named graph written when conforms; quarantined when not; no swallowed AttributeError | `test_semantic_kg_prov.py` extended | P0 | M |
| **V0.3** | Fix docs embed incremental | `docs/ingest.py` | Unchanged iff per-page `version` (and/or page content_hash) match; stop requiring global crawl_hash equality | — | Edit one page → one page re-embedded | docs ingest unit/integration | P0 | S |
| **V0.4** | Structured index builder | **New** `semantic/structured_index_build.py` (proposed); wire from catalog or eakg CLI | Read `RepoInterface` + OpenAPI ops/schemas → KV `semantic.structured_index.{domain}`; map repository→domain via param/`domain_source_rule` | V0.1 | `enable_structured=true` run attaches evidence/hiddenLabels for known escrow symbols | `test_structured_vocab.py` + builder tests | P0 | L |
| **V0.5** | Catalog/param for builder | `pipelines/catalog.py` | Job `semantic_structured_index` or flag on `semantic_vocabulary` / post-step after `code_to_eakg` | V0.4 | Runnable via pipelines UI/CLI | catalog test | P1 | S |
| **R0.1** | Wire `query_sop_knowledge` | `mcp_server/policy.py`, `scopes.py`, `_agent.py`, `modular_tools.py` | Add to allow-lists; domain-partition `docs.section_concepts`; safe SPARQL literals; scope graphs | — | Tool callable; cross-domain leak test fails closed | mcp/tools tests | P0 | M |
| **R0.2** | Auth sensitive control plane | `pipeline_routes.py`, `ontology_routes` key mint, `mcp_routes` | Require key/scope for runs and key mint in non-local; document local-dev exception | — | Unauthenticated run/mint rejected when auth mode on | API tests | P0 | M |
| **R0.3** | Approved-only agent path | `settings.py` / `eakg_tools.py` | Filter `pending_review` for agent-facing tools; or default `approved_only=True` with explicit opt-out for Studio | — | MCP impact/search omit pending by default | eakg tool tests | P0 | S |
| **V1.1** | Escrow vocab eval report as DoD | `eval_metrics.py`, pilot script, gold JSONL | Run precision@50/100 + evidence-validity after V0.1–V0.4; record in report; **do not** lower product eval gates | V0.4 | Report checked into `data/pipeline_store/` or CI artifact | existing metric unit tests | P1 | S |
| **V1.2** | Domain list for expansion | `docs/service.py` | Iterate `list_domains` / active packs instead of hardcoded tuple | V0.1 | New domain expands after publish | docs service test | P1 | S |
| **V1.3** | Typed relation_check (optional) | `vocabulary.py` or `relation_check.py` | Cap LLM pair classify; cache; drop unrelated; never merge | V0.1 | Suggestions carry relation; cache hit | new unit tests | P1 | M |
| **V1.4** | UI evidence + fold fields | `EvidenceDrawer.tsx`, `CandidatePanel.tsx` | Show source_type/source_id/stale; scores | V0.1 | Steward sees code evidence | UI smoke | P1 | S |
| **V1.5** | SHACL vocab strictness | `release.py`, shapes TTL | Require real definition for approve/publish path; load orphan `sop_metadata.shapes.ttl` where intended | V0.2 | Empty def blocked or warned per policy | validation tests | P1 | M |
| **V2.1** | SQL INFORMATION_SCHEMA adapter | **New** builder feeding structured_index | Tables/columns/FKs as symbols; corroborate-first; boilerplate filter | V0.4, R0.2 | Matching names corroborate; no preferred-term flood | adapter tests | P2 | L |
| **V2.2** | MarkItDown PDF/DOCX opt-in | docs ingest path | Local files → MD sections → crawl-compatible store | V0.3 | One PDF produces sections for vocab | ingest test | P2 | M |
| **V2.3** | Confluence fetch efficiency | `policy_source` / crawl | Avoid full body fetch when version unchanged if API allows | V0.3 | Metrics show skip | crawl test | P2 | M |
| **V2.4** | Optional SKOS GraphDB publish | `release.py`, graph_upload | Upload active pack turtle to named graph | V1.x, R0.1 | SPARQL prefLabel works | integration | P2 | M |
| **V2.5** | Pack-wide NN via `ontology_concepts` | `vocabulary.py`, embed pipeline | Suggest dups against approved embeddings | V1.1 | Suggestions include pack hits; still requires_review | unit | P2 | M |
| **V3.x** | React / GraphQL / JIRA / Excel | — | Only after written security/PII ADR and clear steward demand | Policy | Explicit go/no-go | — | P3 | L |

### Explicitly removed or demoted vs first review

| First-review item | Second-pass action |
|---|---|
| Phase-1 `SourceAdapter` Protocol package | **Removed** from near-term backlog |
| Phase-1 mandatory SKOS→GraphDB | **Demoted** to V2.4 |
| New `representsConcept` predicate | **Removed**; reuse existing |
| New dedicated vocab vector namespace | **Demoted**; reuse `ontology_concepts` first |
| Equal Phase-2 for all source types | **Reordered** by value/risk |
| Bundling all runtime auth into “vocab Phase 0” | **Split** into V0 (vocab) vs R0 (runtime) tracks |

### Hidden dependencies

- V0.4 without V0.1 ⇒ corroboration still loses hiddenLabels.  
- V2.1 SQL without R0.2 ⇒ schema credentials on open pipeline API.  
- V0.2 may quarantine all pages until RDF gains `rdfs:label`/`comment`/`sourcePageId` — fix emission in same change set.  
- Enabling `enable_structured` without domain mapping ⇒ cross-domain symbol pollution.

### Migration risks

- Extending `SemanticCandidate` changes fold JSON shape — keep optional fields; back-compat readers.  
- Stricter SHACL may block existing thin packs — use warn→block flag.  
- Signature remap still required when re-running normalize v2 on old stores (`signature_migrate.py`).

---

## E. Architecture Decision Records (to file)

### ADR-V1 — Thin builders over SourceAdapter framework

- **Decision:** Implement `structured_index_build` as a concrete module writing the existing KV contract; defer a generic Protocol.  
- **Alternatives:** Plugin framework now; fold into `onboard_repository`.  
- **Trade-off:** Less abstraction; slight duplication until SQL adapter lands — acceptable.

### ADR-V2 — Corroborate-first for structured sources

- **Decision:** Code/OpenAPI/SQL default to evidence + `skos:hiddenLabel`, not new preferred terms (`allow_unmatched_structured` opt-in).  
- **Alternatives:** All identifiers as candidates.  
- **Trade-off:** Coverage slower; precision preserved (ADR-036 intent).

### ADR-V3 — pgvector strategy for vocabulary

- **Decision:** Keep ADR-034. Use in-batch embeds for discovery; reuse `ontology_concepts` for approved blocking; no Qdrant; no new namespace until measured need.  
- **Alternatives:** New `vs_vocab_*`; Qdrant.  
- **Trade-off:** Slightly less isolation; far less ops surface.

### ADR-V4 — Knowledge model boundaries

- **Decision:** SKOS packs (KV, SemVer) remain vocabulary SoT; EAKG/Capability/Process stay separate GraphDB graphs; link via hiddenLabel + existing predicates (`mentionsConcept`, `hasEvidence`, …).  
- **Alternatives:** Single merged graph; new hub predicate immediately.  
- **Trade-off:** Joins are explicit and steward-gated.

### ADR-V5 — Incremental ingestion

- **Decision:** Per-source watermarks stay native (git SHA, Confluence version, spec_hash, later schema hash). Fix docs embed comparison. Mark deleted sources’ evidence `stale`; never delete decisions.  
- **Alternatives:** Unified watermark service.  
- **Trade-off:** Multiple conventions; documented in one table beats a new subsystem.

### ADR-V6 — Governance and agent access

- **Decision:** Discovery proposes only; denylist reviewers; agent tools approved-only by default; no MCP exposure of proposal streams.  
- **Alternatives:** Show pending to agents for “transparency.”  
- **Trade-off:** Agents lag stewards; safer answers.

### ADR-V7 — Cross-source identity

- **Decision:** Identity = `normalize_label` + layer signature; embeddings suggest only; typed relation_check optional; merges only via `decide`.  
- **Alternatives:** Auto-merge threshold.  
- **Trade-off:** More steward work; fewer false merges.

---

## F. Explicitly Avoid Building (now)

| Item | Why |
|---|---|
| Qdrant or second vector DB | ADR-034; forbidden import tests |
| Second vocabulary/KG platform | Duplicates ADR-036 packs and Studio |
| Generic SourceAdapter / plugin bus | One consumer; YAGNI until ≥3 builders |
| `loanops:representsConcept` (immediate) | Predicates already exist; inventing splits the model |
| Docling / spaCy-primary ATE | Unused/absent; MarkItDown + current extract enough |
| Auto-merge / LLM publish | Violates ADR-036 governance |
| JIRA/Excel extractors | PII + credential blast radius; Wiki still stubs |
| GraphQL / React FE extract | Low value vs noise until backend identifiers land |
| Microservices for adapters | Catalog pipelines + artifact store suffice |
| Lowering product eval thresholds | Sacred gate; use report-only vocab metrics |

---

## G. Open Questions (non-engineering)

1. **Domain mapping:** Which `repository_id`s / SQL catalogs belong to `escrow` vs other domains? (FR-017)  
2. **Definition policy:** Block publish on empty `skos:definition`, or warn for legacy packs?  
3. **LLM egress:** May Roslyn symbol names / SQL column names / Confluence bodies leave the VPC for chat/embed providers?  
4. **Pipeline auth in local demo:** Keep open mint/runs on localhost only, or always require keys?  
5. **Steward ownership:** Who is domain owner for escrow pack publish?  
6. **SQL scope:** Catalog introspection only, or also reference-data distinct values (PII risk)?  
7. **Success bar:** What precision@50 / κ is “good enough” to unlock SQL adapter work?

---

## H. Areas first review under-covered (now addressed)

### Data quality

- Gold + `eval_metrics` **exist** — make V1.1 a Definition of Done, not a greenfield project.  
- Track false-merge rate only after relation_check or explicit steward reject-of-suggestion logging.  
- Confidence exists (`confidence.py`) but counts `page_id` only — extend to generalized `source_id` when fixing fold (small follow-on).

### Provenance / lifecycle

- Evidence locator + `stale` already shaped; fold/UI incomplete.  
- Deprecate exists; `replaced_by` still weak in release turtle — defer unless stewards demand.  
- Stable URIs: pack concept IRIs under `https://loanops.local/ontology/{domain}/…` in `release.py` — keep opaque; don’t rehash on label edit without major version.

### Security

- Confluence credentials via existing policy provider settings.  
- Open pipeline API is the main new risk before SQL.  
- MCP pending-review leak is real (`approved_only=False`).

### Operations

- Pipelines already: ledger, locks, heartbeat, stale sweep, cascade (`runner.py`).  
- LLM cache keys already versioned (`semantic.vocab_cache.*`).  
- Partial failure: prefer `status=partial` reports; structured builder should be idempotent by content hash of index.

---

## Closing answers (required)

### 1. Five most important corrections to the original review

1. **Generic SourceAdapter / multi-kind registry in Phase 1 is premature** — ship a concrete `structured_index` builder first.  
2. **SKOS→GraphDB upload is not on the critical path** for agent vocab expansion (KV + `ontology_concepts` already used).  
3. **Do not invent `representsConcept`** — reuse `mentionsConcept` / `hasEvidence` / hiddenLabel.  
4. **Phase 0 was over-bundled** — split **vocab correctness (V0)** from **runtime safety (R0)**.  
5. **Eval/gold already exist** — the gap is process/DoD, not greenfield metrics infrastructure; also **dedicated vocab vector namespace is optional**.

### 2. Five highest-priority implementation tasks

1. **V0.1** — Fix `fold_candidates` / `SemanticCandidate` field preservation (esp. `hidden_labels`).  
2. **V0.4** — Build EAKG/OpenAPI → `semantic.structured_index.{domain}` producer.  
3. **V0.2** — Fix `kg_extract` SHACL tuple + RDF shape compliance.  
4. **V0.3** — Fix docs embed per-page incremental check.  
5. **R0.1–R0.3** — Wire `query_sop_knowledge`, close open control-plane auth for non-local, approved-only agent queries.

### 3. Should the proposed multi-source architecture be approved?

**Conditionally yes** — approve the **direction** (multi-adapter → one candidate pipeline → HITL → separate knowledge models → approved-only agents) **with the second-pass constraints**: corroborate-first structured sources, no Qdrant, no plugin framework yet, no new hub predicate, harden before new formats.

**Do not approve** the first review’s Phase-1 platform sprawl as written.

### 4. Recommended first implementation milestone

**Milestone “Vocab Truthfulness M1” (approx. 1–2 focused PRs):**

- Land **V0.1 + V0.4** (fold fix + structured index builder) with tests.  
- Run escrow vocab discovery with `enable_structured=true` on one mapped domain; show hiddenLabels/evidence in Studio.  
- Record **V1.1** precision report (report-only).  
- Parallel track: **R0.3** approved-only (small) if agents are in use.

Defer SQL/PDF/GraphDB-SKOS/relation_check until M1 demo is steward-credible.

---

---

## I. Addendum — Ontology Pipeline M1 landed (2026-11-27)

External method mapping (Talisman Studio + Barrasa Going Meta) applied without
a second platform:

| Pattern | Landed |
|---|---|
| Definition discipline (genus–differentia) | `definition_is_valid` + warn-then-block `strict_definitions` on publish/validation/turtle |
| SHACL fail-closed on SOP graphs | `include_sop_metadata=True` loads `sop_metadata.shapes.ttl` in kg_extract |
| Stage checklists / CBox-first | Knowledge Studio `StageChecklist`, `OntologyStage` CBox→TBox→SHACL |
| Style guide | Governance KV `style_guide` + warn-only `style_guide_lint` |
| Structured corroboration ops | Catalog `semantic_structured_index`; Studio Sources index panel; GET structured-index summary |
| Typed dupe relations (Going Meta spirit) | `relation_check.py` — proposed chips only, never auto-merge |
| CQ → graph draw | `evaluate_competency_questions` returns `matched_nodes`/`row_count`; ValidationStage Draw-in-Graph |

Still deferred (unchanged): MCP/runtime auth (R0), SQL/PDF/JIRA adapters, GraphDB SKOS upload, generic SourceAdapter framework, Qdrant.

*End of second-pass review. Original assessment retained at `docs/architecture/VOCAB_PIPELINE_ARCHITECTURE_REVIEW.md`.*

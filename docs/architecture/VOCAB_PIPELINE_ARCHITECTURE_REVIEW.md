# Enterprise Vocabulary Pipeline — Architecture Review

**Status**: Assessment (no code changes)  
**Date**: 2026-11-27  
**Scope**: Evolve LoanOps Stage-1 controlled vocabulary into a multi-source Ontology Engineering Pipeline without duplicating EAKG or the KG platform.  
**Primary ADRs**: ADR-026 (GraphDB/SPARQL), ADR-034 (pgvector only), ADR-036 (governed semantic foundation).

---

## Executive Summary

### 1. What we already have

LoanOps already ships a **six-layer Ontology Pipeline** (ADR-036): vocabulary → metadata schema → taxonomy → thesaurus → ontology → knowledge graph, plus competency questions. Vocabulary discovery (`semantic_vocabulary`) extracts from crawled SOPs (structural + grounded LLM), scores termhood, caps the steward queue, suggests embedding near-duplicates **without auto-merge**, and writes **proposed** candidates only. Stewards decide via `/ontology/*` and Knowledge Studio; publish emits a SemVer SKOS/OWL pack. Engineering knowledge (apps, APIs, code) lives in a **separate** EAKG path (`code_to_eakg` / GraphDB). Vectors are **pgvector** (Qdrant removed per ADR-034).

### 2. What is missing

- A **unified source registry + watermark contract** for non-git sources (docs already have crawl manifests; EAKG has git/commit watermarks; they are not one adapter protocol).
- A **producer** that builds `semantic.structured_index.{domain}` from EAKG Roslyn/OpenAPI artifacts (consumer exists; index is empty unless hand-written).
- Adapters for **SQL schema**, **GraphQL**, **React/FE symbols**, **Java**, **PDF/DOCX/Excel**, **JIRA** (Wiki tools are stubs).
- Typed **relation classification** on duplicate suggestions; cross-model links (SKOS ↔ SQL ↔ API ↔ code).
- Safe **MCP term-resolve** tools; `query_sop_knowledge` is registered but unreachable.
- Several **P0 bugs** that lose evidence/signals, break KG GraphDB upload, and weaken auth/`approved_only` defaults.

### 3. What should change first (Phase 0)

Harden the existing semantic path **before** adding sources: fix `fold_candidates` field loss, fix `kg_extract` SHACL tuple bug, fix docs embed incremental hash, wire `query_sop_knowledge` scopes, close open key/pipeline endpoints, default capability tools to approved-only, measure escrow precision@K. Then bridge EAKG→structured index (Phase 1).

### 4. What should explicitly NOT be built yet

- A second vocabulary/KG platform or microservice per source.
- Reintroducing **Qdrant**.
- Auto-merge / LLM auto-publish of preferred terms.
- JIRA / Excel / unrestricted SQL catalog extract **before** CredentialBroker + PII + model-routing policy.
- Docling / spaCy-as-primary / fine-tuned taggers as default extractors.
- Deep Domain Ontology expansion before SKOS pack quality gates improve.

---

## A. Current Architecture Assessment

Evidence is from repository source as of 2026-11-27. Paths are relative to the LoanOps-Agent root.

### A.1 Vocabulary extraction

| Item | Location | What the code does |
|------|----------|--------------------|
| Catalog job | `projects/LoanOps.Pipelines/packages/pipelines/catalog.py` (`semantic_vocabulary`) | Calls `run_vocabulary_discovery`; defaults include `queue_cap=200`, `self_verify=True`, `enable_structured=False`. |
| Entrypoint | `projects/LoanOps.Eakg/packages/eakg/semantic/vocabulary.py` | Loads SOP sections from `docs.crawl_manifest`; structural regex + LLM extract (few-shot, quote-grounded, self-verify); termhood score; embedding NN duplicate suggestions (`requires_review: true`); append proposals to `semantic:vocabulary:{domain}`. |
| Termhood | `projects/LoanOps.Eakg/packages/eakg/semantic/termhood.py` | C-value, DF, weirdness, composite score, queue cap, nesting pairs. |
| Structured corroboration | `projects/LoanOps.Eakg/packages/eakg/semantic/structured_vocab.py` | Reads KV `semantic.structured_index.{domain}`; match → evidence + `hidden_labels`; unmatched only if `allow_unmatched_structured`. **No producer** from EAKG onboard. |
| Layer map | `projects/LoanOps.Eakg/packages/eakg/semantic/discover.py` | `LAYER_PIPELINES` maps six layers to catalog pipelines; **no inter-layer cascade**. |

Escrow pilot baselines (report-only): vocab precision ≈ 0.057, duplicate rate ≈ 0.415 (`data/pipeline_store/escrow_semantic_pilot_*.json`).

### A.2 EAKG architecture and source registration

| Item | Location | What the code does |
|------|----------|--------------------|
| Registry | `projects/LoanOps.Eakg/packages/eakg/registry.py` | GitLab/app registry: `repository_id`, envs, lifecycle, `last_indexed_commit`, OpenAPI env blocks. |
| Validation | `projects/LoanOps.Eakg/packages/eakg/registry_validate.py` | Blocking issues for bad URLs, env mismatch, fixture-outside-local. |
| Onboard | `projects/LoanOps.Eakg/packages/eakg/onboard.py` | Clone/fetch → extract → OpenAPI enrich → RDF upload → optional Graphify; `rebuild_cross_app` short-circuits on interface hashes. |
| Sync | `projects/LoanOps.Eakg/packages/eakg/sync.py` | Nightly: refresh specs, onboard changed repos, TAAC, cross-app, auto-approve **structural** EAKG proposals (not semantic vocab). |
| Data | `data/eakg/registry/repositories.yaml` | Four .NET apps registered (`escrow`, `fees`, `loanservices`, `corecomponents`). |

**Important:** EAKG registry is an **application/repo** guest list, not a Talisman-style multi-kind vocabulary source registry (wiki, schema, search log, JIRA, spreadsheet).

### A.3 Repository scanning and extractors

| Technology | Status | Evidence |
|------------|--------|----------|
| C# / .NET ASP.NET | **Implemented** | `extractors/dotnet.py`, `extractors/roslyn.py`, `tools/eakg-dotnet-extract/Program.cs` |
| Python FastAPI/Flask routes | **Implemented** | `extractors/treesitter/python.py` |
| Node Express/Fastify routes | **Implemented** | `extractors/treesitter/node.py` (`.tsx` parsed but **React UI symbols not extracted**) |
| OpenAPI | **Implemented** | `spec_cache.py`, `openapi_enrich.py`, ApiIndex join |
| Graphify AST engineering graph | **Implemented (optional)** | `analyzers/graphify_adapter.py`, `engineering.py` |
| Java | **Missing** | Detected in inventory as unsupported |
| SQL DDL / schema | **Missing** as EAKG extractor; `LoanOps.Db` is **read-only query** only (`packages/db/client.py`) |
| GraphQL | **Missing** | No references under `projects/` |
| React components / FE | **Missing** | Not extracted despite TSX parse |

Analyzer selection: `analyzers/registry.py` — only DotNet Roslyn, TreeSitter API, optional Graphify.

### A.4 Document / Confluence / binary formats

| Source | Status | Evidence |
|--------|--------|----------|
| Confluence HTML pages | **Implemented** | `packages/common/providers/policy_source.py` (REST v2 + MarkItDown HTML→MD + PII scrub); `packages/docs/crawl_pipeline.py` |
| Local `*.md` | **Implemented** | `LocalFilePolicyProvider`, `DocsService.index_directory` |
| PDF / DOCX / XLSX / attachments | **Missing** | MarkItDown installed (`LoanOps.Rag`) but only invoked on `.html`; attachment extensions explicitly skipped in `html_sections.py` |
| JIRA | **Stubbed** | `packages/wiki/tools.py` — all tools return “not yet ported” placeholders |

Incremental docs: page `version` / content hash in crawl; embed manifest tracks chunks. **Quirk:** global `crawl_hash` in unchanged check can force full re-embed (`docs/ingest.py`).

### A.5 RDF generation and ontology models

| Model | Status | Evidence |
|-------|--------|----------|
| Core ontology TTL 4.1.0 | **Implemented** | `projects/LoanOps.CapabilityKg/packages/capability_kg/ontology.ttl` + `ontology.py` (Capability, Application, APIOperation, Evidence, BusinessProcess, BusinessConcept, SopDocument, …) |
| SKOS SemVer packs | **Implemented** | `semantic/release.py` (`PACK_SCHEMA=2`); KV `ontology.release.{domain}.{version}`, `ontology.active.{domain}` |
| Engineering RDF | **Implemented** | `graph_build.py` → GraphDB `namedGraph/{repository_id}` |
| Process graph | **Implemented** | `process_graph.py` → `namedGraph/process_account_maintenance` |
| SOP concept mentions | **Implemented** | `ontology_concepts.py` → `namedGraph/sop_concepts_{domain}` |
| SOP KG (ADR-036 Stage 6) | **Partially broken** | `semantic/kg_extract.py` intended `urn:loanops:sop_kg:{domain}:{page_id}` — SHACL call mishandles tuple return |
| `data/ontology/` export tree | **Missing on disk** | `export_git` default path unused/uncommitted |

SHACL: `shapes/core.shapes.ttl` loaded; `shapes/sop_metadata.shapes.ttl` **orphaned** (zero loaders). Publish self-check sets `rdfs:comment = definition or label`, so missing-definition shapes rarely fail.

### A.6 Candidate vs approved storage

| Store | Mechanism |
|-------|-----------|
| Candidates | Append-only `eakg_proposals` / JSONL; repo ids `semantic:{layer}:{domain}` or `ontology:{domain}` |
| Decisions | Append-only `eakg_decisions` / JSONL; folded by `fold_candidates` |
| Approved | Immutable SemVer KV releases + active pointer; discovery **never** mutates packs |
| Artifact backend | `EAKG_STORE__BACKEND` = `file` \| `postgres` (`artifact_store.py`, `sql/eakg_artifacts.sql`) |

**Fold bug:** subsequent proposals do not preserve/union `hidden_labels`, `source_forms`, `label_generated`, `extraction`, `signals`, `composite_score` (`state.py` fold path). UI (`CandidatePanel.tsx`) expects several of these fields.

### A.7 Review and approval workflow

| Surface | Evidence |
|---------|----------|
| Decide actions (11) | `ontology_review.py`: approve, reject, merge, alt_label, split, modify, deprecate, unstage, claim, defer, comment |
| Governance | `semantic/governance.py`: denylist (`ai`/`llm`/`system`/…), no self-approval, owner-only publish when configured |
| API | `apps/agent_api/ontology_routes.py` — mutating routes need `X-API-Key` + scopes; many GETs open |
| UI | `apps/web_ui/src/studio/` — CandidatePanel, GraphExplorer, Validation/Releases stages |
| Gaps | No `replaced_by` on deprecate in fold/release; merge does not transfer evidence; UI missing claim/deprecate/comment; EvidenceDrawer ignores generalized `source_type`/`stale` |

### A.8 GraphDB / named graphs

| Pattern | Example |
|---------|---------|
| Standard IRI | `https://loanops.local/ontology/namedGraph/{id}` via `named_graph_iri()` |
| Per-repo EAKG | `…/namedGraph/{repository_id}` |
| Applications / cross_app | `…/namedGraph/applications`, `…/namedGraph/cross_app` |
| Process | `…/namedGraph/process_account_maintenance` |
| SOP concepts | `…/namedGraph/sop_concepts_{domain}` |
| SOP KG URN | `urn:loanops:sop_kg:{domain}:{page_id}` (bypasses helper) |

Provider: `HttpSparqlGraphStore` (local GraphDB Free; Neptune SigV4 in AWS). **SKOS packs are not uploaded to GraphDB on publish** — turtle stays in KV.

### A.9 Vector store (Qdrant status)

**Qdrant is removed (ADR-034).** Runtime providers: `pgvector`, `ai_search`. Forbidden-import tests ban `qdrant_client`.

| Namespace / store | Use |
|-------------------|-----|
| `vs_docs` | SOP/doc chunks |
| `vs_api_ops_{env}_{hash}` | ApiIndex operations |
| `vs_ontology_concepts` | Approved concept embeddings (query boost) |
| `vs_graphrag_summaries` | Optional GraphRAG |
| `eakg_capability_embeddings` | Capability vectors in artifact store JSONB (not pgvector) |

Vocabulary duplicate suggestions embed **in-process** via embedding provider; they do **not** query a dedicated vocab NN table.

### A.10 MCP tools and agent integration

| Tool | Reachable? | Notes |
|------|------------|-------|
| `search_docs`, SSE/API tools, EAKG explain/impact/code | Yes (scoped) | |
| `query_sop_knowledge` | **No** | Missing from `mcp_server/policy.py`, `scopes.py`, AgentCore `_SSE_ANSWER_TOOLS` |
| SKOS `resolve_term` / `expand_vocabulary` | **Missing** | Expansion happens inside `DocsService._expand_query_terms` only, hardcoded domains `("escrow", "hardship")` |

Leak risks: capability SPARQL tools ignore `hasReviewStatus` unless `CAPABILITY_KG__APPROVED_ONLY`; `impact_of_change` returns `pending_review` by default; `query_sop_knowledge` (if wired) scans all graphs / non-partitioned KV.

### A.11 Configuration, CLI, tests, deployment

- Settings: `packages/common/settings.py` (single source; pipeline params for vocab — no new env block).
- CLI: `python -m packages.eakg`, `python -m packages.pipelines start semantic_vocabulary`.
- Deps present: `rdflib`, `pyshacl`, `tree-sitter`, `spacy`, `markitdown`. **Absent:** `docling`, `openpyxl`.
- Tests: substantial EAKG semantic suite under `packages/eakg/tests/`; CI eval-gate does **not** run full pytest/mypy.
- Terraform: ECS agent-api + mcp-server, Aurora pgvector, Neptune; **no Dockerfiles in repo**; ALB omits `/ontology*` and `/kg*`; no scheduled semantic discovery jobs.

---

## B. Target Architecture

### B.1 Design thesis

**Multiple source-specific adapters → one event-sourced candidate/evidence pipeline → shared semantic processing + HITL governance → connected knowledge models (SKOS, Domain Ontology, Engineering KG, Capability KG, Process Graph) → approved-only MCP/agent consumption.**

Do not merge vocabulary extraction into `code_to_eakg`. Do not create a parallel platform. Extend ADR-036.

### B.2 Layers A–G

| Layer | Intent |
|-------|--------|
| **A** Source registry & watermarks | Common registration: type, id, config, version/hash, last success, delete/modify detection, retry. |
| **B** Source adapters | Deterministic (code/API/SQL) vs unstructured (docs + gated NLP/LLM). Role: **generate** preferred terms vs **corroborate**. |
| **C** Candidate/evidence contract | Existing `SemanticCandidate` + generalized evidence locator; preserve source forms; version extraction method. |
| **D** Shared semantic processing | Normalize, termhood, queue cap, lexical + pgvector blocking, grounded LLM, typed relation check — **never auto-merge**. |
| **E** Governance | decide/publish; candidate ≠ approved; SHACL at publish. |
| **F** Knowledge models | Coexist and link via opaque SKOS URIs + `hiddenLabel` + explicit cross-model predicates. |
| **G** Runtime | MCP/agent consume **approved** packs and GraphDB graphs only. |

### B.3 Architecture diagram

```mermaid
flowchart TB
  subgraph sources [Enterprise Sources]
    sDocs["Confluence / SOPs / PDF / DOCX"]
    sCode["C# Roslyn / TS-JS / Python"]
    sApi["OpenAPI / GraphQL"]
    sSql["SQL Server Schema / DDL"]
    sWork["JIRA / Excel gated"]
  end

  subgraph ingest [Layer A and B]
    reg["Unified Source Registry and Watermarks"]
    det["Deterministic Adapters Corroborate-First"]
    nlp["Unstructured Adapters SOP Doc PII Scrub"]
  end

  subgraph contract [Layer C]
    cand["SemanticCandidate + EvidenceLocator"]
  end

  subgraph sem [Layer D]
    norm["Normalize + Signature Remap"]
    score["Termhood + Queue Cap"]
    nn["pgvector NN Blocking"]
    llm["Grounded LLM + Relation Check"]
  end

  subgraph gov [Layer E]
    review["decide + Knowledge Studio"]
    shacl["pySHACL Publish Gate"]
  end

  subgraph models [Layer F]
    skos["SKOS Pack SemVer + GraphDB"]
    onto["Domain Ontology"]
    eakg["Engineering and Capability KG"]
    proc["Business Process Graph"]
    pgv["pgvector Approved Concepts"]
  end

  subgraph runtime [Layer G]
    mcp["MCP Approved-Only Tools"]
    agent["AgentCore Expansion + Context"]
  end

  sDocs --> reg
  sCode --> reg
  sApi --> reg
  sSql --> reg
  sWork --> reg
  reg --> det
  reg --> nlp
  det --> cand
  nlp --> cand
  cand --> norm --> score --> nn --> llm --> review --> shacl
  shacl --> skos
  skos --> onto
  skos --> pgv
  skos -. "hiddenLabel exactMatch" .-> eakg
  skos -. "mentionsConcept" .-> proc
  skos --> mcp
  onto --> mcp
  eakg --> mcp
  proc --> mcp
  pgv --> mcp
  mcp --> agent
```

### B.4 Serialization

- **Candidates / decisions:** JSON event streams (existing artifact store) — keep.
- **Approved packs:** Turtle (primary) + NT / JSON-LD via `serialize_artifact` — keep; **also** upload release graph to GraphDB named graph (new).
- **Evidence locator:** JSON object `{source_type, source_id, source_version, locator, quote, quote_hash, stale}` — already partially implemented; finish fold + UI.

---

## C. Gap Analysis

| Capability | Current Status | Existing Implementation | Gap | Recommended Action | Priority |
|---|---|---|---|---|---|
| SOP vocabulary discovery | Implemented | `semantic/vocabulary.py`, catalog `semantic_vocabulary` | Precision still low vs gold | Keep; measure; tune cap/prompts after Phase 0 | P1 |
| Termhood + queue cap | Implemented | `termhood.py` | — | Retain | — |
| Identifier normalize + migrate | Implemented | `state.normalize_label`, `signature_migrate.py` | Operators must run migrate | Document + runbook | P1 |
| Generalized evidence locator | Partially Implemented | write path in vocabulary/structured; fold/UI incomplete | Fold drops fields; EvidenceDrawer legacy-only | Fix fold + UI | P0 |
| Structured corroboration consumer | Implemented | `structured_vocab.py` | Empty index without producer | Build EAKG/OpenAPI → index producer | P1 |
| Structured index producer | Missing | — | Cannot corroborate from live EAKG | New pipeline/module | P1 |
| Embedding NN dedup (in-batch) | Partially Implemented | `_duplicate_suggestions` | No typed relation; no store-wide NN | Add relation check; later pgvector vocab index | P1/P3 |
| Typed relation classification | Missing | — | Stewards guess Merge vs Alt | LLM classify capped pairs | P1 |
| Candidate/approved separation | Implemented | proposals + SemVer release | — | Retain | — |
| decide: split / alt_label / defer | Implemented | `ontology_review.py` | UI/API gaps; no `replaced_by` | Complete UI + deprecate link | P1 |
| SHACL publish gate | Partially Implemented | `core.shapes.ttl` + self-check | Soft comment fallback; orphan metadata shapes; kg_extract broken | Fix tuple bug; real vocab shapes; load metadata shapes | P0/P1 |
| SKOS pack → GraphDB | Missing | turtle in KV only | Agents cannot SPARQL approved vocab | Upload on publish | P1 |
| EAKG .NET / OpenAPI extract | Implemented | Roslyn, spec_cache | Not wired to vocab index | Producer bridge | P1 |
| JS/TS backend routes | Partially Implemented | tree-sitter Express/Fastify | No React/FE; limited frameworks | Extend carefully | P2 |
| SQL schema adapter | Missing | Db client query-only | No tables/columns as evidence | INFORMATION_SCHEMA adapter, corroborate-first | P2 |
| GraphQL adapter | Missing | — | — | Defer until consumer demand | P3+ |
| Confluence crawl | Implemented | Docs crawl + MarkItDown HTML | No CQL lastModified; attachment skip | Improve watermark; optional attachment policy | P2 |
| PDF/DOCX | Missing | MarkItDown unused for binaries | — | Local MarkItDown adapter before Docling | P2 |
| Excel | Missing | no openpyxl | PII risk | Gate behind policy (Phase 2+) | P4 |
| JIRA | Missing | Wiki stubs | PII / auth | Gate behind P6 policy | P4 |
| Unified multi-kind source registry | Missing | App registry ≠ vocab sources | — | Thin SourceAdapter registry beside EAKG | P1 |
| Incremental watermarks (all sources) | Partially Implemented | git commit, crawl version, api hashes | Vocab pipelines `no_hash_policy`; global crawl_hash bug | Fix docs hash; extend freshness | P0/P1 |
| pgvector (product vectors) | Implemented | Docs, ApiIndex, ontology_concepts | Vocab dedup not using store | Optional Phase 3 | P3 |
| Qdrant | Missing (removed) | ADR-034 | Prompt assumed Qdrant | **Do not reintroduce** | — |
| MCP term resolve | Missing | Docs expansion only | Hardcoded domains; no tool | Approved-only MCP tools | P5 |
| `query_sop_knowledge` | Partially Implemented | Registered; blocked by policy/scopes | Unreachable; KV not domain-scoped | Wire + harden | P0 |
| API auth for ontology/pipelines | Partially Implemented | Some X-API-Key | Open key mint; open pipeline runs | Close before multi-source | P0 |
| ALB `/ontology*` `/kg*` | Missing | Terraform ECS routes | Studio/KG unreachable via ALB | Add routes + Dockerfiles | P5 |

---

## D. Critical Architectural Questions

### 1. Can the existing EAKG pipeline be extended to support all these sources?

**Recommendation:** **No as a single mega-pipeline.** Extend **adapters + shared semantic layer**; keep EAKG for engineering graphs.

**Rationale:** EAKG onboard is git-clone + API surface + RDF for apps. Vocabulary needs HITL SKOS governance and multi-kind sources (docs, tickets, sheets) that are not repositories.

**Evidence:** `onboard.py`, `sync.py` vs `semantic/vocabulary.py`, `discover.py` (separate catalog pipelines).

### 2. Which source adapters already exist?

**Code/API:** .NET Roslyn+regex, Python FastAPI/Flask, Node Express/Fastify, OpenAPI cache/enrich, Graphify AST.  
**Docs:** Confluence REST v2 + MarkItDown HTML, local MD.  
**Vocab NLP:** structural + LLM in `vocabulary.py`.  
**SQL runtime:** read-only query client (not schema adapter).

### 3. Which source adapters are missing?

SQL schema/DDL, GraphQL, Java, React/FE symbols, PDF/DOCX/Excel, JIRA ingest, and the **structured_index producer** from existing EAKG/OpenAPI outputs.

### 4. Should candidate extraction be a separate module or part of EAKG?

**Recommendation:** **Separate module under `packages/eakg/semantic/` (and thin adapters)**, not inside `code_to_eakg`. Shared artifact store + GraphDB + providers.

**Rationale:** Different trust model (propose vs structural EAKG auto-approve paths), different watermarks, different stewards.

### 5. Should all adapters produce the same candidate/evidence contract?

**Recommendation:** **Yes.** One `SemanticCandidate` + evidence locator; adapters may emit intermediate symbol records that map into that contract (or into `structured_index` for corroboration).

**Evidence:** ADR-036 `layer` field; `coerce_evidence` / `_sop_evidence` / `_make_evidence`.

### 6. How should structured and unstructured extraction differ?

| Track | Method | Default role |
|-------|--------|--------------|
| Structured (code, OpenAPI, SQL, GraphQL) | Deterministic parsers | **Corroborate** (hiddenLabel + evidence); rare unmatched preferred terms via score+cap |
| Unstructured (SOP, PDF, DOCX) | Layout → text + statistical/LLM ATE | **Generate** preferred-term candidates |
| High-PII (JIRA, Excel, free SQL) | Gated connectors + Presidio | Deferred; local-model policy TBD |

### 7. How should cross-source entity resolution work?

Normalize → signature match → lexical → pgvector blocking → **typed relation suggestion** → steward confirm. Persist cross-model links as explicit triples (`loanops:representsConcept` / `skos:exactMatch` / `hiddenLabel`), not silent merges.

### 8. How to prevent false merges?

Keep ADR-036: embeddings never auto-merge; `requires_review: true`; governance denylist; optional mute Merge UI when relation ≠ exact_synonym; measure false-merge rate in eval report.

### 9. How to connect SQL tables, API ops, code symbols, and Confluence concepts?

Approved SKOS concept IRI is the hub. Attach:

- Code/API/SQL identifiers as `skos:hiddenLabel` + evidence locators during corroboration.
- GraphDB engineering nodes linked with `loanops:representsConcept` (proposed predicate) to the SKOS IRI after steward confirmation or high-confidence exact normalize match under policy.
- SOP sections via existing `mentionsConcept` / `docs.section_concepts` from **approved** pack only.

Example: `Payment Schedule` (SKOS) ←hiddenLabel— `PaymentSchedule` (SQL) ←representsConcept— `GetPaymentSchedule` (API) ←— `PaymentScheduleService` (code).

### 10. Domain Ontology now or stabilize Controlled Vocabulary first?

**Recommendation:** **Stabilize Controlled Vocabulary first** (Phase 0–1 quality gates). Domain Ontology classes/properties already partially exist in ontology layer + core TTL; deepen in Phase 4 after precision@K / κ improve.

### 11. Incremental ingestion and source changes?

Per-adapter watermarks (commit SHA, Confluence version, schema hash, spec_hash). Idempotent content-hash of emitted candidates. Fix docs global `crawl_hash` bug. Extend `pipelines/freshness.py` beyond ApiIndex/docs for semantic jobs. Detect deletes → mark evidence `stale`, never erase decisions.

### 12. Candidate vs approved storage and versioning?

Keep event-sourced proposals/decisions + SemVer packs. Add GraphDB upload of approved pack. Optional git export under `data/ontology/domains/` when operators run export.

### 13. SHACL in publication?

Blocking at publish for core + **vocab-specific** shapes (required definition, unique prefLabel per scheme/language). Fix kg_extract to unpack `(conforms, report)`. Load `sop_metadata.shapes.ttl`. Stop substituting label for missing definition in a way that defeats the shape (or require real definitions for approve).

### 14. What stays in GraphDB, pgvector, and app DB?

| Store | Contents |
|-------|----------|
| **GraphDB / Neptune** | Engineering KG, capability RDF, process graphs, SOP concept/KG named graphs, **approved SKOS packs** (target) |
| **pgvector** | Doc chunks, API ops, ontology_concepts, optional vocab blocking index |
| **Postgres artifact store** | Registry, proposals, decisions, KV packs/pointers, crawl/embed manifests, pipeline runs |
| **Not Qdrant** | — |

### 15. MCP changes for safe exposure?

Wire `query_sop_knowledge` into policy/scopes/AgentCore; domain-partition KV; filter SPARQL to active pack graphs; default `CAPABILITY_KG__APPROVED_ONLY=true` for agent-facing tools; add `resolve_term` / `expand_vocabulary` (approved only); never expose proposal streams as tools; close open key-mint and unauthenticated pipeline dispatch.

---

## E. Proposed Repository Changes

### E.1 Modify (existing)

| Path | Change |
|------|--------|
| `packages/eakg/semantic/state.py` | Fold: preserve/union `hidden_labels`, `source_forms`, `label_generated`, `extraction`, `signals`, `composite_score`, `alt_labels` |
| `packages/eakg/semantic/kg_extract.py` | Unpack `validate_graph` tuple; emit shape-required properties; fail closed on SHACL |
| `packages/docs/ingest.py` | Per-page unchanged check without global crawl_hash false invalidation |
| `packages/mcp_server/policy.py`, `packages/common/scopes.py`, `packages/agent_core/_agent.py` | Allow-list `query_sop_knowledge` |
| `packages/tools/modular_tools.py` | Domain-scope SPARQL + KV; safe literal escaping |
| `apps/agent_api/ontology_routes.py`, `mcp_routes.py`, `pipeline_routes.py` | Auth on key mint and pipeline runs |
| `packages/eakg/semantic/release.py` | Upload pack turtle to GraphDB; tighten definition handling |
| `packages/capability_kg/shapes/` | Load `sop_metadata.shapes.ttl`; add vocab shapes |
| `packages/docs/service.py` | Domain list from `ontology.domains` / config, not hardcoded pair |
| `apps/web_ui/src/studio/components/EvidenceDrawer.tsx`, `CandidatePanel.tsx` | Generalized evidence; deprecate/`replaced_by`; relation chips |
| `infra/terraform/modules/ecs/main.tf` | Route `/ontology*`, `/kg*` |
| `pipelines/freshness.py` / catalog | Hash policy for semantic jobs where feasible |

### E.2 New (proposed paths)

| Proposed path | Purpose |
|---------------|---------|
| `packages/eakg/semantic/adapters/protocol.py` | `SourceAdapter` Protocol: `source_type`, `list_changes(watermark)`, `extract() -> symbols\|sections` |
| `packages/eakg/semantic/adapters/structured_index_build.py` | Build `semantic.structured_index.{domain}` from `RepoInterface` + OpenAPI |
| `packages/eakg/semantic/adapters/sql_schema.py` | SQL Server INFORMATION_SCHEMA → symbols (Phase 2) |
| `packages/eakg/semantic/adapters/markitdown_files.py` | Local PDF/DOCX via existing MarkItDown (Phase 2) |
| `packages/eakg/semantic/relation_check.py` | Typed relation classify on duplicate pairs |
| `packages/pipelines/catalog.py` entries | e.g. `semantic_structured_index`, later `semantic_sql_schema` |
| MCP tools in `mcp_server/server.py` | `resolve_term`, `expand_vocabulary` (Phase 5) |

Mark proposed paths as **proposed** until implemented; do not invent packages outside `eakg/semantic` / pipelines without need.

### E.3 Interfaces and contracts

```text
SourceAdapter
  id, source_type, domain_rule
  watermark_get/set
  extract(force) -> StructuredIndex | SectionBatch

EvidenceLocator
  source_type, source_id, source_version, locator, quote?, quote_hash, stale

SemanticCandidate  (extend fold to keep)
  + source_forms, label_generated, extraction, signals, composite_score
  + hidden_labels union on corroboration
```

### E.4 Configuration

Prefer **pipeline params** (ADR-036). Avoid new env sprawl. New providers only when JIRA/Excel need CredentialBroker extras (approval required).

### E.5 Dependencies

| Keep / use | Defer |
|------------|-------|
| rdflib, pyshacl, tree-sitter, markitdown, spacy (optional assist), aioodbc | docling, openpyxl, qdrant-client, new microservice frameworks |

---

## F. Phased Implementation Roadmap

Phases reordered vs the prompt: **hardening first**, then foundation bridge, then controlled expansion.

### Phase 0 — Hardening & Stabilization

**Objective:** Make existing SOP vocabulary + KG path trustworthy before multi-source expansion.

| Epic | Task | Description | Deps | Priority | AC | Size |
|------|------|-------------|------|----------|----|------|
| P0-Fold | Fix fold field loss | Preserve/union hidden_labels, source_forms, signals, composite_score, label_generated, extraction, alt_labels | — | P0 | Unit tests prove corroboration + UI fields survive fold | M |
| P0-SHACL | Fix kg_extract validate_graph | Unpack tuple; quarantine/write correctly; emit required RDF props | — | P0 | Integration test uploads named graph when conforms | M |
| P0-Docs | Fix embed unchanged check | Per-page version/content hash without global crawl_hash false miss | — | P0 | Single page edit re-embeds one page | S |
| P0-MCP | Wire query_sop_knowledge | policy + scopes + AgentCore; domain partition KV | — | P0 | Tool callable; other-domain sections excluded | M |
| P0-Auth | Close open endpoints | Auth on `/ontology/keys`, `/mcp/keys`, pipeline runs; tighten mcp tools/call | — | P0 | Unauthenticated mint/run rejected | M |
| P0-Approved | Capability approved_only | Default agent path to approved relationships/ops | — | P0 | pending_review not returned to agent by default | S |
| P0-Eval | Escrow precision baseline | Report-only precision@50/100 + evidence-validity after fixes | Fold | P0 | Numbers recorded in pilot report; gates unchanged | S |

**Tests:** extend `test_structured_vocab.py`, `test_semantic_kg_prov.py`, docs ingest tests, mcp/scopes tests.  
**Risks:** SHACL may start failing once tuple bug fixed — fix RDF emission in same PR.  
**Reuse:** existing semantic modules, artifact store, Studio UI.

### Phase 1 — Unified Vocabulary Foundation & Structured Bridge

**Objective:** Common adapter contract + wire existing code/OpenAPI into corroboration; improve steward UX and publish fidelity.

| Epic | Task | Description | Deps | Priority | AC | Size |
|------|------|-------------|------|----------|----|------|
| P1-Adapter | SourceAdapter protocol | Watermark + extract interface; register Confluence + EAKG structured | P0 | P1 | New adapter implements protocol without changing fold | M |
| P1-Index | structured_index_build | From RepoInterface + OpenAPI → `semantic.structured_index.{domain}` | P0-Fold | P1 | enable_structured=true corroborates escrow symbols | L |
| P1-Relation | Typed relation check | Cap pairs; cache; drop unrelated; never merge | P0 | P1 | Suggestions carry relation; tests for flip/cache | M |
| P1-SHACL | Vocab shapes + metadata shapes load | Required definition; unique prefLabel; wire orphan TTL | P0-SHACL | P1 | Publish blocks empty defs when configured | M |
| P1-Graph | Upload SKOS pack to GraphDB | Named graph per domain/version or active | P1-SHACL | P1 | SPARQL finds prefLabel after publish | M |
| P1-UI | Evidence + deprecate replaced_by | Generalized locator; deprecate link | P0-Fold | P1 | Studio shows source_type; replaced_by in turtle | M |

**Reuse:** `structured_vocab.py`, `release.py`, CandidatePanel, GraphDB upload helper.  
**New:** adapter protocol + index builder + relation_check module.

### Phase 2 — Controlled Multi-Source Expansion

**Objective:** Add high-value structured/doc adapters with corroborate-first policy; gate PII-heavy sources.

| Epic | Task | Description | Deps | Priority | AC | Size |
|------|------|-------------|------|----------|----|------|
| P2-SQL | SQL schema adapter | INFORMATION_SCHEMA tables/columns/FKs → symbols | P1-Index | P2 | Matching column names corroborate; junk filtered | L |
| P2-DocsBin | MarkItDown PDF/DOCX | Local/attachment opt-in path | P1-Adapter | P2 | One PDF SOP yields section candidates | M |
| P2-Crawl | Confluence watermark | Prefer lastModified / conditional fetch | P0-Docs | P2 | Unchanged pages skip export_view body write | M |
| P2-FE | TS/React symbol extract | Limited: exported types/route constants | P1 | P2 | Symbols enter structured index; not React noise flood | L |
| P2-Gate | JIRA/Excel policy ADR | Broker + PII + local-model rule before code | — | P2 | Written ADR; no adapter until approved | S |

**Do not build JIRA/Excel extractors until P2-Gate approved.**

### Phase 3 — Cross-Source Semantic Linking

**Objective:** Entity resolution across sources; explicit cross-model links.

| Epic | Task | Description | Deps | Priority | AC | Size |
|------|------|-------------|------|----------|----|------|
| P3-NN | Vocab pgvector blocking | Index approved+proposed labels in pgvector | P1 | P3 | Dedup uses store NN; still requires_review | M |
| P3-Link | Cross-model predicates | SKOS ↔ API/SQL/code IRIs in GraphDB | P1-Graph, P2-SQL | P3 | Query Payment Schedule → table + operation | L |
| P3-Eval | False-merge metric | Report-only in vocab_eval | P1-Relation | P3 | Metric in pilot report | S |

### Phase 4 — Domain Ontology & Process Alignment

**Objective:** Deepen ontology only after vocab quality gates.

| Epic | Task | Description | Deps | Priority | AC | Size |
|------|------|-------------|------|----------|----|------|
| P4-Gate | Precision gate | Promote report-only thresholds when κ/precision ok | P0-Eval, P1 | P4 | Documented gate; no silent threshold lowering elsewhere | M |
| P4-Onto | Domain classes/properties | Steward-approved OWL from ontology layer | P4-Gate | P4 | Pack includes validated classes | L |
| P4-Process | Align process steps to SKOS | Account-maintenance steps cite concept IRIs | P3-Link | P4 | Process graph SPARQL joins vocab | M |

### Phase 5 — Agent Integration

**Objective:** Safe runtime consumption.

| Epic | Task | Description | Deps | Priority | AC | Size |
|------|------|-------------|------|----------|----|------|
| P5-MCP | resolve_term / expand_vocabulary | Approved packs only | P1-Graph, P0-MCP | P5 | Unapproved labels never returned | M |
| P5-Docs | Dynamic domain expansion | Replace hardcoded escrow/hardship | P5-MCP | P5 | New domain expands after publish | S |
| P5-Deploy | ALB + Dockerfiles + CI | Route ontology/kg; image build; pytest in CI | P0-Auth | P5 | External Studio hits /ontology | L |

---

## G. Architecture Decisions

| Decision | Choice | Alternatives considered | Trade-off |
|----------|--------|-------------------------|-----------|
| Vector DB | **Keep pgvector (ADR-034)** | Reintroduce Qdrant | Prompt assumed Qdrant; code forbids it. One vector product. |
| Platform shape | **Extend ADR-036 semantic layer** | New vocab microservice / greenfield | Avoids duplicate governance and packs. |
| EAKG vs Vocab | **Separate pipelines, shared store** | Fold all sources into `code_to_eakg` | Preserves engineering vs terminology trust models. |
| Structured sources | **Corroborate-first** | All identifiers as preferred terms | Protects steward queue precision. |
| Merging | **Never on embeddings alone** | Auto-merge threshold | Matches Talisman governance + ADR-036. |
| Binary docs | **MarkItDown first** | Docling immediately | Dependency already present; Docling only if quality fails. |
| Graph vs vectors | **GraphDB for identity/relations; pgvector for retrieval** | Stuff SKOS only in vectors | SPARQL + citations need RDF. |
| LLM publish | **Forbidden** | AI auto-approve | Governance denylist already encodes this. |

---

## H. Risks and Open Questions

### Risks

1. **Precision debt:** Expanding sources before Phase 0/1 recreates escrow-scale noise at larger scale.  
2. **Fold/UI drift:** Until fold is fixed, stewards cannot trust scores/hidden labels.  
3. **SHACL surprise:** Fixing kg_extract may quarantine all pages until RDF emission matches shapes.  
4. **Auth exposure:** Open key mint / pipeline run is unacceptable once multi-source credentials exist.  
5. **Named graph IRI split:** Mixing `namedGraph/…` and `urn:loanops:sop_kg:…` complicates SPARQL; standardize in Phase 1 Graph upload design.  
6. **Capability leak:** Unapproved EAKG edges reachable via MCP until `approved_only` defaults flip.

### Open questions (need product / domain owner)

1. **FR-017 domain routing:** How do repository_ids / SQL catalogs map to vocab domains?  
2. **PII / local-model boundary:** Which JIRA/SQL/Excel classes may leave the VPC?  
3. **Definition requirement:** Block publish on empty `skos:definition`, or warn-only for legacy packs?  
4. **SKOS GraphDB graph naming:** One active graph per domain vs versioned graphs + pointer?  
5. **React/FE in scope:** Is UI code a vocabulary source or noise for v1?  
6. **Owner publish policy:** Require configured `semantic.governance.{domain}` for all production domains?

---

## Appendix — Quick reference paths

| Concern | Path |
|---------|------|
| Vocab discovery | `projects/LoanOps.Eakg/packages/eakg/semantic/vocabulary.py` |
| Candidate model | `projects/LoanOps.Eakg/packages/eakg/semantic/state.py` |
| Publish / SKOS | `projects/LoanOps.Eakg/packages/eakg/semantic/release.py` |
| Review decide | `projects/LoanOps.Eakg/packages/eakg/ontology_review.py` |
| Pipelines | `projects/LoanOps.Pipelines/packages/pipelines/catalog.py` |
| EAKG onboard | `projects/LoanOps.Eakg/packages/eakg/onboard.py` |
| Docs crawl | `projects/LoanOps.Docs/packages/docs/crawl_pipeline.py` |
| Graph store | `provider_contracts/provider_contracts/graph_store/` |
| Vector store | `provider_contracts/provider_contracts/vector_store/pgvector.py` |
| MCP server | `projects/LoanOps.McpServer/packages/mcp_server/server.py` |
| Studio UI | `apps/web_ui/src/studio/` |
| Spec package | `.ai/specs/vocabulary-multi-source/` |
| Parent ADR | `decisions.md` (ADR-034, ADR-036) |

---

*End of assessment. This document does not modify runtime code.*

# Offline / batch pipelines (source → knowledge)

How raw data becomes knowledge (or a search index) so AI tools can find and use it
without reading full codebases or SOP folders every turn.

**Default ops mode (D10):** run transforms by hand when needed. Schedulers / CI
schedules are optional later. How-to commands live in
[`EAKG_INDEX_SCHEDULE.md`](EAKG_INDEX_SCHEDULE.md) and package CLIs — not here.

Related: [`EAKG_COMMITTED_VS_LOCAL.md`](EAKG_COMMITTED_VS_LOCAL.md),
[`ENGINEERING_GRAPH_ANALYSIS.md`](ENGINEERING_GRAPH_ANALYSIS.md),
[`ARCHITECTURE.md`](../ARCHITECTURE.md) §11 (RAG).

### Where outputs live

| Mode | Switch | Stores |
|---|---|---|
| **Product** | `EAKG_STORE__BACKEND=postgres` | GraphDB/Neptune + Postgres + pgvector — **no S3**, no repo file truth |
| **File** (tests/offline) | `EAKG_STORE__BACKEND=file` | `data/pipeline_store/{GraphDb,Postgres,Pgvector}/` mirrors those stores |

---

## Data → knowledge (AI-accessible)

| Transform | Raw data | Knowledge / index | AI tools use it for |
|---|---|---|---|
| **Code → EAKG (KG)** | App source (controllers, extractors) | Capability / app RDF shards | “What can this app do?” / impact |
| **OpenAPI → EAKG (KG)** | API specs | Same EAKG, richer ops + summaries | Discovery with better labels |
| **OpenAPI → ApiIndex vectors** | API specs | Searchable operation vectors (+ sidecar) | Fast find-the-right-call |
| **EAKG → capability embeddings** | Capability text in the KG | `embeddings.json` | Natural language → capability |
| **Crawl Confluence spaces** | Allowlisted Confluence spaces | `sop_page_cache` + crawl manifest + raw section links | Input for link graph + embeddings |
| **SOP → link graph** | Raw section hyperlinks | `docs.doc_links` (section edges + provenance) | One-hop linked-section expand at query time |
| **SOP → docs embeddings** | Crawl cache / live Confluence | Vectors + tsvector in namespace `docs` (pgvector) | Hybrid cited policy answers |
| **Semantic discover** | Crawled SOP sections (manual) | Proposed candidates per layer (vocab/meta/taxo/thes/onto/CQ) | HITL semantic packs (ADR-036) |
| **Semantic assist** | Active pack + SOP sections | Findings + proposed gap terms/edges only | Never publishes (ADR-036 amend) |
| **SOP → ontology discovery** | SOP sections (manual) | Pending ontology-layer candidates | HITL SemVer domain packs |
| **SOP → knowledge graph** | Active semantic pack + SOPs | GraphDB `sop_kg/*` + `docs.section_concepts` | Governed facts + concept boost |
| **SOP → ontology concepts** | Approved releases (alias: KG mentions) | `docs.section_concepts` | Concept boost + RDF |
| **Ontology → concept embeddings** | Approved concepts | Namespace `ontology_concepts` | Non-citable concept match |
| **SOP → GraphRAG (doc KG)** | `docs.doc_links` + SOP corpus | Document communities / topic map | Multi-doc context (off by default) |
| **Code → Engineering KG** | App AST (Graphify on clones) | `engineering/graph.json` (+ links) | “Where in code is this op?” (dev; not main chat discovery) |

```text
Raw world          Transform              Knowledge AI can grab
─────────          ─────────              ─────────────────────
Code / OpenAPI  →  EAKG RDF            →  capability menu + ownership
OpenAPI         →  ApiIndex vectors    →  find callable ops fast
EAKG text       →  capability vectors  →  natural-language match
SOPs            →  doc vectors         →  cited policy answers
SOPs            →  GraphRAG            →  related-policy context
Code AST        →  Engineering KG      →  code wiring (optional)
```

**Two jobs**

1. **Knowledge** — structured facts (KG): apps, capabilities, doc communities, code structure  
2. **Easy AI access** — vectors / indexes so tools retrieve the right slice in one call  

Product chat mainly uses: **EAKG + ApiIndex + docs (+ GraphRAG if on)**.  
Engineering KG is optional code navigation, not the default agent menu.

---

## Pipeline summary

| Name | Source (input) | Output | Example (one line) | Description |
|---|---|---|---|---|
| **EAKG sync** (repo / nightly / audit) | Registered app repos (git), OpenAPI, TAAC, extractors | **Product:** GraphDB + Postgres. **File:** `pipeline_store/GraphDb` + `Postgres/` | OpenAPI `getPaymentSchedules` → named graph / interface row | Enterprise map of apps, APIs, capabilities, and cross-app links |
| **API index refresh** | EAKG registry + OpenAPI specs | **Product:** Postgres ops + pgvector. **File:** `Postgres/operations/` (+ optional `Pgvector/` sidecar) | public_id `loanservices:getPaymentSchedules` | Searchable menu of callable API operations |
| **Crawl Confluence spaces** (`crawl_confluence_spaces`) | Allowlisted spaces / seeds | `sop_page_cache`, `docs.crawl_manifest`, `docs.raw_section_links` | Space SC page → section keys + links | Org-wide SOP crawl with version skip (ADR-035) |
| **SOP → link graph** (`sop_to_link_graph`) | Raw section links + manifest | `docs.doc_links` | Section A → section B hyperlink edge | Provenance-bearing section graph for query expand |
| **SOP / policy ingest** (`sop_to_doc_embeddings`) | Crawl cache / live Confluence | Vector namespace `docs` (pgvector + tsvector) | Confluence page → chunk in `docs` | Hybrid search; stable chunk metadata (no stamped links/concepts) |
| **Semantic vocabulary** (`semantic_vocabulary`) | Crawled SOPs | Proposals `semantic:vocabulary:<domain>` | Term → proposed | ADR-036 Stage 1; never mutates packs |
| **Semantic metadata schema** (`semantic_metadata_schema`) | Crawl page/section fields | Proposals `semantic:metadata_schema:<domain>` | Field → proposed | ADR-036 Stage 2 |
| **Semantic taxonomy** (`semantic_taxonomy`) | Approved vocabulary + headings | Proposals `semantic:taxonomy:<domain>` | broader/narrower → proposed | ADR-036 Stage 3; requires approved vocab |
| **Semantic thesaurus** (`semantic_thesaurus`) | Approved vocab + embeddings + links | Proposals `semantic:thesaurus:<domain>` | related/closeMatch → proposed | ADR-036 Stage 4; no auto-merge |
| **Semantic ontology** (`semantic_ontology`) | SOP sections (manual) | Proposals `ontology:<domain>` | Class/property → proposed | ADR-036 Stage 5; no embedding auto-merge |
| **Semantic competency questions** (`semantic_competency_questions`) | Pack + SOPs | Proposals `semantic:competency_question:<domain>` | CQ → proposed | ADR-036 amend; coverage checks |
| **Semantic assist** (`semantic_assist`) | Pack + SOPs | `semantic.assist.<domain>` findings + proposed vocab/taxo | Gap note → proposed | ADR-036 amend; never decide/publish |
| **SOP → knowledge graph** (`sop_to_knowledge_graph`) | Active pack + crawl | GraphDB named graphs + section_concepts | Page fact + quote hash | Stage 6; `mode=full\|mentions`; requires ontology |
| **Ontology concept embeddings** | Approved concepts | Namespace `ontology_concepts` | Label+definition → vector | Non-citable boost source |
| **GraphRAG build** | `docs.doc_links` + SOP corpus | **Product:** Postgres `eakg_graphrag`. **File:** `Postgres/graphrag/` | Escrow SOP cluster → communities id `c0001` | Soft-fails if link graph missing; off by default |
| **EAKG capability embeddings** | Merged EAKG capability text | **Product:** Postgres embeddings table. **File:** `Postgres/embeddings.json` | capability text → vector row | Natural-language ranking for capability search |
| **TAAC refresh** | Live TAAC config via `glab` (never committed) | Local drop under `.eakg-workspace/` | GitLab TAAC config → `.eakg-workspace/taac-client-config.json` | Pulls enterprise app inventory into the workspace |
| **Eval gate** | Golden Q&A, MCP cases, live/fixture tools | Scores / pass-fail (CI or local report) | Golden `g001` escrow prompt → pass/fail + citation metrics | Quality bar for agent and tools |

### Same purpose, one writer

| Concern | Single writer | Removed duplicate |
|---|---|---|
| Capability / app map | EAKG sync (+ shared `capability_kg` library) | Single-TTL capability catalog build CLI |
| Policy vectors | `DocsService.index_directory` | Separate chunk/embed loop in old rag ingest |
| OpenAPI search sidecar | ApiIndex refresh (sidecar-only mode) | Standalone OpenAPI embed wrapper CLI |

---

## Examples (source → output)

### 1. EAKG sync

**Source (example)**
- Registry entry for `loanservices` (git URL + branch)
- OpenAPI: `getPaymentSchedules` on `/api/Loans/{loan_id}/PaymentSchedules`
- Optional TAAC app list

**Output (shape)** — product: GraphDB named graphs + Postgres rows. File mode:
```text
pipeline_store/GraphDb/named_graphs/loanservices.ttl
pipeline_store/Postgres/interface/loanservices.json
pipeline_store/GraphDb/named_graphs/cross_app.ttl
pipeline_store/Postgres/proposals/…
```

Turtle flavor (capability):
```turtle
loanops:cap_get_payment_schedules a loanops:Capability ;
    rdfs:label "get_payment_schedules" ;
    loanops:implementedBy loanops:op_getPaymentSchedules ;
    loanops:readOnly true .
```

**Why:** agent can discover “which app owns payment schedules” and what is callable.

---

### 2. API index refresh

**Source (example)**
```json
{
  "operationId": "getPaymentSchedules",
  "summary": "Get payment schedules for loan",
  "path": "/api/Loans/{loan_id}/PaymentSchedules",
  "method": "GET",
  "application_id": "loanservices"
}
```

**Output (shape)** — product: Postgres `eakg_operations` + pgvector. File mode:
```text
pipeline_store/Postgres/operations/<env>.json
pipeline_store/Pgvector/api_index/<env>/openapi_embeddings.json   # offline aid
pipeline_store/Postgres/api_index/<env>/index.manifest.json
```

`operations.json` flavor:
```json
{
  "environment": "dev",
  "operations": [
    {
      "public_id": "loanservices:getPaymentSchedules",
      "application_id": "loanservices",
      "method": "GET",
      "path": "/api/Loans/{loan_id}/PaymentSchedules",
      "summary": "Get payment schedules for loan",
      "read_only": true,
      "callable": true
    }
  ]
}
```

**Why:** API search finds the right operation by meaning or keywords.

---

### 3. SOP / policy ingest

**Source (example)** — live Confluence page (product) or file-mode
`pipeline_store/Postgres/sop_page_cache/escrow/annual-analysis.md`.

**Output** — vectors in pgvector namespace `docs`, metadata like:
```json
{
  "corpus": "sop",
  "path": "escrow/annual-analysis.md",
  "category": "escrow"
}
```

**Why:** doc search can cite Confluence-backed policy paths.

---

### 4. GraphRAG build

**Source** — same SOP corpus as ingest (live Confluence or file cache).

**Output (example)** — product: Postgres `eakg_graphrag`; file:
`pipeline_store/Postgres/graphrag/communities.json` (+ `manifest.json`).

**Why:** groups related policies so doc answers can use community context, not only one chunk.

---

### 5. EAKG capability embeddings

**Source** — capability from EAKG shards:
```text
id: get_payment_schedules
description: Get payment schedules for loan
operation: getPaymentSchedules
http_path: /api/Loans/{loan_id}/PaymentSchedules
```

**Embed text (built, then vectorized)**
```text
get payment schedules. Get payment schedules for loan. operation getPaymentSchedules.
path /api/Loans/{loan_id}/PaymentSchedules. Loans Payment Schedules. domain loan servicing.
```

**Output** — product: Postgres `eakg_capability_embeddings`; file:
`pipeline_store/Postgres/embeddings.json`:
```json
{
  "capabilities": [
    {
      "id": "get_payment_schedules",
      "text": "get payment schedules. Get payment schedules for loan. …",
      "text_hash": "a1b2c3d4e5f67890",
      "vector": [0.12, -0.04, 0.88]
    }
  ]
}
```
(`vector` shortened; real dims match the embedding provider.)

**Why:** question “when is the next payment due?” still ranks payment-schedule capability when keywords miss.

---

### 6. TAAC refresh

**Source** — live TAAC client config from GitLab (never committed).  
Synthetic fixture shape: `data/eakg/fixtures/taac-client-config.redacted.json`:
```json
{
  "Title": "Synthetic Servicing Enterprise",
  "ServiceUrls": {
    "EscrowManagerApiUrl": "https://escrowapi.example.invalid",
    "FeesApiUrl": "https://feesapi.example.invalid",
    "LoanServicesUrl": "https://loanservicesapi.example.invalid"
  }
}
```

**Output**
```text
.eakg-workspace/taac-client-config.json   # gitignored local copy
```
Then nightly / TAAC ingest can turn this into enterprise app nodes.

**Why:** EAKG knows which enterprise apps exist and their base URLs without committing secrets.

---

### 7. Eval gate

**Source (example)** — `data/golden.jsonl`:
```json
{
  "id": "g001",
  "rep_prompt": "Loan 100245 escrow jumped $35 in May — draft a reply explaining why.",
  "loan_id": "100245",
  "expected": {
    "must_cite": ["policy:escrow/annual-analysis.md", "tool:call_sse_api"],
    "must_call_tools": ["search_sse_apis", "call_sse_api", "search_docs"]
  }
}
```

**Output** — pass/fail + metric scores (local / CI artifact), e.g. citation rate, tool-call match, refusal correctness.

**Why:** stop regressions when prompts, tools, or indexes change.

---

### 8. Code → Engineering KG

**Source** — cloned app source under the EAKG workspace (AST extract).

**Output**
```text
# product: eakg_engineering table; file mode:
pipeline_store/Postgres/engineering/<id>/graph.json
pipeline_store/Postgres/engineering/<id>/links.json
```

**Why:** join API operations back to code symbols for debugging / “where is this implemented?” — not the primary MCP capability menu.

---

## Not a product pipeline — Graphify (this LoanOps repo)

| Name | Source | Output | Description |
|---|---|---|---|
| **Graphify (this repo)** | LoanOps-Agent source + docs | `graphify-out/` (`graph.json`, `graph.html`, `GRAPH_REPORT.md`) | Dev / agent **code map** for this repo. Not used by MCP discovery at request time. |
| **Graphify (optional clones)** | Cloned apps under `.eakg-workspace/` | `.eakg-workspace/graphify/<id>/` | Optional AST dump; feeds Engineering KG when wired. **Not** EAKG product truth. |

**Source (example)** — Python module with symbol `ApiSearchService`.

**Output (flavor)** — node in `graphify-out/graph.json`:
```json
{
  "id": "…_apisearchservice",
  "label": "ApiSearchService",
  "source": "projects/LoanOps.ApiIndex/packages/api_index/search.py",
  "type": "code"
}
```

**Vs EAKG / GraphRAG / Engineering KG**

| Graph | Answers |
|---|---|
| EAKG | Which **apps / APIs** exist and how they relate |
| GraphRAG | How **policy documents** connect |
| Engineering KG | How a **registered app’s code** is wired |
| Graphify (`graphify-out/`) | How **this LoanOps-Agent repo** is structured |

---

## Quick flow (mental model)

```text
App repos + OpenAPI + TAAC  ──►  EAKG shards  ──►  discovery / impact
                              └─►  ApiIndex vectors  ──►  operation search
                              └─►  capability embeddings  ──►  NL capability rank
                              └─►  Engineering KG (optional)  ──►  code wiring

Confluence SOP cache        ──►  docs embeddings  ──►  search_docs
                              └─►  GraphRAG (optional)  ──►  related-policy context

This repo source            ──►  graphify-out/  ──►  dev code map only
```

---

## Control plane (ADR-033)

Thin LoanOps-owned layer over the callables above. Does **not** replace pipeline
logic — only catalog, trigger, and run history.

| Piece | Where |
|---|---|
| Catalog + runner | `projects/LoanOps.Pipelines` (`packages.pipelines`) |
| Ledger | Postgres `eakg_pipeline_runs` (or file `Postgres/pipeline_runs/`) |
| API | `GET /pipelines/catalog`, `POST /pipelines/{id}/runs`, `GET /pipelines/runs`, `GET /pipelines/runs/{run_id}` |
| UI | Eval Portal → **Pipelines** tab |
| Child / ECS entry | `python -m packages.pipelines execute <run_id>` |
| CLI (foreground) | `python -m packages.pipelines start openapi_to_api_index --env dev` |

**Catalog:** `openapi_to_api_index`, `eakg_sync_nightly`, `code_to_eakg`,
`eakg_to_capability_embeddings`, `crawl_confluence_spaces`, `sop_to_link_graph`,
`sop_to_doc_embeddings`, `semantic_vocabulary`, `semantic_metadata_schema`,
`semantic_taxonomy`, `semantic_thesaurus`, `semantic_ontology`,
`semantic_competency_questions`, `semantic_assist`, `sop_to_knowledge_graph`,
`ontology_to_concept_embeddings`, `sop_to_graphrag`,
`code_to_engineering_kg`.

**Ledger payload fields:** `status` (`queued`\|`running`\|`succeeded`\|`partial`\|`failed`),
`params`, `triggered_by`, `report`, `error`, `started_at`, `finished_at`,
`duration_ms`, `log_path`, `quality_status`, `cascade_runs`.

**Local launch:** API inserts a `queued` row then `subprocess.Popen` the execute
command (stdout/stderr → `logs/pipelines/<run_id>.log`). Stuck `queued`/`running`
rows older than 30 minutes are marked `failed` (`stale_timeout`) before the busy check.

**Freshness:** `eakg_asset_state` stores per-app `spec_hash` / `interface_hash` after
ApiIndex runs. `GET /pipelines/catalog` returns `freshness: fresh|stale|unknown`.
`POST .../runs` accepts `cascade_downstream` to walk declared dependents in-process.

**AWS:** EventBridge Scheduler runs
`python -m packages.pipelines start openapi_to_api_index --env dev` on the existing
ECS sync task (`apiindex_schedule`, default 02:30 UTC). Step Functions deferred
until `PIPELINE_ORCHESTRATOR__PROVIDER` is approved. No Dagster.

**Postgres ApiIndex manifest:** under `EAKG_STORE__BACKEND=postgres`, reindex
seeds/writes `eakg_kv` key `api_index.manifest.{env}` so incremental embeds work
(no more tempfile-only manifests).

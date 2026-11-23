---
name: sop-hybrid-retrieval
overview: Phase 1 crawl, link graph, hybrid search, query-time expand.
todos:
  - id: p1-crawl
    content: crawl_confluence_spaces pipeline
    status: pending
  - id: p1-links
    content: sop_to_link_graph → docs.doc_links
    status: pending
  - id: p1-embed
    content: sop_to_doc_embeddings stable metadata + embed_batch
    status: pending
  - id: p1-hybrid
    content: pgvector/mock hybrid + search_docs join
    status: pending
  - id: p1-runner
    content: heartbeat, params, cascade DAG, Gate 1
    status: pending
isProject: false
---

# Plan

Implement Phase 1 per parent plan `org_hybrid_rag`. Gate 1 before Phase 2.

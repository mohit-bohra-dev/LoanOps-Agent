# SOP Hybrid Retrieval

Front door for Phase 1 of the org hybrid RAG program.

## Overview

Org-wide Confluence crawl, section-level hyperlink graph with provenance, hybrid (vector + keyword) document search, and one-hop link expansion that always fetches target section text. No ontology required.

## Executive Summary

**Status**: Approved for implementation · **Version**: 1.0.0 · **Created**: 2026-11-23

### What Gets Implemented

- `crawl_confluence_spaces` — space crawl, page_id identity, section split, version skip
- `sop_to_link_graph` — section edges → `docs.doc_links`
- `sop_to_doc_embeddings` — stable chunk metadata, embed_batch, remove deleted pages
- pgvector hybrid RRF when `query_text` is set; mock keyword scorer
- `search_docs` joins links at query time; citations `policy:<path>#<anchor>`
- Runner heartbeat, params passthrough, multi-hop cascade

### Documents

- [User Stories](./sop-hybrid-retrieval.story.md)
- [Technical Specification](./sop-hybrid-retrieval.spec.md)
- [Implementation Plan](./sop-hybrid-retrieval.plan.md)

### Gate

Gate 1: org golden slice improves recall@5 / linked-section answers; `citation_groundedness = 1.0`; full golden no regressions. Thresholds never lowered.

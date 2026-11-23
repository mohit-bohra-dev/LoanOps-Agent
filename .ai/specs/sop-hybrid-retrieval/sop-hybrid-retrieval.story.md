# SOP Hybrid Retrieval — Story

## Problem

Internal users ask about policies scattered across many Confluence spaces. Exact procedure codes need keyword match. Paraphrased questions need meaning match. Answers often live on a page reached only by a hyperlink. Today search covers seed pages only, ignores keyword text, and has no real Confluence link graph.

## Goals

- Crawl every allowlisted Confluence space into a versioned page cache.
- Retrieve by meaning and by exact wording in one search.
- Follow one real hyperlink hop and always show the linked section text plus why it was followed.
- Cite the original section (`policy:path#anchor`). Page-level cites remain valid.

## Non-goals

- Ontology discovery or concept boosting (Phase 2–3).
- Treating hyperlinks as truth without fetching target text.
- Lowering eval thresholds.
- GraphRAG community summaries as citation sources.

## User Stories

1. As an analyst, I can ask with a procedure code and get the matching SOP section.
2. As an analyst, I can ask in plain language and still get the right SOP.
3. As an analyst, when the answer is on a linked page, I see that section with link evidence.
4. As an operator, I can re-crawl spaces and only changed pages re-embed.

## Success Criteria

- Org hybrid golden slice beats baseline on recall@5 for keyword, paraphrase, and linked-section items.
- `citation_groundedness = 1.0` on the slice.
- Existing `data/golden.jsonl` does not regress.

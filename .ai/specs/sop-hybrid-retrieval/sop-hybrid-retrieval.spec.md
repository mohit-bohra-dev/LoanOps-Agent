# SOP Hybrid Retrieval — Spec

## Architecture

```text
crawl_confluence_spaces → sop_page_cache + crawl_manifest + raw_section_links
                       ├→ sop_to_link_graph → docs.doc_links
                       └→ sop_to_doc_embeddings → pgvector docs (vector + tsvector)
search_docs: hybrid → join doc_links by section_key → 1-hop fetch → rerank → cite
```

## Invariants

- Chunk metadata is stable: `page_id`, `section_key`, `path`, `heading_path`, `version`, `source_url`, `space_key`. Never stamp links or concepts onto chunks.
- Links live in `docs.doc_links` and join at query time.
- `page_id` is identity; path is `{space_key}/{slug}.md` with `-{page_id}` on collision. Seed paths for escrow/hardship preserved.
- Hyperlink expand always fetches target section text; bare links never reach the model.

## Pipelines

See plan todos. Runner: heartbeat via `heartbeat_at`; stale sweep uses heartbeat; `StartRunBody.params` merged; cascade multi-hop with visited set.

## Hybrid search

`provider_contracts` pgvector: generated `tsv` + GIN; RRF only when `query_text` given. Mock: word-overlap boost. Azure AI Search unchanged. ApiIndex does not pass `query_text`.

## ADR

ADR-035 supersedes ADR-025 for retrieval over real Confluence links. Community GraphRAG stays off by default.

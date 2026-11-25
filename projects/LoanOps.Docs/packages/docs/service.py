"""Docs search — one vector index for SOPs + wiki narratives."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from packages.docs.link_graph import DocLinkGraph
from packages.rag.chunker import MarkdownChunker
from packages.common.providers.embedding import EmbeddingProvider
from packages.common.providers.reranker import RerankerProvider
from packages.common.providers.vector_store import (
    SearchResult,
    VectorDocument,
    VectorStoreProvider,
)

DOCS_NAMESPACE = "docs"
DOCS_TOOL_NAMES = ("search_docs",)

# ADR-035 Phase 3: query-time concept hint source. Vectors here are hints, not
# a citation source; the join into docs happens by ``section_key`` only — never
# by stamping concepts into chunk metadata.
ONTOLOGY_CONCEPTS_NAMESPACE = "ontology_concepts"
SECTION_CONCEPTS_KV = "docs.section_concepts"
_CONCEPT_BOOST_MIN_CONFIDENCE = 0.8

# Frozen chunk metadata keys (doc-graphrag P1). Changing the set requires re-index.
FROZEN_META_KEYS = ("corpus", "path", "category", "state", "heading_path")

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _parse_frontmatter(text: str) -> dict[str, str]:
    """Minimal YAML-ish front-matter: ``key: value`` lines only."""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}
    out: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip()
        val = val.strip().strip("\"'")
        if key:
            out[key] = val
    return out


def relative_corpus_path(path: Path, corpus_root: Path) -> str:
    """POSIX path relative to corpus root — stable across machines."""
    try:
        return path.resolve().relative_to(corpus_root.resolve()).as_posix()
    except ValueError:
        return path.name.replace("\\", "/")


def build_chunk_metadata(
    *,
    corpus: str,
    rel_path: str,
    frontmatter: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Frozen metadata schema for indexed chunks."""
    fm = frontmatter or {}
    parts = rel_path.split("/")
    category = fm.get("category") or (parts[0] if len(parts) > 1 else "")
    state = fm.get("state", "")
    if not state and parts and parts[0] == "state-specific" and len(parts) > 1:
        stem = parts[-1].removesuffix(".md")
        state = stem.replace("-policy", "").replace("_", "-")
    meta: dict[str, Any] = {
        "corpus": corpus,
        "path": rel_path.replace("\\", "/"),
        "category": category,
        "state": state,
        "heading_path": fm.get("heading_path", ""),
    }
    if extra:
        for k, v in extra.items():
            if k == "path" and isinstance(v, str):
                meta["path"] = v.replace("\\", "/")
            elif k in FROZEN_META_KEYS and k != "path":
                meta[k] = v
            elif k not in FROZEN_META_KEYS:
                meta[k] = v
    return meta


class DocsService:
    """Index and search written documentation via provider_contracts ABCs."""

    def __init__(
        self,
        embedding: EmbeddingProvider,
        vector_store: VectorStoreProvider,
        *,
        namespace: str = DOCS_NAMESPACE,
        reranker: RerankerProvider | None = None,
        link_graph: DocLinkGraph | None = None,
        candidate_k: int = 20,
        section_concepts: dict[str, Any] | None = None,
    ) -> None:
        self._embedding = embedding
        self._store = vector_store
        self._namespace = namespace
        self._chunker = MarkdownChunker()
        self._reranker = reranker
        self._link_graph = link_graph
        self._link_graph_attempted = link_graph is not None
        self._candidate_k = candidate_k
        # ADR-035 Phase 3: ``{section_key: [{concept_id, confidence, capability_ids}]}``.
        self._section_concepts = section_concepts
        self._section_concepts_attempted = section_concepts is not None

    async def ensure_collection(self) -> None:
        dims = await self._embedding.get_dimensions()
        await self._store.create_collection(self._namespace, dims)

    async def index_markdown_text(
        self,
        text: str,
        *,
        rel_path: str,
        corpus: str = "sop",
        extra_metadata: dict[str, Any] | None = None,
    ) -> list[str]:
        """Index markdown body (live Confluence / cache) into the docs namespace.

        Embeds with a ``title > heading`` prefix for retrieval signal, but
        stores the chunk's verbatim text on the ``VectorDocument`` (no
        prefix pollution in search snippets / rerank input).

        Returns the chunk ids written (empty list for an empty document).
        """
        fm = _parse_frontmatter(text)
        meta = build_chunk_metadata(
            corpus=corpus,
            rel_path=rel_path.replace("\\", "/"),
            frontmatter=fm,
            extra=extra_metadata,
        )
        chunks = self._chunker.chunk(text, meta)
        if not chunks:
            return []

        title = str((extra_metadata or {}).get("title") or fm.get("title") or "")
        heading = str(meta.get("heading_path") or "")
        prefix = " > ".join(p for p in (title, heading) if p)

        embed_inputs = [
            f"{prefix}\n\n{chunk.content}" if prefix else chunk.content for chunk in chunks
        ]
        embeddings = await self._embedding.embed_batch(embed_inputs)

        docs: list[VectorDocument] = [
            VectorDocument(
                id=chunk.chunk_id,
                embedding=emb.vector,
                metadata={**chunk.metadata, "corpus": corpus},
                text=chunk.content,
            )
            for chunk, emb in zip(chunks, embeddings, strict=True)
        ]
        await self._store.upsert(docs, namespace=self._namespace)
        return [d.id for d in docs]

    async def index_markdown_file(
        self,
        path: Path,
        *,
        corpus: str = "sop",
        corpus_root: Path | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> list[str]:
        text = path.read_text(encoding="utf-8")
        root = corpus_root if corpus_root is not None else path.parent
        rel = relative_corpus_path(path, root)
        return await self.index_markdown_text(
            text,
            rel_path=rel,
            corpus=corpus,
            extra_metadata=extra_metadata,
        )

    async def index_directory(self, root: Path, *, corpus: str = "sop") -> int:
        total = 0
        root = root.resolve()
        for path in sorted(root.rglob("*.md")):
            # Skip underscore dirs under the corpus (e.g. nested drafts).
            # Do not skip when the corpus root itself is named _confluence.
            try:
                rel_parts = path.relative_to(root).parts
            except ValueError:
                continue
            if any(part.startswith("_") for part in rel_parts[:-1]):
                continue
            ids = await self.index_markdown_file(path, corpus=corpus, corpus_root=root)
            total += len(ids)
        return total

    async def delete_chunks(self, chunk_ids: list[str]) -> None:
        """Delete previously-indexed chunk ids (removed/re-indexed pages)."""
        if not chunk_ids:
            return
        await self._store.delete(chunk_ids, namespace=self._namespace)

    async def _fetch_by_path(
        self, query_vector: list[float], path: str
    ) -> SearchResult | None:
        hits = await self._store.search(
            query_vector,
            namespace=self._namespace,
            top_k=1,
            filter={"path": path},
        )
        return hits[0] if hits else None

    async def _fetch_by_section_key(
        self, query_vector: list[float], section_key: str
    ) -> SearchResult | None:
        hits = await self._store.search(
            query_vector,
            namespace=self._namespace,
            top_k=1,
            filter={"section_key": section_key},
        )
        return hits[0] if hits else None

    async def _get_link_graph(self) -> DocLinkGraph | None:
        """Lazily load the link graph from artifact KV ``docs.doc_links``.

        Tried at most once per ``DocsService`` instance — a constructor-
        provided graph (tests, file-based factory wiring) always wins and
        skips the KV lookup entirely.
        """
        if self._link_graph is not None:
            return self._link_graph
        if self._link_graph_attempted:
            return None
        self._link_graph_attempted = True
        try:
            from packages.eakg.artifact_store import get_eakg_artifact_store

            payload = get_eakg_artifact_store().get_kv("docs.doc_links")
            if payload:
                self._link_graph = DocLinkGraph.from_payload(payload)
        except Exception:  # noqa: BLE001 — link expand is best-effort
            pass
        return self._link_graph

    async def _get_section_concepts(self) -> dict[str, Any] | None:
        """Lazily load the ``docs.section_concepts`` join table from artifact KV.

        Tried at most once per ``DocsService`` instance. A constructor-provided
        map (tests) always wins. Returns the inner ``{section_key: [...]}`` map,
        or ``None``/empty when Phase 3 concepts have not been written yet
        (Phase 1 behavior — concept boost is skipped silently).
        """
        if self._section_concepts is not None:
            return self._section_concepts
        if self._section_concepts_attempted:
            return None
        self._section_concepts_attempted = True
        try:
            from packages.eakg.artifact_store import get_eakg_artifact_store

            payload = get_eakg_artifact_store().get_kv(SECTION_CONCEPTS_KV)
            if isinstance(payload, dict):
                inner = payload.get("sections")
                self._section_concepts = inner if isinstance(inner, dict) else payload
        except Exception:  # noqa: BLE001 — concept boost is best-effort
            pass
        return self._section_concepts

    async def _apply_concept_boost(
        self, query_vector: list[float], candidates: list[SearchResult]
    ) -> tuple[list[SearchResult], list[str]]:
        """Reorder candidates whose ``section_key`` is tagged with a query-matched
        concept (confidence ≥ 0.8) ahead of the rest, and collect related
        capability-id hints. No-op (silent) when section_concepts are absent."""
        section_concepts = await self._get_section_concepts()
        if not section_concepts:
            return candidates, []
        try:
            hits = await self._store.search(
                query_vector,
                namespace=ONTOLOGY_CONCEPTS_NAMESPACE,
                top_k=5,
            )
        except Exception:  # noqa: BLE001 — namespace may not exist yet
            return candidates, []
        if not hits:
            return candidates, []

        matched_caps: dict[str, list[str]] = {}
        for h in hits:
            meta = h.metadata or {}
            cid = str(meta.get("concept_id") or h.id)
            caps = meta.get("capability_ids") or []
            matched_caps[cid] = [str(c) for c in caps]
        matched_ids = set(matched_caps)

        boosted: list[SearchResult] = []
        rest: list[SearchResult] = []
        related: list[str] = []
        for cand in candidates:
            meta = cand.metadata or {}
            section_key = str(meta.get("section_key") or "")
            tags = section_concepts.get(section_key) or [] if section_key else []
            is_boost = False
            for tag in tags:
                if not isinstance(tag, dict):
                    continue
                cid = str(tag.get("concept_id") or "")
                if cid in matched_ids and float(tag.get("confidence") or 0.0) >= (
                    _CONCEPT_BOOST_MIN_CONFIDENCE
                ):
                    is_boost = True
                    for cap in matched_caps.get(cid, []):
                        if cap and cap not in related:
                            related.append(cap)
            (boosted if is_boost else rest).append(cand)
        return boosted + rest, related

    def _expand_query_terms(self, query: str) -> str:
        """ADR-036: append approved altLabels / narrower terms for keyword leg.

        Caps: depth-1 taxonomy expansion, max 5 extra terms. Failures are silent.
        """
        try:
            from packages.eakg.artifact_store import get_eakg_artifact_store
            from packages.eakg.semantic.release import active_version, get_release
            from packages.eakg.semantic.state import normalize_label

            arts = get_eakg_artifact_store()
            extras: list[str] = []
            for domain in ("escrow", "hardship"):
                ver = active_version(arts, domain)
                if not ver:
                    continue
                release = get_release(arts, domain, ver) or {}
                qn = normalize_label(query)
                layers = release.get("layers") if isinstance(release.get("layers"), dict) else {}
                vocab = list(release.get("candidates") or [])
                if isinstance(layers, dict):
                    vocab.extend(layers.get("vocabulary") or [])
                for c in vocab:
                    if not isinstance(c, dict):
                        continue
                    pref = str(c.get("pref_label") or c.get("label") or "")
                    pn = normalize_label(pref)
                    if pn and (pn in qn or qn in pn):
                        for alt in c.get("alt_labels") or []:
                            a = str(alt).strip()
                            if a and a.lower() not in query.lower() and a not in extras:
                                extras.append(a)
                    if len(extras) >= 5:
                        break
                tax = layers.get("taxonomy") if isinstance(layers, dict) else None
                if isinstance(tax, list):
                    for edge in tax:
                        if not isinstance(edge, dict):
                            continue
                        rel = edge.get("relation") if isinstance(edge.get("relation"), dict) else {}
                        if rel.get("predicate") != "narrower":
                            continue
                        subj = normalize_label(str(rel.get("subject_id") or ""))
                        obj = str(rel.get("object_id") or "")
                        if subj and subj in qn and obj and obj not in extras:
                            extras.append(obj)
                        if len(extras) >= 5:
                            break
                if len(extras) >= 5:
                    break
            if not extras:
                return query
            return f"{query} {' '.join(extras[:5])}"
        except Exception:  # noqa: BLE001
            return query

    async def search(self, query: str, *, top_k: int = 5) -> str:
        from contextlib import asynccontextmanager
        from collections.abc import AsyncIterator

        @asynccontextmanager
        async def _docs_span(name: str, **attrs: Any) -> AsyncIterator[Any]:
            try:
                from packages.common.providers.factory import get_telemetry_provider

                tel = get_telemetry_provider()
                async with tel.span(name, attributes=dict(attrs), kind="subtool") as ctx:
                    yield ctx
                return
            except Exception:  # noqa: BLE001
                pass
            from packages.common.providers.telemetry import trace_span

            async with trace_span(name, attributes=dict(attrs), kind="subtool") as ctx:
                yield ctx

        expanded_query = self._expand_query_terms(query)

        async with _docs_span("docs.embed", query_len=len(query)) as emb_span:
            emb = await self._embedding.embed(query)
            emb_span.output = {"dims": len(emb.vector) if emb.vector else 0}

        retrieve_k = self._candidate_k if self._reranker is not None else top_k
        async with _docs_span(
            "docs.vector_search",
            retrieve_k=retrieve_k,
            query=expanded_query[:200],
        ) as vs_span:
            hits = await self._store.search(
                emb.vector,
                query_text=expanded_query,
                namespace=self._namespace,
                top_k=retrieve_k,
            )
            hit_paths = [
                {
                    "path": str((h.metadata or {}).get("path") or h.id),
                    "score": float(h.score),
                }
                for h in hits[:10]
            ]
            vs_span.attributes["hit_count"] = len(hits)
            vs_span.attributes["hits"] = hit_paths
            vs_span.output = {"hit_count": len(hits), "hits": hit_paths}

        by_key: dict[str, SearchResult] = {}
        for hit in hits:
            meta = hit.metadata or {}
            section_key = meta.get("section_key")
            key = str(section_key) if section_key else str(meta.get("path") or hit.id)
            by_key.setdefault(key, hit)

        # "Linked from {from} via {anchor_text}" notes keyed by the fetched
        # SearchResult.id (stable across rerank reordering below).
        link_notes: dict[str, str] = {}

        link_graph = await self._get_link_graph()
        if link_graph is not None and by_key:
            async with _docs_span("docs.link_expand") as link_span:
                seed_keys = list(by_key.keys())[:3]
                added = 0
                for seed in seed_keys:
                    # Cap 5 neighbors per seed; neighbor_edges already sorts
                    # hyperlink edges ahead of parent_child/legacy ones.
                    for edge in link_graph.neighbor_edges(seed)[:5]:
                        to_key = str(edge.get("to") or "")
                        if not to_key or to_key in by_key:
                            continue
                        if "#" in to_key:
                            fetched = await self._fetch_by_section_key(emb.vector, to_key)
                        else:
                            fetched = await self._fetch_by_path(emb.vector, to_key)
                        if fetched is None:
                            continue
                        by_key[to_key] = fetched
                        added += 1
                        anchor_text = str(edge.get("anchor_text") or "").strip()
                        from_key = str(edge.get("from") or seed)
                        link_notes[fetched.id] = (
                            f'Linked from {from_key} via "{anchor_text}"'
                            if anchor_text
                            else f"Linked from {from_key}"
                        )
                link_span.attributes["seed_count"] = len(seed_keys)
                link_span.attributes["added_neighbors"] = added
                link_span.output = {
                    "seed_count": len(seed_keys),
                    "added_neighbors": added,
                }

        candidates = list(by_key.values())
        if not candidates:
            return "No matching documents."

        # ADR-035 Phase 3: concept boost (reorder before rerank) — joins by
        # section_key only; silently skipped when section_concepts are absent.
        related_capabilities: list[str] = []
        async with _docs_span("docs.concept_boost") as cb_span:
            candidates, related_capabilities = await self._apply_concept_boost(
                emb.vector, candidates
            )
            cb_span.attributes["related_capabilities"] = related_capabilities

        if self._reranker is not None and len(candidates) > 1:
            async with _docs_span(
                "docs.rerank",
                candidate_count=len(candidates),
            ) as rr_span:
                docs_text = [c.text or "" for c in candidates]
                ranked = await self._reranker.rerank(query, docs_text)
                ordered: list[SearchResult] = []
                for rr in ranked:
                    if 0 <= rr.index < len(candidates):
                        ordered.append(candidates[rr.index])
                seen_ids = {o.id for o in ordered}
                for c in candidates:
                    if c.id not in seen_ids:
                        ordered.append(c)
                candidates = ordered
                top = [
                    {
                        "path": str((c.metadata or {}).get("path") or c.id),
                        "score": float(c.score),
                    }
                    for c in candidates[:10]
                ]
                rr_span.attributes["hits"] = top
                rr_span.output = {"hits": top}

        lines: list[str] = []
        for hit in candidates[:top_k]:
            meta = hit.metadata or {}
            path = meta.get("path", hit.id)
            anchor = meta.get("anchor") or "root"
            corpus = meta.get("corpus", "docs")
            snippet = (hit.text or "")[:400]
            line = f"- [{corpus}] policy:{path}#{anchor} (score={hit.score:.3f})\n  {snippet}"
            note = link_notes.get(hit.id)
            if note:
                line += f"\n{note}"
            lines.append(line)
        if related_capabilities:
            lines.append(
                "related_capabilities (hints, not citable): "
                + ", ".join(related_capabilities)
            )
        return "\n".join(lines)

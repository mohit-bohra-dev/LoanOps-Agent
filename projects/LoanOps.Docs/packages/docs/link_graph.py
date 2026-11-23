"""Deterministic document link graph for one-hop retrieval expand.

Two eras coexist here (ADR-035 Phase 1):

- **Legacy path graph** (``version: 1``): undirected adjacency over
  corpus-relative markdown paths, built by :func:`build_doc_links`.
- **Section link graph** (``version: 2``): edges keyed by ``pageId#anchor``
  section keys, built by :func:`build_section_link_graph` from real
  Confluence hyperlinks (``packages.common.html_sections.SectionLink``).
  ``hyperlink`` edges are directed (the link only goes one way);
  ``parent_child`` edges (heading hierarchy) stay undirected.

:class:`DocLinkGraph` reads either shape via the same ``edges: [{from, to,
kind, ...}]`` list — ``kind`` absent or not ``"hyperlink"`` is treated as
undirected, which keeps every pre-existing ``doc_links.json`` and in-memory
edge list working unchanged.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")


def _stable_hash(obj: Any) -> str:
    """Deterministic sha256 over a JSON-serializable object."""
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


class DocLinkGraph:
    """Adjacency over corpus-relative paths or ``pageId#anchor`` section keys.

    ``kind="hyperlink"`` edges are directed (``from -> to`` only); every
    other/absent ``kind`` (``markdown_link``, ``category``, ``state``,
    ``parent_child``, ...) is undirected, matching the original path graph.
    """

    def __init__(self, edges: list[dict[str, Any]] | None = None) -> None:
        self._adj: dict[str, set[str]] = defaultdict(set)
        self._out: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for edge in edges or []:
            self._add_edge(edge)

    def _add_edge(self, edge: dict[str, Any]) -> None:
        a = str(edge.get("from", "")).replace("\\", "/")
        b = str(edge.get("to", "")).replace("\\", "/")
        if not a or not b or a == b:
            return
        directed = edge.get("kind") == "hyperlink"
        self._adj[a].add(b)
        self._out[a].append(edge)
        if not directed:
            self._adj[b].add(a)
            mirror = dict(edge)
            mirror["from"], mirror["to"] = b, a
            self._out[b].append(mirror)

    @classmethod
    def from_json_file(cls, path: Path) -> DocLinkGraph:
        data = json.loads(path.read_text(encoding="utf-8"))
        edges = data.get("edges", [])
        if not isinstance(edges, list):
            raise ValueError(f"doc_links edges must be a list: {path}")
        return cls(edges)

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> DocLinkGraph:
        """Load edges from an in-memory ``docs.doc_links`` KV payload.

        Accepts either era: legacy path edges or section-key edges
        (``{from, to, kind, anchor_text, evidence_snippet, ...}``).
        """
        edges = data.get("edges", []) if isinstance(data, dict) else []
        if not isinstance(edges, list):
            raise ValueError("doc_links payload edges must be a list")
        return cls(edges)

    def neighbors(self, path: str) -> list[str]:
        key = path.replace("\\", "/")
        return sorted(self._adj.get(key, ()))

    def neighbor_edges(self, node: str) -> list[dict[str, Any]]:
        """Out-edges from *node*, keeping full edge attributes.

        Hyperlink edges sort before ``parent_child``/legacy edges so
        callers that cap the neighbor count prefer real hyperlinks.
        """
        key = node.replace("\\", "/")
        edges = list(self._out.get(key, ()))
        edges.sort(key=lambda e: (0 if e.get("kind") == "hyperlink" else 1, str(e.get("to", ""))))
        return edges


def build_doc_links(corpus_root: Path) -> dict[str, Any]:
    """Scan markdown under *corpus_root* for deterministic edges."""
    root = corpus_root.resolve()
    paths: list[str] = []
    by_category: dict[str, list[str]] = defaultdict(list)
    by_state: dict[str, list[str]] = defaultdict(list)
    edges: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()

    def add_edge(a: str, b: str, kind: str) -> None:
        if a == b:
            return
        lo, hi = (a, b) if a < b else (b, a)
        key = (lo, hi, kind)
        if key in seen:
            return
        seen.add(key)
        edges.append({"from": a, "to": b, "kind": kind})

    for path in sorted(root.rglob("*.md")):
        if any(part.startswith("_") for part in path.parts):
            continue
        rel = path.relative_to(root).as_posix()
        paths.append(rel)
        parts = rel.split("/")
        category = parts[0] if len(parts) > 1 else ""
        if category:
            by_category[category].append(rel)
        if category == "state-specific" and len(parts) > 1:
            stem = parts[-1].removesuffix(".md").replace("-policy", "")
            by_state[stem].append(rel)

        text = path.read_text(encoding="utf-8")
        for match in _MD_LINK_RE.finditer(text):
            target = match.group(2).strip()
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            # Resolve relative to file dir
            raw = target.split("#", 1)[0].strip()
            if not raw.endswith(".md"):
                continue
            resolved = (path.parent / raw).resolve()
            try:
                target_rel = resolved.relative_to(root).as_posix()
            except ValueError:
                continue
            if target_rel in {p.relative_to(root).as_posix() for p in root.rglob("*.md")}:
                add_edge(rel, target_rel, "markdown_link")

    for _cat, members in by_category.items():
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                add_edge(a, b, "category")

    for _st, members in by_state.items():
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                add_edge(a, b, "state")

    # Hardship ↔ disaster / state overlays (lightweight SOP→theme joins)
    hardship = [p for p in paths if p.startswith("hardship/")]
    disaster = [p for p in paths if "disaster" in p]
    for h in hardship:
        for d in disaster:
            add_edge(h, d, "category")

    edges.sort(key=lambda e: (e["kind"], e["from"], e["to"]))
    return {"version": 1, "edges": edges}


def write_doc_links(corpus_root: Path, out_path: Path) -> Path:
    payload = build_doc_links(corpus_root)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out_path


def build_section_link_graph(
    raw_links: list[dict[str, Any]],
    *,
    pages: dict[str, dict[str, Any]],
    max_hub_ratio: float = 0.25,
) -> dict[str, Any]:
    """Build the ``version: 2`` section-key link graph (ADR-035 Phase 1).

    Args:
        raw_links: ``packages.common.html_sections.SectionLink``-shaped dicts
            — ``{from_section_key, to_page_id, to_anchor, anchor_text,
            evidence_snippet}``. ``to_page_id`` is ``None`` for same-page
            ``#anchor`` links.
        pages: crawl manifest, ``page_id -> {section_keys: [...], version,
            path}``.
        max_hub_ratio: drop all edges into a target page once it is linked
            from more than this fraction of crawled pages (e.g. a shared
            "Home"/table-of-contents page that would otherwise flood every
            seed's one-hop expand).

    Drops edges whose source page is outside the crawl, whose resolved
    target page is outside the crawl, and self-links (``from == to`` after
    anchor resolution). When ``to_anchor`` does not match a known section of
    the target page, the edge falls back to ``{page_id}#root`` with
    ``anchor_resolved: false``.
    """
    total_pages = len(pages)
    seen: set[tuple[str, str, str]] = set()
    candidates: list[dict[str, Any]] = []
    target_sources: dict[str, set[str]] = defaultdict(set)

    for raw in raw_links:
        from_key = str(raw.get("from_section_key") or "").strip()
        if "#" not in from_key:
            continue
        src_page_id = from_key.split("#", 1)[0]
        src_page = pages.get(src_page_id)
        if src_page is None:
            continue  # link extracted from a page outside the crawl

        to_page_id = str(raw.get("to_page_id") or src_page_id)
        target_page = pages.get(to_page_id)
        if target_page is None:
            continue  # out-of-crawl target

        to_anchor = raw.get("to_anchor")
        target_section_keys = set(target_page.get("section_keys") or [])
        anchor_resolved = True
        if to_anchor:
            candidate_key = f"{to_page_id}#{to_anchor}"
            if candidate_key in target_section_keys:
                to_key = candidate_key
            else:
                to_key = f"{to_page_id}#root"
                anchor_resolved = False
        else:
            to_key = f"{to_page_id}#root"

        if to_key == from_key:
            continue  # self-link

        anchor_text = str(raw.get("anchor_text") or "")
        evidence_snippet = str(raw.get("evidence_snippet") or "")
        dedup_key = (from_key, to_key, anchor_text)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        candidates.append(
            {
                "from": from_key,
                "to": to_key,
                "kind": "hyperlink",
                "anchor_text": anchor_text,
                "evidence_snippet": evidence_snippet,
                "source_version": src_page.get("version"),
                "anchor_resolved": anchor_resolved,
            }
        )
        target_sources[to_page_id].add(src_page_id)

    hub_pages: set[str] = set()
    if total_pages > 0:
        threshold = max_hub_ratio * total_pages
        hub_pages = {
            page_id for page_id, sources in target_sources.items() if len(sources) > threshold
        }

    edges = [e for e in candidates if e["to"].split("#", 1)[0] not in hub_pages]
    edges.sort(key=lambda e: (e["from"], e["to"], e["anchor_text"]))

    return {
        "version": 2,
        "crawl_hash": _stable_hash(pages),
        "link_hash": _stable_hash(edges),
        "edges": edges,
    }

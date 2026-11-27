"""Build a Lens-shaped knowledge graph view for the Knowledge Studio UI."""

from __future__ import annotations

from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.semantic.release import active_version, get_release
from packages.eakg.semantic.state import normalize_label


def _store(arts: AbstractEakgArtifactStore | None) -> AbstractEakgArtifactStore:
    store = arts or get_eakg_artifact_store()
    store.ensure_schema()
    return store


def _node_id(kind: str, label: str) -> str:
    return f"{kind}:{normalize_label(label) or 'unnamed'}"


def _ensure_node(
    nodes: dict[str, dict[str, Any]],
    *,
    nid: str,
    ntype: str,
    label: str,
    parent: str | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    if nid in nodes:
        return
    nodes[nid] = {
        "id": nid,
        "type": ntype,
        "label": label,
        "parent": parent,
        "meta": meta or {},
    }


def _kind_to_type(kind: str) -> str:
    k = (kind or "concept").lower()
    if k in {"class", "owl_class"}:
        return "class"
    if k in {
        "object_property",
        "data_property",
        "property",
        "relationship",
        "datatype_property",
    }:
        return "property"
    if k == "page":
        return "page"
    return "concept"


def _edge_kind_from_pred(pred: str) -> str:
    p = (pred or "").strip()
    mapping = {
        "broader": "broader",
        "narrower": "broader",  # inverted at call site when needed
        "related": "related",
        "exactMatch": "exactMatch",
        "exact_match": "exactMatch",
        "closeMatch": "closeMatch",
        "close_match": "closeMatch",
    }
    return mapping.get(p, "related")


def _iter_candidates(release: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in release.get("candidates") or []:
        if isinstance(c, dict):
            out.append(c)
    layers = release.get("layers")
    if isinstance(layers, dict):
        for rows in layers.values():
            if not isinstance(rows, list):
                continue
            for c in rows:
                if isinstance(c, dict):
                    out.append(c)
    return out


def _trim_neighborhood(
    nodes: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
    focus: str,
    depth: int,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    if focus not in nodes:
        # Allow focus by label match
        for nid, n in nodes.items():
            if normalize_label(str(n.get("label") or "")) == normalize_label(focus):
                focus = nid
                break
            if nid == focus or nid.endswith(f":{normalize_label(focus)}"):
                focus = nid
                break
    if focus not in nodes:
        return nodes, edges

    adj: dict[str, set[str]] = {nid: set() for nid in nodes}
    for e in edges:
        src, dst = str(e["src"]), str(e["dst"])
        if src in adj and dst in adj:
            adj[src].add(dst)
            adj[dst].add(src)

    keep: set[str] = {focus}
    frontier = {focus}
    for _ in range(max(0, depth)):
        nxt: set[str] = set()
        for nid in frontier:
            nxt |= adj.get(nid, set())
        nxt -= keep
        keep |= nxt
        frontier = nxt
        if not frontier:
            break

    nodes_out = {nid: nodes[nid] for nid in keep if nid in nodes}
    edges_out = [
        e
        for e in edges
        if str(e["src"]) in nodes_out and str(e["dst"]) in nodes_out
    ]
    return nodes_out, edges_out


def build_graph_view(
    domain: str,
    *,
    version: str | None = None,
    focus: str | None = None,
    depth: int = 2,
    arts: AbstractEakgArtifactStore | None = None,
) -> dict[str, Any]:
    store = _store(arts)
    ver = version or active_version(store, domain)
    release: dict[str, Any] = {}
    if ver:
        loaded = get_release(store, domain, ver)
        if isinstance(loaded, dict):
            release = loaded

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str]] = set()

    def add_edge(
        src: str,
        dst: str,
        kind: str,
        *,
        meta: dict[str, Any] | None = None,
    ) -> None:
        key = (src, dst, kind)
        if key in seen_edges or src == dst:
            return
        seen_edges.add(key)
        edges.append({"src": src, "dst": dst, "kind": kind, "meta": meta or {}})

    for cand in _iter_candidates(release):
        label = str(cand.get("pref_label") or cand.get("label") or "").strip()
        if not label:
            continue
        kind = str(cand.get("kind") or "concept")
        ntype = _kind_to_type(kind)
        nid = _node_id(ntype, label)
        _ensure_node(
            nodes,
            nid=nid,
            ntype=ntype,
            label=label,
            meta={
                "candidate_id": cand.get("candidate_id"),
                "kind": kind,
                "layer": cand.get("layer"),
                "status": cand.get("status"),
            },
        )
        rel = cand.get("relation")
        if isinstance(rel, dict):
            pred = str(rel.get("predicate") or "")
            obj = str(rel.get("object_label") or rel.get("object_id") or "").strip()
            if pred and obj:
                ek = _edge_kind_from_pred(pred)
                if pred == "narrower":
                    # Invert: broader points parent ← child becomes child → parent as broader
                    dst_id = _node_id("concept", obj)
                    _ensure_node(nodes, nid=dst_id, ntype="concept", label=obj)
                    add_edge(dst_id, nid, "broader")
                else:
                    dst_id = _node_id("concept", obj)
                    _ensure_node(nodes, nid=dst_id, ntype="concept", label=obj)
                    add_edge(nid, dst_id, ek)

    # KG relation facts with provenance
    facts_blob = store.get_kv(f"kg.relation_facts.{domain}") or {}
    facts = facts_blob.get("facts") if isinstance(facts_blob, dict) else None
    if isinstance(facts, list):
        for rf in facts:
            if not isinstance(rf, dict):
                continue
            subj = str(rf.get("subject") or "").strip()
            obj = str(rf.get("object") or "").strip()
            pred = str(rf.get("predicate") or "fact").strip()
            if not subj or not obj:
                continue
            sid = _node_id("concept", subj)
            oid = _node_id("concept", obj)
            _ensure_node(nodes, nid=sid, ntype="concept", label=subj)
            _ensure_node(nodes, nid=oid, ntype="concept", label=obj)
            page_id = str(rf.get("page_id") or "")
            if page_id:
                pid = _node_id("page", page_id)
                _ensure_node(
                    nodes,
                    nid=pid,
                    ntype="page",
                    label=page_id,
                    meta={"page_id": page_id},
                )
            add_edge(
                sid,
                oid,
                "fact",
                meta={
                    "predicate": pred,
                    "evidence": {
                        "page_id": page_id or None,
                        "section_key": rf.get("section_key"),
                        "quote": rf.get("quote"),
                        "quote_hash": rf.get("quote_hash"),
                        "run_id": rf.get("run_id"),
                        "ontology_version": ver,
                    },
                },
            )

    # Page nodes from kg.page_versions
    page_versions = store.get_kv("kg.page_versions") or {}
    if isinstance(page_versions, dict):
        for page_id, meta in page_versions.items():
            if not isinstance(meta, dict):
                continue
            pid = _node_id("page", str(page_id))
            _ensure_node(
                nodes,
                nid=pid,
                ntype="page",
                label=str(page_id),
                meta={
                    "page_id": str(page_id),
                    "facts": meta.get("facts"),
                    "ontology_version": meta.get("ontology_version"),
                },
            )

    if focus:
        nodes, edges = _trim_neighborhood(nodes, edges, focus, depth)

    return {
        "domain": domain,
        "version": ver,
        "focus": focus,
        "depth": depth,
        "nodes": nodes,
        "edges": edges,
        "config": {"appOrder": []},
    }

"""Taxonomy discovery — broader/narrower over approved vocabulary (ADR-036 Stage 3)."""

from __future__ import annotations

import re
from typing import Any

from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.confidence import score_confidence
from packages.eakg.semantic.release import approved_layer_rows, register_domain
from packages.eakg.semantic.state import (
    fold_candidates,
    normalize_label,
    semantic_repository_id,
    signature,
)

# Skip re-propose for any open or terminal steward status.
_SKIP_STATUSES = frozenset(
    {"proposed", "under_review", "approved", "modified", "rejected", "pending_review"}
)
# Structural outline signals are noisier than explicit is-a prose.
_WEAK_SIGNALS = frozenset({"parent_id", "heading"})

_TYPE_OF = re.compile(
    r"^(.{3,60}?)\s+(is a type of|is a kind of|falls under)\s+(.{3,60})$",
    re.IGNORECASE,
)
_SUCH_AS = re.compile(
    r"^(.{3,60}?)\s+(?:such as|including)\s+(.+)$",
    re.IGNORECASE,
)


def _cycle_check(edges: list[tuple[str, str]]) -> list[str]:
    """Return nodes involved in cycles (networkx if available, else DFS)."""
    try:
        import networkx as nx

        g = nx.DiGraph()
        g.add_edges_from(edges)
        cycles = list(nx.simple_cycles(g))
        return sorted({n for c in cycles for n in c})
    except Exception:  # noqa: BLE001
        adj: dict[str, list[str]] = {}
        for a, b in edges:
            adj.setdefault(a, []).append(b)
        visiting: set[str] = set()
        visited: set[str] = set()
        bad: set[str] = set()

        def dfs(n: str, path: list[str]) -> None:
            if n in visiting:
                for x in path[path.index(n) :]:
                    bad.add(x)
                return
            if n in visited:
                return
            visiting.add(n)
            for m in adj.get(n, []):
                dfs(m, path + [m])
            visiting.discard(n)
            visited.add(n)

        for node in list(adj):
            dfs(node, [node])
        return sorted(bad)


async def run_taxonomy_discovery(params: dict[str, Any]) -> dict[str, Any]:
    domain = str(params.get("domain") or "").strip()
    if not domain:
        return {"status": "failed", "error": "domain required", "candidates_written": 0}
    dry_run = bool(params.get("dry_run") or False)
    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()

    vocab = approved_layer_rows(arts, domain, "vocabulary")
    if not vocab:
        # Fall back to approved ontology concepts.
        from packages.eakg.ontology_review import list_candidates

        vocab = [
            c
            for c in list_candidates(domain, status="approved", arts=arts)
            if c.get("kind") in {"concept", "pref_term"}
        ]
        vocab += [
            c
            for c in list_candidates(domain, status="pending_review", arts=arts)
            if False  # never use pending for taxonomy parents
        ]
    if not vocab:
        return {
            "status": "failed",
            "error": "no_approved_vocabulary: approve vocabulary or ontology concepts first",
            "candidates_written": 0,
        }

    by_norm = {
        normalize_label(str(v.get("pref_label") or v.get("label") or "")): v for v in vocab
    }
    manifest = arts.get_kv("docs.crawl_manifest") or {}
    pages = manifest.get("pages") if isinstance(manifest.get("pages"), dict) else {}

    proposed_edges: list[dict[str, Any]] = []

    # Signal 1: Confluence parent_id hierarchy among vocab-titled pages.
    title_to_norm: dict[str, str] = {}
    for pid, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        tnorm = normalize_label(str(entry.get("title") or ""))
        if tnorm in by_norm:
            title_to_norm[str(pid)] = tnorm
    for pid, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        child_norm = title_to_norm.get(str(pid))
        parent_id = str(entry.get("parent_id") or "")
        parent_norm = title_to_norm.get(parent_id)
        if child_norm and parent_norm and child_norm != parent_norm:
            proposed_edges.append(
                {
                    "predicate": "broader",
                    "subject": child_norm,
                    "object": parent_norm,
                    "quote": f"page {pid} parent_id={parent_id}",
                    "page_id": str(pid),
                    "source": "structural",
                    "signal": "parent_id",
                    "requires_review": True,
                }
            )

    # Signal 2: textual "is a type of" / "such as" in SOP bodies.
    for pid, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        body = arts.get_sop_page(path) if path else None
        if not body:
            continue
        for line in body.splitlines():
            m = _TYPE_OF.match(line.strip())
            if m:
                subj, obj = normalize_label(m.group(1)), normalize_label(m.group(3))
                if subj in by_norm and obj in by_norm:
                    proposed_edges.append(
                        {
                            "predicate": "broader",
                            "subject": subj,
                            "object": obj,
                            "quote": line.strip()[:120],
                            "page_id": str(pid),
                            "source": "structural",
                            "signal": "type_of",
                            "requires_review": False,
                        }
                    )
            sm = _SUCH_AS.match(line.strip())
            if sm:
                parent = normalize_label(sm.group(1))
                if parent not in by_norm:
                    continue
                for part in re.split(r",| and ", sm.group(2)):
                    child = normalize_label(part)
                    if child in by_norm and child != parent:
                        proposed_edges.append(
                            {
                                "predicate": "narrower",
                                "subject": parent,
                                "object": child,
                                "quote": line.strip()[:120],
                                "page_id": str(pid),
                                "source": "structural",
                                "signal": "such_as",
                                "requires_review": False,
                            }
                        )

    # Signal 3: heading hierarchy — H3 under H2 when both titles match approved terms.
    _heading = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
    for pid, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        body = arts.get_sop_page(path) if path else None
        if not body:
            continue
        stack: list[tuple[int, str]] = []
        for line in body.splitlines():
            hm = _heading.match(line.strip())
            if not hm:
                continue
            level = len(hm.group(1))
            title_norm = normalize_label(hm.group(2))
            while stack and stack[-1][0] >= level:
                stack.pop()
            if title_norm in by_norm and stack:
                parent_norm = stack[-1][1]
                if parent_norm in by_norm and parent_norm != title_norm:
                    proposed_edges.append(
                        {
                            "predicate": "broader",
                            "subject": title_norm,
                            "object": parent_norm,
                            "quote": f"h{level} under h{stack[-1][0]}: {hm.group(2).strip()[:80]}",
                            "page_id": str(pid),
                            "source": "structural",
                            "signal": "heading",
                            "requires_review": True,
                        }
                    )
            if title_norm:
                stack.append((level, title_norm))

    edge_pairs = [
        (e["subject"], e["object"])
        if e["predicate"] == "broader"
        else (e["object"], e["subject"])
        for e in proposed_edges
    ]
    cycle_nodes = _cycle_check([(a, b) for a, b in edge_pairs])

    # Duplicate category: same label under different broader parents.
    parents_of: dict[str, set[str]] = {}
    for e in proposed_edges:
        if e["predicate"] == "broader":
            parents_of.setdefault(e["subject"], set()).add(e["object"])
    duplicate_cats = {k for k, v in parents_of.items() if len(v) > 1}

    if dry_run:
        return {
            "status": "ok",
            "dry_run": True,
            "layer": "taxonomy",
            "edge_count": len(proposed_edges),
            "cycle_nodes": cycle_nodes,
            "duplicate_categories": sorted(duplicate_cats),
            "candidates_written": 0,
        }

    repo_id = semantic_repository_id(domain, "taxonomy")
    existing = fold_candidates(
        arts.read_proposals(repo_id), arts.read_decisions(), domain=domain, layer="taxonomy"
    )
    written = 0
    now = utc_now_iso()
    for e in proposed_edges:
        label = f"{e['subject']} {e['predicate']} {e['object']}"
        kind = e["predicate"]
        sig = signature(domain, kind, label, layer="taxonomy")
        if sig in existing and existing[sig].status in _SKIP_STATUSES:
            continue
        in_cycle = e["subject"] in cycle_nodes or e["object"] in cycle_nodes
        signal = str(e.get("signal") or "structural")
        weak = signal in _WEAK_SIGNALS
        requires_review = bool(e.get("requires_review")) or weak or in_cycle
        cand = {
            "candidate_id": sig,
            "domain": domain,
            "layer": "taxonomy",
            "kind": kind,
            "label": label,
            "pref_label": label,
            "normalized_label": normalize_label(label),
            "signature": sig,
            "status": "proposed",
            "source": e["source"],
            "confidence": score_confidence(
                source=e["source"],
                evidence=[{"page_id": e["page_id"], "quote": e["quote"]}],
                ambiguous=in_cycle or e["subject"] in duplicate_cats or weak,
                grounded=True,
            ),
            "ambiguous": in_cycle or weak,
            "relation": {
                "subject_id": e["subject"],
                "predicate": e["predicate"],
                "object_id": e["object"],
                "cycle": in_cycle,
                "duplicate_category": e["subject"] in duplicate_cats,
                "signal": signal,
                "requires_review": requires_review,
                "origin": "discovered",
            },
            "evidence": [
                {
                    "page_id": e["page_id"],
                    "section_key": f"{e['page_id']}#taxonomy",
                    "quote": e["quote"],
                }
            ],
            "created_at": now,
            "updated_at": now,
        }
        arts.append_proposal(repo_id, cand)
        written += 1

    register_domain(arts, domain)
    return {
        "status": "ok",
        "dry_run": False,
        "layer": "taxonomy",
        "domain": domain,
        "candidates_written": written,
        "cycle_nodes": cycle_nodes,
        "duplicate_categories": sorted(duplicate_cats),
    }

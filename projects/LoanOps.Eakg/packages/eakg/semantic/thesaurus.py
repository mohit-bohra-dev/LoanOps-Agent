"""Thesaurus discovery — related / exactMatch / closeMatch (ADR-036 Stage 4).

Aliases and acronyms stay on the concept as ``skos:altLabel`` — never proposed
as ``exact_match``. Embedding similarity yields review candidates with
``mapping_scope=intra_scheme_similarity``; ``skos:closeMatch`` / ``skos:exactMatch``
are emitted at publish only when steward sets ``mapping_scope=cross_scheme``.
"""

from __future__ import annotations

import re
from typing import Any

from packages.common.providers.factory import get_embedding_provider
from packages.eakg.artifact_store import AbstractEakgArtifactStore, get_eakg_artifact_store
from packages.eakg.models import utc_now_iso
from packages.eakg.semantic.confidence import score_confidence
from packages.eakg.semantic.release import approved_definitions, approved_layer_rows, register_domain
from packages.eakg.semantic.state import (
    fold_candidates,
    normalize_label,
    semantic_repository_id,
    signature,
)

_SEE_ALSO = re.compile(r"(?:see also|related to|also see)\s*[:\-]?\s*(.+)$", re.IGNORECASE)

# Skip re-propose for any open or terminal steward status.
_SKIP_STATUSES = frozenset(
    {"proposed", "under_review", "approved", "modified", "rejected", "pending_review"}
)


def _page_id_from_endpoint(endpoint: str) -> str:
    """Best-effort page id from a link-graph endpoint (page_id or page_id#slug)."""
    text = str(endpoint or "").strip()
    if not text:
        return ""
    if "#" in text:
        return text.split("#", 1)[0]
    return text


def _cap_close_matches(
    pairs: list[dict[str, Any]], *, max_per_term: int
) -> list[dict[str, Any]]:
    """Keep undirected close_match edges, at most ``max_per_term`` per term.

    Pairs may be directed duplicates; we canonicalize to (min, max) subject/object,
    sort by score descending, then greedily accept while both ends are under quota.
    """
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for p in pairs:
        a, b = str(p["subject"]), str(p["object"])
        if not a or not b or a == b:
            continue
        key = (a, b) if a < b else (b, a)
        prev = best.get(key)
        if prev is None or float(p.get("score") or 0) > float(prev.get("score") or 0):
            best[key] = {
                **p,
                "subject": key[0],
                "object": key[1],
            }
    ranked = sorted(
        best.values(), key=lambda r: float(r.get("score") or 0.0), reverse=True
    )
    degree: dict[str, int] = {}
    out: list[dict[str, Any]] = []
    for p in ranked:
        a, b = str(p["subject"]), str(p["object"])
        if degree.get(a, 0) >= max_per_term or degree.get(b, 0) >= max_per_term:
            continue
        out.append(p)
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
    return out


def _primary_definition_text(row: dict[str, Any]) -> str:
    """Prefer steward-approved contextual definition, else scalar definition."""
    pub = approved_definitions(list(row.get("definitions") or []))
    for d in pub:
        text = str(d.get("text") or "").strip()
        if text:
            return text
    return str(row.get("definition") or "").strip()


def _embed_text(row: dict[str, Any]) -> str:
    """Label + approved definition for context-aware similarity."""
    label = str(row.get("pref_label") or row.get("label") or "").strip()
    defn = _primary_definition_text(row)
    if defn and normalize_label(defn) != normalize_label(label):
        return f"{label}. {defn}"
    return label


def _different_concept_pairs(
    arts: AbstractEakgArtifactStore, domain: str
) -> set[tuple[str, str]]:
    """Undirected pairs marked different_concept via sense suggestions/decisions."""
    blocked: set[tuple[str, str]] = set()
    vocab_states = fold_candidates(
        arts.read_proposals(semantic_repository_id(domain, "vocabulary")),
        arts.read_decisions(),
        domain=domain,
        layer="vocabulary",
    )
    by_cid = {cid: st for cid, st in vocab_states.items()}

    def _add(a: str, b: str) -> None:
        if a and b and a != b:
            key = (a, b) if a < b else (b, a)
            blocked.add(key)

    for st in vocab_states.values():
        a = normalize_label(st.pref_label or st.label)
        for bucket in (st.sense_decisions, st.sense_suggestions):
            for item in bucket or []:
                if not isinstance(item, dict):
                    continue
                action = str(item.get("action") or item.get("suggested_action") or "")
                if action != "different_concept":
                    continue
                other = normalize_label(
                    str(
                        item.get("other_label")
                        or item.get("peer_label")
                        or item.get("label")
                        or ""
                    )
                )
                if other:
                    _add(a, other)
                    continue
                signals = item.get("signals") if isinstance(item.get("signals"), dict) else {}
                peer_cid = str(signals.get("existing_approved_match") or "").strip()
                if peer_cid and peer_cid in by_cid:
                    peer = by_cid[peer_cid]
                    _add(a, normalize_label(peer.pref_label or peer.label))
                    continue
                # pair may be [def_id, candidate_id]
                pair = item.get("pair")
                if isinstance(pair, list):
                    for pid in pair:
                        ps = str(pid or "").strip()
                        if ps in by_cid and ps != st.candidate_id:
                            peer = by_cid[ps]
                            _add(a, normalize_label(peer.pref_label or peer.label))
    return blocked


async def run_thesaurus_discovery(params: dict[str, Any]) -> dict[str, Any]:
    domain = str(params.get("domain") or "").strip()
    if not domain:
        return {"status": "failed", "error": "domain required", "candidates_written": 0}
    dry_run = bool(params.get("dry_run") or False)
    threshold = float(params.get("similarity_threshold") or 0.88)
    max_close_per_term = int(params.get("max_close_matches_per_term") or 5)
    arts: AbstractEakgArtifactStore = params.get("_arts") or get_eakg_artifact_store()
    arts.ensure_schema()

    vocab = approved_layer_rows(arts, domain, "vocabulary")
    if not vocab:
        from packages.eakg.ontology_review import list_candidates

        vocab = [
            c
            for c in list_candidates(domain, status="approved", arts=arts)
            if c.get("kind") in {"concept", "pref_term", "acronym"}
        ]
    if not vocab:
        return {
            "status": "failed",
            "error": "no_approved_vocabulary",
            "candidates_written": 0,
        }

    labels = [str(v.get("pref_label") or v.get("label") or "") for v in vocab]
    norms = [normalize_label(x) for x in labels]
    norm_set = {n for n in norms if n}

    proposed: list[dict[str, Any]] = []
    close_pairs: list[dict[str, Any]] = []

    manifest = arts.get_kv("docs.crawl_manifest") or {}
    pages = manifest.get("pages") if isinstance(manifest.get("pages"), dict) else {}
    # page_id → normalized title when title matches approved vocab
    page_to_norm: dict[str, str] = {}
    for pid, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        tnorm = normalize_label(str(entry.get("title") or ""))
        if tnorm in norm_set:
            page_to_norm[str(pid)] = tnorm

    # Link-graph co-occurrence → related (page titles that are approved terms).
    links_payload = arts.get_kv("docs.doc_links") or {}
    edges = links_payload.get("edges") if isinstance(links_payload, dict) else None
    if isinstance(edges, list):
        seen_related: set[tuple[str, str]] = set()
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            src = _page_id_from_endpoint(
                str(edge.get("source") or edge.get("from") or edge.get("src") or "")
            )
            dst = _page_id_from_endpoint(
                str(edge.get("target") or edge.get("to") or edge.get("dst") or "")
            )
            a = page_to_norm.get(src)
            b = page_to_norm.get(dst)
            if not a or not b or a == b:
                continue
            pair = (a, b) if a < b else (b, a)
            if pair in seen_related:
                continue
            seen_related.add(pair)
            proposed.append(
                {
                    "predicate": "related",
                    "subject": a,
                    "object": b,
                    "quote": f"doc_links {src}↔{dst}",
                    "page_id": src,
                    "source": "structural",
                    "requires_review": False,
                }
            )

    # See-also lines in SOP bodies
    for pid, entry in pages.items():
        if not isinstance(entry, dict):
            continue
        body = arts.get_sop_page(str(entry.get("path") or ""))
        if not body:
            continue
        for line in body.splitlines():
            m = _SEE_ALSO.search(line.strip())
            if not m:
                continue
            target = normalize_label(m.group(1))
            for i, n in enumerate(norms):
                if n and n in normalize_label(line) and target in norm_set and n != target:
                    proposed.append(
                        {
                            "predicate": "related",
                            "subject": n,
                            "object": target,
                            "quote": line.strip()[:120],
                            "page_id": str(pid),
                            "source": "structural",
                            "requires_review": False,
                        }
                    )

    # Sense decisions that mark different_concept suppress false equivalence.
    blocked_pairs = _different_concept_pairs(arts, domain)

    # Embedding closeMatch suggestions (never auto-merge); cap per term.
    # Intra-scheme only — publish emits skos:closeMatch only when steward sets
    # mapping_scope=cross_scheme.
    try:
        embedder = get_embedding_provider()
        embed_texts = [_embed_text(v) for v in vocab]
        vectors: list[list[float]] = []
        for text in embed_texts:
            emb = await embedder.embed(text)
            vectors.append(list(emb.vector))

        def _cos(a: list[float], b: list[float]) -> float:
            import math

            if not a or not b or len(a) != len(b):
                return 0.0
            dot = sum(x * y for x, y in zip(a, b, strict=False))
            na = math.sqrt(sum(x * x for x in a))
            nb = math.sqrt(sum(y * y for y in b))
            return dot / (na * nb) if na and nb else 0.0

        for i in range(len(labels)):
            for j in range(i + 1, len(labels)):
                a_n, b_n = norms[i], norms[j]
                if not a_n or not b_n:
                    continue
                pair_key = (a_n, b_n) if a_n < b_n else (b_n, a_n)
                if pair_key in blocked_pairs:
                    continue
                score = _cos(vectors[i], vectors[j])
                if score >= threshold:
                    close_pairs.append(
                        {
                            "predicate": "close_match",
                            "subject": a_n,
                            "object": b_n,
                            "quote": f"embedding similarity {score:.3f}",
                            "page_id": "embedding",
                            "source": "embedding",
                            "requires_review": True,
                            "score": round(score, 4),
                            "mapping_scope": "intra_scheme_similarity",
                        }
                    )
        proposed.extend(
            _cap_close_matches(close_pairs, max_per_term=max_close_per_term)
        )
    except Exception:  # noqa: BLE001
        pass

    # Aliases/acronyms remain skos:altLabel on the concept — never exact_match.

    if dry_run:
        return {
            "status": "ok",
            "dry_run": True,
            "layer": "thesaurus",
            "edge_count": len(proposed),
            "candidates_written": 0,
            "max_close_matches_per_term": max_close_per_term,
        }

    repo_id = semantic_repository_id(domain, "thesaurus")
    existing = fold_candidates(
        arts.read_proposals(repo_id), arts.read_decisions(), domain=domain, layer="thesaurus"
    )
    written = 0
    now = utc_now_iso()
    for e in proposed:
        label = f"{e['subject']} {e['predicate']} {e['object']}"
        kind = e["predicate"]
        sig = signature(domain, kind, label, layer="thesaurus")
        if sig in existing and existing[sig].status in _SKIP_STATUSES:
            continue
        src = str(e["source"])
        mapping_scope = str(e.get("mapping_scope") or "").strip()
        if not mapping_scope and kind in {"close_match", "exact_match"}:
            mapping_scope = "intra_scheme_similarity"
        relation: dict[str, Any] = {
            "subject_id": e["subject"],
            "predicate": e["predicate"],
            "object_id": e["object"],
            "requires_review": bool(e.get("requires_review")),
            "score": e.get("score"),
            "origin": "discovered",
        }
        if mapping_scope:
            relation["mapping_scope"] = mapping_scope
        cand = {
            "candidate_id": sig,
            "domain": domain,
            "layer": "thesaurus",
            "kind": kind,
            "label": label,
            "pref_label": label,
            "normalized_label": normalize_label(label),
            "signature": sig,
            "status": "proposed",
            "source": src,
            "confidence": score_confidence(
                source="embedding" if src == "embedding" else "structural",
                evidence=[{"page_id": e["page_id"], "quote": e["quote"]}],
                grounded=src != "embedding",
            ),
            "relation": relation,
            "duplicate_of_suggestions": (
                [
                    {
                        "label": e["object"],
                        "score": e.get("score"),
                        "requires_review": True,
                        "reason": "embedding_similarity",
                    }
                ]
                if e.get("requires_review")
                else []
            ),
            "evidence": [
                {
                    "page_id": e["page_id"],
                    "section_key": f"{e['page_id']}#thesaurus",
                    "quote": e["quote"],
                }
            ],
            "created_at": now,
            "updated_at": now,
        }
        arts.append_proposal(repo_id, cand)
        written += 1

    register_domain(arts, domain)
    from packages.eakg.semantic.obs_bridge import emit_stage_envelope

    emit_stage_envelope(
        "semantic.thesaurus.propose",
        domain=domain,
        layer="thesaurus",
        status="ok",
        counts={"input": len(vocab), "output": written, "embedding_pairs": len(close_pairs)},
    )
    return {
        "status": "ok",
        "dry_run": False,
        "layer": "thesaurus",
        "domain": domain,
        "candidates_written": written,
        "max_close_matches_per_term": max_close_per_term,
    }

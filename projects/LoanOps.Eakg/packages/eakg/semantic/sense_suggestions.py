"""Advisory sense suggestions within a term key (ADR-038 Phase 2).

Limited to candidates whose ``layer == "vocabulary"`` and ``suggested_layer == "vocabulary"``
(ADR-037 triage interplay). Never auto-merges or auto-approves; every suggestion
sets ``requires_review=True`` for human steward decision via ``decide()``.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import logging
import math
from collections.abc import Coroutine
from itertools import combinations
from typing import Any, Protocol, TypeVar

from packages.common.providers.embedding import EmbeddingResult
from packages.common.providers.factory import get_embedding_provider
from packages.eakg.semantic.state import SemanticCandidate

_T = TypeVar("_T")
_LOG = logging.getLogger(__name__)

# Cosine-distance bands (embedding path).
_COS_SAME = 0.25
_COS_DIFF = 0.45
# Token-Jaccard bands (fallback). Paraphrases score higher on Jaccard, so bands are looser.
_JAC_SAME = 0.55
_JAC_DIFF = 0.85

# Process-local embedding cache keyed by sha256(text) → vector.
_EMBED_CACHE: dict[str, list[float]] = {}

SENSE_ACTIONS: frozenset[str] = frozenset(
    {
        "same_concept",
        "contextual_definition",
        "different_concept",
        "related_concept",
        "insufficient_evidence",
        "needs_clarification",
    }
)


class _TextEmbedder(Protocol):
    async def embed(self, text: str) -> EmbeddingResult: ...


def _run_coro(coro: Coroutine[object, object, _T]) -> _T:
    """Run an async coroutine from synchronous context safely."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _cosine_distance(a: list[float], b: list[float]) -> float:
    """Cosine distance (1 - cosine_similarity) in [0.0, 2.0]."""
    if not a or not b or len(a) != len(b):
        return 1.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 1.0
    sim = max(-1.0, min(1.0, dot / (na * nb)))
    return round(1.0 - sim, 4)


def _token_jaccard_distance(text_a: str, text_b: str) -> float:
    """Deterministic fallback distance when embedding provider is unavailable."""
    ta = {w for w in text_a.lower().split() if w}
    tb = {w for w in text_b.lower().split() if w}
    if not ta and not tb:
        return 0.0
    if not ta or not tb:
        return 1.0
    return round(1.0 - (len(ta & tb) / len(ta | tb)), 4)


def context_divergence(ctx_a: dict[str, Any], ctx_b: dict[str, Any]) -> float:
    """Fraction of populated context dimensions (department, application, process) that differ."""
    dims = ("department", "application", "process")
    compared = 0
    divergent = 0
    for dim in dims:
        va = str(ctx_a.get(dim) or "").strip().lower()
        vb = str(ctx_b.get(dim) or "").strip().lower()
        if not va and not vb:
            continue
        compared += 1
        if va != vb:
            divergent += 1
    if compared == 0:
        return 0.0
    return round(divergent / compared, 4)


def evidence_overlap(refs_a: list[str], refs_b: list[str]) -> float:
    """Jaccard overlap of evidence quote_hash references."""
    sa = {str(r) for r in refs_a if r}
    sb = {str(r) for r in refs_b if r}
    if not sa or not sb:
        return 0.0
    return round(len(sa & sb) / len(sa | sb), 4)


def _is_vocabulary_triaged(candidate: SemanticCandidate) -> bool:
    """ADR-037 interplay: only vocabulary-layer candidates triaged as vocabulary."""
    if candidate.layer != "vocabulary":
        return False
    suggested = (candidate.suggested_layer or "vocabulary").strip().lower()
    return suggested == "vocabulary"


def _approved_context(ac: SemanticCandidate) -> dict[str, Any]:
    """Context from the approved concept's own definitions — never its domain slug."""
    for d in ac.definitions:
        if not isinstance(d, dict):
            continue
        ctx_raw = d.get("context")
        if isinstance(ctx_raw, dict) and any(
            str(ctx_raw.get(k) or "").strip() for k in ("department", "application", "process")
        ):
            return ctx_raw
    return {}


def _classify_pair(
    def_a: dict[str, Any],
    def_b: dict[str, Any],
    *,
    emb_dist: float,
    ctx_div: float,
    ev_ov: float,
    same_thresh: float,
    diff_thresh: float,
) -> tuple[str, str]:
    """Return (suggested_action, reason) for a pair of contextual definitions."""
    text_a = str(def_a.get("text") or "").strip()
    text_b = str(def_b.get("text") or "").strip()
    if (
        len(text_a) < 8
        or len(text_b) < 8
        or def_a.get("quote_grounded") is False
        or def_b.get("quote_grounded") is False
    ):
        return (
            "insufficient_evidence",
            "Short or ungrounded definition requires additional evidence before disambiguation.",
        )
    if emb_dist >= diff_thresh and ctx_div >= 0.5 and ev_ov == 0.0:
        return (
            "different_concept",
            f"High embedding distance ({emb_dist:.2f}), divergent contexts ({ctx_div:.2f}), and disjoint evidence.",
        )
    if emb_dist < same_thresh and ctx_div >= 0.5:
        return (
            "contextual_definition",
            f"Similar meaning (distance {emb_dist:.2f}) across distinct contexts ({ctx_div:.2f}).",
        )
    if emb_dist < same_thresh and ctx_div < 0.5:
        return (
            "same_concept",
            f"Close definitions (distance {emb_dist:.2f}) in aligned context ({ctx_div:.2f}).",
        )
    if same_thresh <= emb_dist < diff_thresh:
        return (
            "related_concept",
            f"Moderate semantic distance ({emb_dist:.2f}); definitions may represent related concepts.",
        )
    return (
        "needs_clarification",
        f"Mixed signals (distance {emb_dist:.2f}, context divergence {ctx_div:.2f}, evidence overlap {ev_ov:.2f}).",
    )


def _text_cache_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def suggest_senses(
    candidate: SemanticCandidate,
    *,
    approved_concepts: list[SemanticCandidate] | None = None,
    embedder: _TextEmbedder | None = None,
) -> list[dict[str, Any]]:
    """Compute advisory sense suggestions for one candidate.

    Returns [] for non-vocabulary-triaged candidates or candidates with < 2 definitions
    and no matching approved concept. Never mutates or auto-merges.
    """
    if not _is_vocabulary_triaged(candidate):
        return []

    defs = [d for d in candidate.definitions if isinstance(d, dict) and str(d.get("text") or "").strip()]
    approved_matches = [
        c
        for c in (approved_concepts or [])
        if c.candidate_id != candidate.candidate_id
        and c.status in {"approved", "modified"}
        and c.normalized_label == candidate.normalized_label
        and (
            str(c.definition or "").strip()
            or any(isinstance(d, dict) and str(d.get("text") or "").strip() for d in c.definitions)
        )
    ]

    if len(defs) < 2 and not approved_matches:
        return []

    if embedder is None:
        try:
            embedder = get_embedding_provider()
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("sense_suggestions: embedding provider unavailable (%s); using Jaccard", exc)
            embedder = None

    texts_to_embed: dict[str, str] = {}
    for d in defs:
        did = str(d.get("definition_id") or "")
        if did:
            texts_to_embed[did] = str(d.get("text") or "").strip()
    for ac in approved_matches:
        ac_text = str(ac.definition or "").strip()
        if not ac_text:
            for d in ac.definitions:
                if isinstance(d, dict) and str(d.get("text") or "").strip():
                    ac_text = str(d["text"]).strip()
                    break
        texts_to_embed[f"approved:{ac.candidate_id}"] = ac_text

    vectors: dict[str, list[float]] = {}
    distance_method = "jaccard"
    if embedder is not None and texts_to_embed:
        try:
            for k, txt in texts_to_embed.items():
                cache_key = _text_cache_key(txt)
                if cache_key in _EMBED_CACHE:
                    vectors[k] = _EMBED_CACHE[cache_key]
                    continue
                emb = await embedder.embed(txt)
                vec = [float(x) for x in emb.vector]
                _EMBED_CACHE[cache_key] = vec
                vectors[k] = vec
            distance_method = "cosine"
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("sense_suggestions: embed failed (%s); falling back to Jaccard", exc)
            vectors = {}
            distance_method = "jaccard"

    same_thresh = _COS_SAME if distance_method == "cosine" else _JAC_SAME
    diff_thresh = _COS_DIFF if distance_method == "cosine" else _JAC_DIFF

    def _dist(key_a: str, text_a: str, key_b: str, text_b: str) -> float:
        if key_a in vectors and key_b in vectors:
            return _cosine_distance(vectors[key_a], vectors[key_b])
        return _token_jaccard_distance(text_a, text_b)

    suggestions: list[dict[str, Any]] = []

    # 1. Pairwise definition comparisons within this term key
    for def_a, def_b in combinations(defs, 2):
        id_a = str(def_a.get("definition_id") or "")
        id_b = str(def_b.get("definition_id") or "")
        text_a = str(def_a.get("text") or "").strip()
        text_b = str(def_b.get("text") or "").strip()
        emb_dist = _dist(id_a, text_a, id_b, text_b)
        ctx_a_raw = def_a.get("context")
        ctx_b_raw = def_b.get("context")
        ctx_a: dict[str, Any] = ctx_a_raw if isinstance(ctx_a_raw, dict) else {}
        ctx_b: dict[str, Any] = ctx_b_raw if isinstance(ctx_b_raw, dict) else {}
        ctx_div = context_divergence(ctx_a, ctx_b)
        ev_ov = evidence_overlap(
            list(def_a.get("evidence_refs") or []),
            list(def_b.get("evidence_refs") or []),
        )
        action, reason = _classify_pair(
            def_a,
            def_b,
            emb_dist=emb_dist,
            ctx_div=ctx_div,
            ev_ov=ev_ov,
            same_thresh=same_thresh,
            diff_thresh=diff_thresh,
        )
        suggestions.append(
            {
                "pair": [id_a, id_b],
                "suggested_action": action,
                "signals": {
                    "embedding_distance": emb_dist,
                    "context_divergence": ctx_div,
                    "evidence_overlap": ev_ov,
                    "existing_approved_match": None,
                    "distance_method": distance_method,
                },
                "reason": reason,
                "requires_review": True,
            }
        )

    # 2. Comparisons against existing approved concepts with the same normalized label
    for ac in approved_matches:
        ac_key = f"approved:{ac.candidate_id}"
        ac_text = texts_to_embed.get(ac_key, str(ac.definition or "").strip())
        ac_ctx = _approved_context(ac)
        ac_ev = [str(e.get("quote_hash") or "") for e in ac.evidence if isinstance(e, dict)]
        for d in ac.definitions:
            if isinstance(d, dict):
                ac_ev.extend(str(r) for r in (d.get("evidence_refs") or []) if r)
        for d in defs:
            did = str(d.get("definition_id") or "")
            d_text = str(d.get("text") or "").strip()
            emb_dist = _dist(did, d_text, ac_key, ac_text)
            ctx_raw = d.get("context")
            ctx_d: dict[str, Any] = ctx_raw if isinstance(ctx_raw, dict) else {}
            ctx_div = context_divergence(ctx_d, ac_ctx)
            ev_ov = evidence_overlap(list(d.get("evidence_refs") or []), ac_ev)
            action, reason = _classify_pair(
                d,
                {"text": ac_text, "quote_grounded": True},
                emb_dist=emb_dist,
                ctx_div=ctx_div,
                ev_ov=ev_ov,
                same_thresh=same_thresh,
                diff_thresh=diff_thresh,
            )
            suggestions.append(
                {
                    "pair": [did, ac.candidate_id],
                    "suggested_action": action,
                    "signals": {
                        "embedding_distance": emb_dist,
                        "context_divergence": ctx_div,
                        "evidence_overlap": ev_ov,
                        "existing_approved_match": ac.candidate_id,
                        "distance_method": distance_method,
                    },
                    "reason": f"Compared with approved concept {ac.label!r}: {reason}",
                    "requires_review": True,
                }
            )

    return suggestions


def suggest_senses_sync(
    candidate: SemanticCandidate,
    *,
    approved_concepts: list[SemanticCandidate] | None = None,
    embedder: _TextEmbedder | None = None,
) -> list[dict[str, Any]]:
    """Synchronous wrapper around :func:`suggest_senses`."""
    return _run_coro(
        suggest_senses(candidate, approved_concepts=approved_concepts, embedder=embedder)
    )

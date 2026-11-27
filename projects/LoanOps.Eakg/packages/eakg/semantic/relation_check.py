"""Typed relation classification for vocabulary duplicate pairs (proposed only).

Never auto-merges. Stewards still decide via merge / alt_label / keep separate.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

RelationType = Literal[
    "exact_synonym",
    "alt_label",
    "broader",
    "narrower",
    "related",
    "distinct",
    "unknown",
]

ALLOWED: frozenset[str] = frozenset(
    {
        "exact_synonym",
        "alt_label",
        "broader",
        "narrower",
        "related",
        "distinct",
        "unknown",
    }
)

_SYSTEM = (
    "You classify the lexical relation between two vocabulary labels from a "
    "loan-servicing domain. Return STRICT JSON: "
    '{"relation":"exact_synonym|alt_label|broader|narrower|related|distinct|unknown",'
    '"confidence":0.0}. No prose.'
)


def _fallback(a: str, b: str) -> RelationType:
    na = a.strip().lower()
    nb = b.strip().lower()
    if not na or not nb:
        return "unknown"
    if na == nb:
        return "exact_synonym"
    if na in nb:
        return "narrower"
    if nb in na:
        return "broader"
    return "related"


def parse_relation_payload(raw: str) -> tuple[RelationType, float]:
    text = (raw or "").strip()
    if not text:
        return "unknown", 0.0
    # Tolerate fenced JSON.
    fence = re.search(r"\{[^{}]*\}", text, re.S)
    blob = fence.group(0) if fence else text
    try:
        data = json.loads(blob)
    except json.JSONDecodeError:
        return "unknown", 0.0
    if not isinstance(data, dict):
        return "unknown", 0.0
    rel = str(data.get("relation") or "unknown").strip().lower()
    if rel not in ALLOWED:
        rel = "unknown"
    try:
        conf = float(data.get("confidence") or 0.0)
    except (TypeError, ValueError):
        conf = 0.0
    conf = max(0.0, min(1.0, conf))
    return rel, conf  # type: ignore[return-value]


async def classify_pair(
    label_a: str,
    label_b: str,
    *,
    chat: Any | None = None,
) -> dict[str, Any]:
    """Classify one pair. Falls back to deterministic heuristic when LLM unavailable."""
    a = str(label_a or "").strip()
    b = str(label_b or "").strip()
    if not a or not b:
        return {
            "relation": "unknown",
            "confidence": 0.0,
            "source": "empty",
            "requires_review": True,
        }
    if chat is None:
        try:
            from packages.common.providers.factory import get_chat_provider

            chat = get_chat_provider()
        except Exception:  # noqa: BLE001
            rel = _fallback(a, b)
            return {
                "relation": rel,
                "confidence": 0.4,
                "source": "heuristic",
                "requires_review": True,
            }
    try:
        prompt = json.dumps({"label_a": a, "label_b": b})
        resp = await chat.complete(
            prompt, system=_SYSTEM, json_mode=True, max_tokens=80
        )
        content = getattr(resp, "content", None) or str(resp)
        rel, conf = parse_relation_payload(str(content))
        if rel == "unknown":
            rel = _fallback(a, b)
            return {
                "relation": rel,
                "confidence": 0.35,
                "source": "heuristic_after_llm",
                "requires_review": True,
            }
        return {
            "relation": rel,
            "confidence": conf,
            "source": "llm",
            "requires_review": True,
        }
    except Exception:  # noqa: BLE001
        rel = _fallback(a, b)
        return {
            "relation": rel,
            "confidence": 0.4,
            "source": "heuristic",
            "requires_review": True,
        }


def _pair_key(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a <= b else (b, a)


async def classify_duplicate_suggestions(
    candidates: list[dict[str, Any]],
    *,
    max_pairs: int = 20,
    chat: Any | None = None,
) -> int:
    """Annotate ``duplicate_of_suggestions`` with ``relation_type`` (capped).

    Returns number of pairs classified. Never mutates merge decisions.
    """
    # Collect unique undirected pairs from existing suggestions, highest score first.
    pair_scores: dict[tuple[str, str], tuple[float, dict[str, Any], dict[str, Any]]] = {}
    by_id = {str(c.get("candidate_id") or ""): c for c in candidates}

    for c in candidates:
        src_id = str(c.get("candidate_id") or "")
        for sug in c.get("duplicate_of_suggestions") or []:
            if not isinstance(sug, dict):
                continue
            dst_id = str(sug.get("candidate_id") or "")
            if not src_id or not dst_id or src_id == dst_id:
                continue
            key = _pair_key(src_id, dst_id)
            score = float(sug.get("score") or 0.0)
            prev = pair_scores.get(key)
            if prev is None or score > prev[0]:
                other = by_id.get(dst_id) or {
                    "candidate_id": dst_id,
                    "label": str(sug.get("label") or dst_id),
                }
                pair_scores[key] = (score, c, other)

    ranked = sorted(pair_scores.values(), key=lambda t: -t[0])[: max(0, int(max_pairs))]
    classified = 0
    relation_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    for _score, left, right in ranked:
        a = str(left.get("label") or "")
        b = str(right.get("label") or "")
        result = await classify_pair(a, b, chat=chat)
        key = _pair_key(
            str(left.get("candidate_id") or ""),
            str(right.get("candidate_id") or ""),
        )
        relation_by_pair[key] = result
        classified += 1

    for c in candidates:
        src_id = str(c.get("candidate_id") or "")
        suggestions = list(c.get("duplicate_of_suggestions") or [])
        updated: list[dict[str, Any]] = []
        for sug in suggestions:
            if not isinstance(sug, dict):
                continue
            dst_id = str(sug.get("candidate_id") or "")
            key = _pair_key(src_id, dst_id)
            hit = relation_by_pair.get(key)
            if hit is None:
                updated.append(sug)
                continue
            updated.append(
                {
                    **sug,
                    "relation_type": hit["relation"],
                    "relation_confidence": hit["confidence"],
                    "relation_source": hit["source"],
                    "requires_review": True,
                }
            )
        c["duplicate_of_suggestions"] = updated
    return classified

"""Deterministic confidence scoring for semantic candidates (ADR-036)."""

from __future__ import annotations

from typing import Any


def score_confidence(
    *,
    source: str,
    evidence: list[dict[str, Any]] | None = None,
    ambiguous: bool = False,
    grounded: bool = True,
) -> float:
    """Return a score in ``[0.0, 1.0]``.

    Factors:
    - source: structural 0.55, llm 0.45, embedding 0.40, both 0.70
    - evidence page count (up to +0.20)
    - grounded quote required for LLM (+0 / -0.25 if ungrounded)
    - ambiguous (-0.15)
    """
    src = (source or "structural").lower()
    if src in {"both", "structural+llm", "llm+structural"}:
        base = 0.70
    elif src == "llm":
        base = 0.45
    elif src in {"embedding", "kg_extraction"}:
        base = 0.40
    else:
        base = 0.55

    pages = {
        str(e.get("page_id") or "")
        for e in (evidence or [])
        if isinstance(e, dict) and e.get("page_id")
    }
    base += min(0.20, 0.05 * max(0, len(pages)))

    if not grounded and src in {
        "llm",
        "both",
        "structural+llm",
        "llm+structural",
        "embedding",
    }:
        base -= 0.25
    if ambiguous:
        base -= 0.15
    return round(max(0.0, min(1.0, base)), 3)

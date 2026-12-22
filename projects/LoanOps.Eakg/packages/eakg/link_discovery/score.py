"""Confidence scoring, source-class independence, and decision precedence (ADR-041)."""

from __future__ import annotations

from dataclasses import replace

from .models import LinkCandidate, VerificationStatus

# Priority-based base confidence per discovery method (higher = stronger signal).
METHOD_BASE_CONFIDENCE: dict[str, float] = {
    "manual": 1.00,
    "explicit_url": 0.96,
    "remote_link": 0.94,
    "mr_text": 0.72,
    "commit": 0.70,
    "branch": 0.68,
    "jira_comment": 0.74,
    "gitlab_related": 0.76,
    "webhook": 0.55,
}

# Methods that auto-confirm on their own after parse sanity check (priority 1-2).
DIRECT_AUTO_CONFIRM_METHODS: frozenset[str] = frozenset({"explicit_url", "remote_link"})

# Sticky precedence: higher rank wins and cannot be downgraded by lower rank.
STATUS_PRECEDENCE: dict[VerificationStatus, int] = {
    "candidate": 0,
    "auto_confirmed": 1,
    "human_confirmed": 2,
    "rejected": 3,
}


def resolve_verification_status(
    existing: VerificationStatus | None,
    proposed: VerificationStatus,
) -> VerificationStatus:
    """Enforce sticky decision precedence: ``rejected > human_confirmed > auto_confirmed > candidate``."""
    if existing is None:
        return proposed
    if STATUS_PRECEDENCE[existing] >= STATUS_PRECEDENCE[proposed]:
        return existing
    return proposed


def score_candidate(candidate: LinkCandidate) -> LinkCandidate:
    """Score a normalized ``LinkCandidate`` using source-class independence rules."""
    methods = set(candidate.discovery_methods)
    source_classes = {
        ev.source_class for ev in candidate.evidence if ev.source_class != "webhook"
    }

    if "manual" in methods or "manual" in source_classes:
        return replace(candidate, confidence=1.0, verification_status="human_confirmed")

    if not methods and not candidate.evidence:
        return replace(candidate, confidence=0.0, verification_status="candidate")

    # Best single-method base confidence
    base = max((METHOD_BASE_CONFIDENCE.get(m, 0.50) for m in methods), default=0.50)

    # Independence boost: count DISTINCT non-webhook evidence source classes.
    # (MR title + description share source_class='mr_text', so they count once.)
    # ADR-041 hardening: if an MR was found via mr_text, do not count gitlab_meta
    # alone as a second independent class (since gitlab_related only inspects mr_text hits).
    effective_classes = set(source_classes)
    if "mr_text" in effective_classes and "gitlab_meta" in effective_classes:
        effective_classes.discard("gitlab_meta")

    distinct_count = len(effective_classes)
    bonus = min(0.24, max(0, distinct_count - 1) * 0.12)
    confidence = min(0.99, round(base + bonus, 3))

    has_composite_mr = bool(candidate.project_id.strip() and candidate.mr_iid.strip())
    if not has_composite_mr:
        # Require non-empty composite key (project_id + mr_iid) before auto_confirmed.
        status: VerificationStatus = "candidate"
    elif methods & DIRECT_AUTO_CONFIRM_METHODS:
        status = "auto_confirmed"
    elif distinct_count >= 2:
        status = "auto_confirmed"
    else:
        status = "candidate"

    return replace(candidate, confidence=confidence, verification_status=status)


def score_candidates(candidates: list[LinkCandidate]) -> list[LinkCandidate]:
    """Score all candidates and return sorted by descending confidence."""
    scored = [score_candidate(c) for c in candidates]
    scored.sort(key=lambda c: (-c.confidence, c.issue_key, c.project_id, c.mr_iid))
    return scored

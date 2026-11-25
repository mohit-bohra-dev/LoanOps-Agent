"""Shared event-sourced ontology candidate state (ADR-035 / ADR-036 wrapper).

Implementation lives in :mod:`packages.eakg.semantic.state`. This module
re-exports the ADR-035 surface for existing callers and tests.
"""

from __future__ import annotations

from packages.eakg.semantic.state import (
    CANDIDATE_KINDS,
    CANDIDATE_STATUSES,
    DECISION_EVENT,
    CandidateState,
    SemanticCandidate,
    fold_candidates,
    normalize_label,
    ontology_repository_id,
    quote_hash,
    signature,
)

__all__ = [
    "CANDIDATE_KINDS",
    "CANDIDATE_STATUSES",
    "DECISION_EVENT",
    "CandidateState",
    "SemanticCandidate",
    "fold_candidates",
    "normalize_label",
    "ontology_repository_id",
    "quote_hash",
    "signature",
]

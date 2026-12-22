"""Jira–GitLab Link Discovery package (ADR-041)."""

from .models import (
    CONFIRMED_STATUSES,
    STICKY_HUMAN_STATUSES,
    LinkCandidate,
    LinkEvidence,
    SourceClass,
    VerificationStatus,
    is_valid_jira_key,
    make_link_id,
    mr_composite_id,
    mr_iri_slug,
    scrub_evidence_excerpt,
    split_mr_id,
    strip_identity_trailers,
)
from .normalize import dedupe_candidates
from .persist import (
    LOANOPS_NS,
    PAST_LINKS_GRAPH_NAME,
    create_manual_link,
    decide_link,
    list_links,
    upsert_links,
)
from .score import (
    DIRECT_AUTO_CONFIRM_METHODS,
    METHOD_BASE_CONFIDENCE,
    STATUS_PRECEDENCE,
    resolve_verification_status,
    score_candidate,
    score_candidates,
)
from .service import LinkDiscoveryService

__all__ = [
    "CONFIRMED_STATUSES",
    "DIRECT_AUTO_CONFIRM_METHODS",
    "LOANOPS_NS",
    "METHOD_BASE_CONFIDENCE",
    "PAST_LINKS_GRAPH_NAME",
    "STATUS_PRECEDENCE",
    "STICKY_HUMAN_STATUSES",
    "LinkCandidate",
    "LinkDiscoveryService",
    "LinkEvidence",
    "SourceClass",
    "VerificationStatus",
    "create_manual_link",
    "decide_link",
    "dedupe_candidates",
    "is_valid_jira_key",
    "list_links",
    "make_link_id",
    "mr_composite_id",
    "mr_iri_slug",
    "resolve_verification_status",
    "score_candidate",
    "score_candidates",
    "scrub_evidence_excerpt",
    "split_mr_id",
    "strip_identity_trailers",
    "upsert_links",
]

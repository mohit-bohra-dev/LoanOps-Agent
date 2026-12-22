"""Core models and PII-hygiene helpers for Jira–GitLab Link Discovery (ADR-041)."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

_logger = logging.getLogger(__name__)

JIRA_KEY_EXACT_RE = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")


def is_valid_jira_key(key: str) -> bool:
    """Return True iff ``key`` matches canonical Jira key syntax (e.g. ``ESC-101``)."""
    return bool(JIRA_KEY_EXACT_RE.match(key.strip().upper()))

SourceClass = Literal[
    "mr_text",
    "branch",
    "commit",
    "jira_side",
    "gitlab_meta",
    "webhook",
    "manual",
]

VerificationStatus = Literal[
    "candidate",
    "auto_confirmed",
    "human_confirmed",
    "rejected",
]

CONFIRMED_STATUSES: frozenset[str] = frozenset({"auto_confirmed", "human_confirmed"})
STICKY_HUMAN_STATUSES: frozenset[str] = frozenset({"human_confirmed", "rejected"})

_TRAILER_RE = re.compile(
    r"^\s*(co-authored-by|signed-off-by|reviewed-by|acked-by)\s*:.*$",
    re.IGNORECASE | re.MULTILINE,
)
_EXCERPT_MAX_LEN = 160


def slug_safe(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip("-") or "item"


def mr_composite_id(project_id: str, mr_iid: str) -> str:
    """Canonical composite MR id ``{project_id}!{iid}``."""
    pid = str(project_id).strip()
    iid = str(mr_iid).strip()
    if pid and iid:
        return f"{pid}!{iid}"
    return iid or pid


def split_mr_id(mr_id: str, default_project_id: str = "") -> tuple[str, str]:
    """Split a composite MR id (``project!iid`` or ``project:iid``) into ``(project_id, iid)``."""
    raw = str(mr_id).strip()
    for sep in ("!", ":"):
        if sep in raw:
            pid, iid = raw.split(sep, 1)
            return pid.strip(), iid.strip()
    return default_project_id.strip(), raw


def mr_iri_slug(project_id: str, mr_iid: str) -> str:
    """Slug-safe IRI suffix for ``past:mr/{project_id}-{iid}``."""
    pid = slug_safe(project_id) if project_id.strip() else ""
    iid = slug_safe(mr_iid)
    if pid:
        return f"{pid}-{iid}"
    return iid


def make_link_id(issue_key: str, project_id: str, mr_iid: str) -> str:
    """Deterministic link key slug for ``(issue_key, project_id, mr_iid)``."""
    key_slug = slug_safe(issue_key.upper())
    return f"{key_slug}--{mr_iri_slug(project_id, mr_iid)}"


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def strip_identity_trailers(text: str) -> str:
    """Remove identity-bearing git commit trailers (Co-authored-by, Signed-off-by, etc.)."""
    cleaned = _TRAILER_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


async def scrub_evidence_excerpt(text: str, pii_provider: Any | None = None) -> tuple[str, str]:
    """Return ``(excerpt_hash, short_scrubbed_excerpt)`` safe for persistence.

    Strips git identity trailers before running ``await pii_provider.anonymise(...)``
    (if supplied) so names/emails never enter the graph store.
    """
    cleaned = strip_identity_trailers(text)
    if pii_provider is not None:
        anonymise = getattr(pii_provider, "anonymise", None)
        if callable(anonymise):
            try:
                result = await anonymise(cleaned)
                if isinstance(result, str):
                    cleaned = result
                elif hasattr(result, "anonymised") and isinstance(result.anonymised, str):
                    cleaned = result.anonymised
            except Exception as exc:  # noqa: BLE001 — fail-safe: log warning, still strip & truncate
                _logger.warning("PII anonymise failed during link evidence scrub: %s", exc)
    compact = re.sub(r"\s+", " ", cleaned).strip()
    digest = hashlib.sha256(compact.encode("utf-8")).hexdigest()[:16]
    excerpt = compact[:_EXCERPT_MAX_LEN]
    return digest, excerpt


@dataclass(frozen=True)
class LinkEvidence:
    """Single piece of provenance supporting an issue ↔ MR link candidate."""

    source_class: SourceClass
    discovery_method: str
    source_ref: str
    excerpt_hash: str
    excerpt: str
    retrieved_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_class": self.source_class,
            "discovery_method": self.discovery_method,
            "source_ref": self.source_ref,
            "excerpt_hash": self.excerpt_hash,
            "excerpt": self.excerpt,
            "retrieved_at": self.retrieved_at,
        }


@dataclass(frozen=True)
class LinkCandidate:
    """Normalized, scored candidate link between one Jira issue and one GitLab MR."""

    issue_key: str
    project_id: str
    mr_iid: str
    discovery_methods: tuple[str, ...]
    evidence: tuple[LinkEvidence, ...]
    confidence: float = 0.0
    verification_status: VerificationStatus = "candidate"
    mr_updated_at: str | None = None
    mr_title: str = ""
    reviewer: str | None = None
    note: str = ""

    @property
    def mr_id(self) -> str:
        return mr_composite_id(self.project_id, self.mr_iid)

    @property
    def link_id(self) -> str:
        return make_link_id(self.issue_key, self.project_id, self.mr_iid)

    @property
    def distinct_source_classes(self) -> tuple[str, ...]:
        return tuple(sorted({e.source_class for e in self.evidence}))

    def to_dict(self) -> dict[str, Any]:
        return {
            "link_id": self.link_id,
            "issue_key": self.issue_key,
            "project_id": self.project_id,
            "mr_iid": self.mr_iid,
            "mr_id": self.mr_id,
            "discovery_methods": list(self.discovery_methods),
            "source_classes": list(self.distinct_source_classes),
            "evidence": [e.to_dict() for e in self.evidence],
            "confidence": round(self.confidence, 3),
            "verification_status": self.verification_status,
            "mr_updated_at": self.mr_updated_at,
            "mr_title": self.mr_title,
            "reviewer": self.reviewer,
            "note": self.note,
        }

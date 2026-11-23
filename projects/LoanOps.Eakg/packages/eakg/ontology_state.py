"""Shared event-sourced ontology candidate state (ADR-035 Phase 2).

Proposals (``ontology:<domain>`` jsonl) are *append-only snapshots* emitted by
discovery; review decisions are *append-only events* emitted by the reviewer.
The current state of every candidate is folded deterministically from those two
streams — never by rewriting the jsonl in place (contrast ``review.decide``).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

# Candidate kinds emitted by discovery. ``synonym_add`` attaches a label to an
# already-active concept rather than minting a new one.
CANDIDATE_KINDS = frozenset(
    {"concept", "rule", "relationship", "process_step", "synonym_add"}
)

# Terminal/visible statuses a candidate can fold into.
CANDIDATE_STATUSES = frozenset(
    {"pending_review", "approved", "rejected", "merged", "modified", "unstaged"}
)

DECISION_EVENT = "ontology.decision"

_WS = re.compile(r"[^a-z0-9]+")


def ontology_repository_id(domain: str) -> str:
    """Artifact-store proposals repository id for a domain."""
    return f"ontology:{domain}"


def normalize_label(label: str) -> str:
    """Lowercase, collapse non-alphanumerics to single spaces, strip."""
    return _WS.sub(" ", str(label).lower()).strip()


def signature(domain: str, kind: str, label: str) -> str:
    """Stable candidate id: ``sha256(domain|kind|normalized_label)``."""
    norm = normalize_label(label)
    blob = f"{domain}|{kind}|{norm}".encode()
    return hashlib.sha256(blob).hexdigest()


def quote_hash(quote: str) -> str:
    return hashlib.sha256(str(quote).encode("utf-8")).hexdigest()[:16]


@dataclass
class CandidateState:
    """Folded view of one candidate across proposal + decision streams."""

    candidate_id: str
    domain: str
    kind: str
    label: str
    normalized_label: str
    signature: str
    status: str = "pending_review"
    source: str = "structural"
    evidence: list[dict[str, Any]] = field(default_factory=list)
    merge_into: str | None = None
    revision: int = 0
    created_at: str = ""
    updated_at: str = ""

    @property
    def evidence_page_count(self) -> int:
        return len({str(e.get("page_id") or "") for e in self.evidence if e.get("page_id")})

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "domain": self.domain,
            "kind": self.kind,
            "label": self.label,
            "normalized_label": self.normalized_label,
            "signature": self.signature,
            "status": self.status,
            "source": self.source,
            "evidence": self.evidence,
            "evidence_page_count": self.evidence_page_count,
            "merge_into": self.merge_into,
            "revision": self.revision,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def _merge_evidence(
    base: list[dict[str, Any]], incoming: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for ev in [*base, *incoming]:
        if not isinstance(ev, dict):
            continue
        key = str(ev.get("quote_hash") or quote_hash(str(ev.get("quote") or "")))
        ev = {**ev, "quote_hash": key}
        seen[key] = ev
    return list(seen.values())


def fold_candidates(
    proposals: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    *,
    domain: str,
) -> dict[str, CandidateState]:
    """Rebuild candidate state for one domain from append-only streams."""
    states: dict[str, CandidateState] = {}

    for row in proposals:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("candidate_id") or row.get("signature") or "")
        if not cid:
            continue
        existing = states.get(cid)
        if existing is None:
            states[cid] = CandidateState(
                candidate_id=cid,
                domain=str(row.get("domain") or domain),
                kind=str(row.get("kind") or "concept"),
                label=str(row.get("label") or ""),
                normalized_label=str(
                    row.get("normalized_label") or normalize_label(str(row.get("label") or ""))
                ),
                signature=str(row.get("signature") or cid),
                source=str(row.get("source") or "structural"),
                evidence=_merge_evidence([], list(row.get("evidence") or [])),
                created_at=str(row.get("created_at") or row.get("updated_at") or ""),
                updated_at=str(row.get("updated_at") or row.get("created_at") or ""),
            )
        else:
            # Later snapshot refreshes mutable base fields + appends evidence.
            existing.label = str(row.get("label") or existing.label)
            existing.kind = str(row.get("kind") or existing.kind)
            existing.evidence = _merge_evidence(existing.evidence, list(row.get("evidence") or []))
            existing.updated_at = str(row.get("updated_at") or existing.updated_at)

    # Apply decision events in chronological order.
    ordered = sorted(
        (d for d in decisions if isinstance(d, dict) and d.get("event") == DECISION_EVENT),
        key=lambda d: str(d.get("decided_at") or ""),
    )
    for ev in ordered:
        if str(ev.get("domain") or "") != domain:
            continue
        cid = str(ev.get("candidate_id") or "")
        st = states.get(cid)
        if st is None:
            continue
        action = str(ev.get("action") or "")
        st.revision += 1
        st.updated_at = str(ev.get("decided_at") or st.updated_at)
        if action == "approve":
            st.status = "approved"
        elif action == "reject":
            st.status = "rejected"
        elif action == "unstage":
            st.status = "unstaged"
        elif action == "merge":
            st.status = "merged"
            st.merge_into = str(ev.get("merge_into") or "") or None
        elif action == "modify":
            st.status = "modified"
            patch = ev.get("patch")
            if isinstance(patch, dict):
                if patch.get("label"):
                    st.label = str(patch["label"])
                    st.normalized_label = normalize_label(st.label)
                if patch.get("kind"):
                    st.kind = str(patch["kind"])

    return states

"""Proposal status integrity (M1a) — steward statuses require decide events.

Candidates reach ``approved`` / ``modified`` only by folding human
``ontology.decision`` events (see ``ontology_review.decide``). Proposal
payloads must not claim those statuses directly.

Lifecycle naming (non-breaking; left as-is):

| Brief / desired | Repo today |
|-----------------|------------|
| ``in_review`` | ``under_review`` (via ``claim``) |
| ``merged_into(X)`` | ``status=merged`` + ``merge_into`` field |
| ``proposed`` | also legacy ``pending_review`` on ontology UI emit |
"""

from __future__ import annotations

from typing import Any

# Statuses that may only appear after a human decide event is folded.
STEWARD_ONLY_PROPOSAL_STATUSES: frozenset[str] = frozenset({"approved", "modified"})


class ProposalIntegrityError(ValueError):
    """Raised when a proposal payload claims a steward-only status."""


def proposal_status(row: dict[str, Any]) -> str:
    return str(row.get("status") or "").strip().lower()


def _forbidden_definition_statuses(row: dict[str, Any]) -> list[str]:
    defs = row.get("definitions")
    if not isinstance(defs, list):
        return []
    bad: list[str] = []
    for d in defs:
        if not isinstance(d, dict):
            continue
        dst = str(d.get("status") or "").strip().lower()
        if dst in STEWARD_ONLY_PROPOSAL_STATUSES:
            bad.append(dst)
    return bad


def assert_proposal_writable(row: dict[str, Any]) -> None:
    """Reject proposal rows that claim steward-only status.

    Call from every artifact-store ``append_proposal`` path so the API cannot
    bypass the guard even when the Postgres trigger is absent (file backend).
    """
    if not isinstance(row, dict):
        raise ProposalIntegrityError("proposal payload must be a dict")
    st = proposal_status(row)
    if st in STEWARD_ONLY_PROPOSAL_STATUSES:
        raise ProposalIntegrityError(
            f"proposal payload.status={st!r} is steward-only; "
            "use ontology_review.decide (approve/modify) instead"
        )
    bad_defs = _forbidden_definition_statuses(row)
    if bad_defs:
        raise ProposalIntegrityError(
            f"proposal payload.definitions[].status={bad_defs[0]!r} is steward-only; "
            "use ontology_review.decide (modify) instead"
        )


def audit_forbidden_proposal_statuses(
    proposals: list[dict[str, Any]],
    *,
    repository_id: str = "",
) -> list[dict[str, Any]]:
    """Return existing rows that would violate the new guard (report only).

    Does **not** mutate or delete anything — operators decide remediation.
    """
    findings: list[dict[str, Any]] = []
    for idx, row in enumerate(proposals):
        if not isinstance(row, dict):
            continue
        st = proposal_status(row)
        bad_defs = _forbidden_definition_statuses(row)
        if st not in STEWARD_ONLY_PROPOSAL_STATUSES and not bad_defs:
            continue
        findings.append(
            {
                "repository_id": repository_id,
                "index": idx,
                "candidate_id": str(row.get("candidate_id") or row.get("signature") or ""),
                "status": st if st in STEWARD_ONLY_PROPOSAL_STATUSES else f"definitions[].status={bad_defs[0]}",
                "label": str(row.get("label") or row.get("pref_label") or ""),
                "layer": str(row.get("layer") or ""),
            }
        )
    return findings


def audit_store_proposals(
    read_proposals: Any,
    repository_ids: list[str],
) -> dict[str, Any]:
    """Scan proposal streams for steward-only statuses (backfill check)."""
    all_findings: list[dict[str, Any]] = []
    for rid in repository_ids:
        rows = read_proposals(rid)
        if not isinstance(rows, list):
            continue
        all_findings.extend(
            audit_forbidden_proposal_statuses(rows, repository_id=str(rid))
        )
    return {
        "violations": all_findings,
        "violation_count": len(all_findings),
        "repositories_scanned": list(repository_ids),
        "action": "report_only_no_mutation",
    }

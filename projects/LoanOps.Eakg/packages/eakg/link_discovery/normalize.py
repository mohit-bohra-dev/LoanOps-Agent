"""Normalization and deduplication for link candidates (ADR-041)."""

from __future__ import annotations

from collections.abc import Iterable

from .models import LinkCandidate, LinkEvidence


def dedupe_candidates(candidates: Iterable[LinkCandidate]) -> list[LinkCandidate]:
    """Dedupe by ``(issue_key.upper(), project_id, mr_iid)`` and merge evidence lists."""
    grouped: dict[tuple[str, str, str], dict[str, object]] = {}

    for cand in candidates:
        issue_key = cand.issue_key.strip().upper()
        project_id = cand.project_id.strip()
        mr_iid = cand.mr_iid.strip()
        if not issue_key or not mr_iid:
            continue
        key = (issue_key, project_id, mr_iid)
        bucket = grouped.get(key)
        if bucket is None:
            bucket = {
                "methods": [],
                "evidence_seen": set(),
                "evidence": [],
                "mr_updated_at": cand.mr_updated_at,
                "mr_title": cand.mr_title,
                "reviewer": cand.reviewer,
                "note": cand.note,
            }
            grouped[key] = bucket

        methods: list[str] = bucket["methods"]  # type: ignore[assignment]
        for m in cand.discovery_methods:
            if m and m not in methods:
                methods.append(m)

        seen: set[tuple[str, str, str, str]] = bucket["evidence_seen"]  # type: ignore[assignment]
        evidence: list[LinkEvidence] = bucket["evidence"]  # type: ignore[assignment]
        for ev in cand.evidence:
            ev_key = (ev.source_class, ev.discovery_method, ev.source_ref, ev.excerpt_hash)
            if ev_key not in seen:
                seen.add(ev_key)
                evidence.append(ev)

        if cand.mr_updated_at and not bucket["mr_updated_at"]:
            bucket["mr_updated_at"] = cand.mr_updated_at
        if cand.mr_title and not bucket["mr_title"]:
            bucket["mr_title"] = cand.mr_title
        if cand.reviewer and not bucket["reviewer"]:
            bucket["reviewer"] = cand.reviewer
        if cand.note and not bucket["note"]:
            bucket["note"] = cand.note

    merged: list[LinkCandidate] = []
    for (issue_key, project_id, mr_iid), bucket in sorted(grouped.items()):
        methods = bucket["methods"]  # type: ignore[assignment]
        evidence = bucket["evidence"]  # type: ignore[assignment]
        merged.append(
            LinkCandidate(
                issue_key=issue_key,
                project_id=project_id,
                mr_iid=mr_iid,
                discovery_methods=tuple(methods),
                evidence=tuple(evidence),
                mr_updated_at=bucket["mr_updated_at"],  # type: ignore[arg-type]
                mr_title=str(bucket["mr_title"] or ""),
                reviewer=bucket["reviewer"],  # type: ignore[arg-type]
                note=str(bucket["note"] or ""),
            )
        )
    return merged

"""Persistence for the sibling ``past-experience-links`` named graph (ADR-041).

Write model:
- ``past-experience-links`` is merge/upsert-only; batch re-ingest of
  ``past-experience`` never wipes webhook or manual link decisions.
- Reuses ``loanops:confidence`` and ``loanops:hasEvidence`` (never invents
  ``past:confidence`` or ``past:hasEvidence``).
- Emits ``past:fixedBy`` in the links graph ONLY when verification status is
  ``auto_confirmed`` or ``human_confirmed``.
- Sticky human precedence: ``rejected`` and ``human_confirmed`` are never
  overwritten by automated rediscovery or webhooks.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from packages.common.providers.graph_store import AbstractGraphStore, named_graph_iri

from .models import (
    CONFIRMED_STATUSES,
    LinkCandidate,
    LinkEvidence,
    SourceClass,
    VerificationStatus,
    make_link_id,
    mr_iri_slug,
    scrub_evidence_excerpt,
    slug_safe,
    utc_now_iso,
)
from .score import resolve_verification_status

PAST_NS = "https://loanops.local/ontology/past#"
LOANOPS_NS = "https://loanops.local/ontology/"
XSD_NS = "http://www.w3.org/2001/XMLSchema#"
PAST_LINKS_GRAPH_NAME = "past-experience-links"

# Serialize read-modify-write updates on past-experience-links within a process.
_LINKS_WRITE_LOCK = asyncio.Lock()


def _ttl_escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _lit(value: str) -> str:
    return f'"{_ttl_escape(value)}"'


def _val(row: dict[str, Any], key: str) -> str | None:
    cell = row.get(key)
    if isinstance(cell, dict) and cell.get("value") is not None:
        return str(cell["value"])
    return None


def _as_status(raw: str | None) -> VerificationStatus:
    if raw in ("candidate", "auto_confirmed", "human_confirmed", "rejected"):
        return raw  # type: ignore[return-value]
    return "candidate"


def _as_source_class(raw: str | None) -> SourceClass:
    if raw in (
        "mr_text",
        "branch",
        "commit",
        "jira_side",
        "gitlab_meta",
        "webhook",
        "manual",
    ):
        return raw  # type: ignore[return-value]
    return "mr_text"


def _links_graph_iri() -> str:
    return named_graph_iri(PAST_LINKS_GRAPH_NAME)


def _render_link_triples(cand: LinkCandidate) -> list[str]:
    lid = cand.link_id
    link_iri = f"<{PAST_NS}link/{lid}>"
    issue_iri = f"<{PAST_NS}issue/{slug_safe(cand.issue_key)}>"
    mr_iri = f"<{PAST_NS}mr/{mr_iri_slug(cand.project_id, cand.mr_iid)}>"

    lines: list[str] = [
        f"{link_iri} a past:IssueMrLink ;",
        f"  past:linkId {_lit(lid)} ;",
        f"  past:linksIssue {issue_iri} ;",
        f"  past:linksMr {mr_iri} ;",
        f"  past:issueKey {_lit(cand.issue_key)} ;",
        f"  past:projectId {_lit(cand.project_id)} ;",
        f"  past:mrIid {_lit(cand.mr_iid)} ;",
        f"  past:mrId {_lit(cand.mr_id)} ;",
        f'  loanops:confidence "{cand.confidence:.3f}"^^xsd:decimal ;',
        f"  past:verificationStatus {_lit(cand.verification_status)} ;",
    ]
    for method in cand.discovery_methods:
        lines.append(f"  past:discoveryMethod {_lit(method)} ;")
    if cand.mr_title:
        lines.append(f"  past:mrTitle {_lit(cand.mr_title)} ;")
    if cand.mr_updated_at:
        lines.append(f"  past:mrUpdatedAt {_lit(cand.mr_updated_at)} ;")
    if cand.reviewer:
        lines.append(f"  past:reviewer {_lit(cand.reviewer)} ;")
    if cand.note:
        lines.append(f"  past:decisionNote {_lit(cand.note)} ;")

    ev_blocks: list[str] = []
    for idx, ev in enumerate(cand.evidence):
        ev_iri = f"<{PAST_NS}evidence/{lid}-{idx}>"
        lines.append(f"  loanops:hasEvidence {ev_iri} ;")
        ev_blocks.extend(
            [
                f"{ev_iri} a past:LinkEvidence ;",
                f"  past:sourceClass {_lit(ev.source_class)} ;",
                f"  past:discoveryMethod {_lit(ev.discovery_method)} ;",
                f"  past:sourceRef {_lit(ev.source_ref)} ;",
                f"  past:excerptHash {_lit(ev.excerpt_hash)} ;",
                f"  past:excerpt {_lit(ev.excerpt)} ;",
                f"  past:retrievedAt {_lit(ev.retrieved_at)} .",
                "",
            ]
        )

    lines[-1] = lines[-1].rstrip(" ;") + " ."
    lines.append("")
    lines.extend(ev_blocks)

    if cand.verification_status in CONFIRMED_STATUSES:
        lines.append(f"{issue_iri} past:fixedBy {mr_iri} .")
        # Emit minimal MergeRequest metadata in the links graph so confirmed links
        # remain visible to find_similar_issues even without a prior batch ingest.
        lines.append(f"{mr_iri} a past:MergeRequest ;")
        lines.append(f"  past:mrId {_lit(cand.mr_id)} ;")
        lines.append(f"  past:title {_lit(cand.mr_title or cand.mr_id)} .")
        lines.append("")

    return lines


def _serialize_links_graph(links: list[LinkCandidate]) -> str:
    header = [
        f"@prefix past: <{PAST_NS}> .",
        f"@prefix loanops: <{LOANOPS_NS}> .",
        f"@prefix xsd: <{XSD_NS}> .",
        "",
    ]
    body: list[str] = []
    for cand in sorted(links, key=lambda c: c.link_id):
        body.extend(_render_link_triples(cand))
    return "\n".join(header + body)


async def list_links(
    graph_store: AbstractGraphStore,
    *,
    issue_key: str | None = None,
    status: VerificationStatus | None = None,
) -> list[LinkCandidate]:
    """Read stored ``past:IssueMrLink`` entries from ``past-experience-links``."""
    graph_iri = _links_graph_iri()
    issue_filter = (
        f'FILTER(UCASE(?issueKey) = "{_ttl_escape(issue_key.strip().upper())}")'
        if issue_key
        else ""
    )
    status_filter = (
        f'FILTER(?status = "{_ttl_escape(status)}")' if status is not None else ""
    )
    sparql = f"""
    PREFIX past: <{PAST_NS}>
    PREFIX loanops: <{LOANOPS_NS}>
    SELECT ?linkId ?issueKey ?projectId ?mrIid ?confidence ?status
           ?method ?mrUpdatedAt ?mrTitle ?reviewer ?note
           ?ev ?evClass ?evMethod ?evRef ?evHash ?evExcerpt ?evAt
    WHERE {{
      GRAPH <{graph_iri}> {{
        ?link a past:IssueMrLink ;
              past:linkId ?linkId ;
              past:issueKey ?issueKey ;
              past:projectId ?projectId ;
              past:mrIid ?mrIid ;
              loanops:confidence ?confidence ;
              past:verificationStatus ?status .
        {issue_filter}
        {status_filter}
        OPTIONAL {{ ?link past:discoveryMethod ?method . }}
        OPTIONAL {{ ?link past:mrUpdatedAt ?mrUpdatedAt . }}
        OPTIONAL {{ ?link past:mrTitle ?mrTitle . }}
        OPTIONAL {{ ?link past:reviewer ?reviewer . }}
        OPTIONAL {{ ?link past:decisionNote ?note . }}
        OPTIONAL {{
          ?link loanops:hasEvidence ?ev .
          ?ev past:sourceClass ?evClass ;
              past:discoveryMethod ?evMethod ;
              past:sourceRef ?evRef ;
              past:excerptHash ?evHash ;
              past:excerpt ?evExcerpt ;
              past:retrievedAt ?evAt .
        }}
      }}
    }}
    """
    raw = await graph_store.query(sparql)
    bindings: list[dict[str, Any]] = raw.get("results", {}).get("bindings", [])

    grouped: dict[str, dict[str, Any]] = {}
    for row in bindings:
        lid = _val(row, "linkId")
        ikey = _val(row, "issueKey")
        if not lid or not ikey:
            continue
        bucket = grouped.setdefault(
            lid,
            {
                "issue_key": ikey,
                "project_id": _val(row, "projectId") or "",
                "mr_iid": _val(row, "mrIid") or "",
                "confidence": float(_val(row, "confidence") or 0.0),
                "status": _as_status(_val(row, "status")),
                "methods": [],
                "mr_updated_at": _val(row, "mrUpdatedAt"),
                "mr_title": _val(row, "mrTitle") or "",
                "reviewer": _val(row, "reviewer"),
                "note": _val(row, "note") or "",
                "ev_seen": set(),
                "evidence": [],
            },
        )
        method = _val(row, "method")
        if method and method not in bucket["methods"]:
            bucket["methods"].append(method)
        ev_ref = _val(row, "evRef")
        ev_hash = _val(row, "evHash")
        if ev_ref and ev_hash:
            ev_key = (_val(row, "evClass") or "", _val(row, "evMethod") or "", ev_ref, ev_hash)
            if ev_key not in bucket["ev_seen"]:
                bucket["ev_seen"].add(ev_key)
                bucket["evidence"].append(
                    LinkEvidence(
                        source_class=_as_source_class(_val(row, "evClass")),
                        discovery_method=_val(row, "evMethod") or "mr_text",
                        source_ref=ev_ref,
                        excerpt_hash=ev_hash,
                        excerpt=_val(row, "evExcerpt") or "",
                        retrieved_at=_val(row, "evAt") or "",
                    )
                )

    results = [
        LinkCandidate(
            issue_key=b["issue_key"],
            project_id=b["project_id"],
            mr_iid=b["mr_iid"],
            discovery_methods=tuple(b["methods"]),
            evidence=tuple(b["evidence"]),
            confidence=b["confidence"],
            verification_status=b["status"],
            mr_updated_at=b["mr_updated_at"],
            mr_title=b["mr_title"],
            reviewer=b["reviewer"],
            note=b["note"],
        )
        for b in grouped.values()
    ]
    results.sort(key=lambda c: (-c.confidence, c.issue_key, c.project_id, c.mr_iid))
    return results


async def upsert_links(
    graph_store: AbstractGraphStore,
    candidates: list[LinkCandidate],
) -> dict[str, Any]:
    """Merge/upsert ``candidates`` into ``past-experience-links`` honoring sticky precedence.

    Serialized via ``_LINKS_WRITE_LOCK`` to prevent lost updates under concurrent writes.
    Returns counts plus ``"links"`` holding the post-upsert records for the input candidates.
    """
    async with _LINKS_WRITE_LOCK:
        existing_list = await list_links(graph_store)
        by_id: dict[str, LinkCandidate] = {c.link_id: c for c in existing_list}

        inserted = 0
        updated = 0
        preserved_human = 0
        post_upsert: list[LinkCandidate] = []

        for incoming in candidates:
            lid = incoming.link_id
            prev = by_id.get(lid)
            if prev is None:
                by_id[lid] = incoming
                post_upsert.append(incoming)
                inserted += 1
                continue

            final_status = resolve_verification_status(
                prev.verification_status, incoming.verification_status
            )
            if prev.verification_status in ("human_confirmed", "rejected") and (
                incoming.verification_status not in ("human_confirmed", "rejected")
            ):
                preserved_human += 1
                merged_methods = tuple(
                    dict.fromkeys([*prev.discovery_methods, *incoming.discovery_methods])
                )
                ev_seen = {
                    (e.source_class, e.discovery_method, e.source_ref, e.excerpt_hash)
                    for e in prev.evidence
                }
                merged_ev = list(prev.evidence)
                for ev in incoming.evidence:
                    ek = (ev.source_class, ev.discovery_method, ev.source_ref, ev.excerpt_hash)
                    if ek not in ev_seen:
                        ev_seen.add(ek)
                        merged_ev.append(ev)
                merged_cand = replace(
                    prev,
                    discovery_methods=merged_methods,
                    evidence=tuple(merged_ev),
                    mr_updated_at=incoming.mr_updated_at or prev.mr_updated_at,
                    mr_title=prev.mr_title or incoming.mr_title,
                )
                by_id[lid] = merged_cand
                post_upsert.append(merged_cand)
                continue

            merged_methods = tuple(
                dict.fromkeys([*prev.discovery_methods, *incoming.discovery_methods])
            )
            ev_seen = {
                (e.source_class, e.discovery_method, e.source_ref, e.excerpt_hash)
                for e in prev.evidence
            }
            merged_ev = list(prev.evidence)
            for ev in incoming.evidence:
                ek = (ev.source_class, ev.discovery_method, ev.source_ref, ev.excerpt_hash)
                if ek not in ev_seen:
                    ev_seen.add(ek)
                    merged_ev.append(ev)

            merged_cand = replace(
                incoming,
                discovery_methods=merged_methods,
                evidence=tuple(merged_ev),
                confidence=max(prev.confidence, incoming.confidence),
                verification_status=final_status,
                reviewer=incoming.reviewer or prev.reviewer,
                note=incoming.note or prev.note,
                mr_updated_at=incoming.mr_updated_at or prev.mr_updated_at,
                mr_title=incoming.mr_title or prev.mr_title,
            )
            by_id[lid] = merged_cand
            post_upsert.append(merged_cand)
            updated += 1

        turtle = _serialize_links_graph(list(by_id.values()))
        await graph_store.replace_named_graph(_links_graph_iri(), turtle)
        return {
            "inserted": inserted,
            "updated": updated,
            "preserved_human": preserved_human,
            "total": len(by_id),
            "links": post_upsert,
        }


async def decide_link(
    graph_store: AbstractGraphStore,
    link_id: str,
    decision: str,
    reviewer: str,
    note: str = "",
) -> LinkCandidate:
    """Apply a human Confirm/Reject decision (sticky; never overwritten by auto discovery)."""
    norm_decision = decision.strip().lower()
    if norm_decision in ("confirm", "confirmed", "approve", "approved", "human_confirmed"):
        target_status: VerificationStatus = "human_confirmed"
    elif norm_decision in ("reject", "rejected"):
        target_status = "rejected"
    else:
        raise ValueError(f"Unsupported link decision: {decision!r}")

    async with _LINKS_WRITE_LOCK:
        existing_list = await list_links(graph_store)
        by_id: dict[str, LinkCandidate] = {c.link_id: c for c in existing_list}
        prev = by_id.get(link_id)
        if prev is None:
            raise KeyError(f"Unknown link_id: {link_id}")

        digest, excerpt = await scrub_evidence_excerpt(
            f"human decision={target_status} by {reviewer}: {note}".strip()
        )
        manual_ev = LinkEvidence(
            source_class="manual",
            discovery_method="manual",
            source_ref=f"studio:link/{link_id}",
            excerpt_hash=digest,
            excerpt=excerpt,
            retrieved_at=utc_now_iso(),
        )
        updated_cand = replace(
            prev,
            discovery_methods=tuple(dict.fromkeys([*prev.discovery_methods, "manual"])),
            evidence=(*prev.evidence, manual_ev),
            confidence=1.0 if target_status == "human_confirmed" else 0.0,
            verification_status=target_status,
            reviewer=reviewer.strip() or "reviewer",
            note=note.strip(),
        )
        by_id[link_id] = updated_cand
        turtle = _serialize_links_graph(list(by_id.values()))
        await graph_store.replace_named_graph(_links_graph_iri(), turtle)
        return updated_cand


async def create_manual_link(
    graph_store: AbstractGraphStore,
    *,
    issue_key: str,
    project_id: str,
    mr_iid: str,
    reviewer: str,
    note: str = "",
    mr_title: str = "",
) -> LinkCandidate:
    """Directly assert a ``human_confirmed`` link from Studio."""
    lid = make_link_id(issue_key, project_id, mr_iid)
    digest, excerpt = await scrub_evidence_excerpt(
        f"manual link created by {reviewer}: {note}".strip()
    )
    cand = LinkCandidate(
        issue_key=issue_key.strip().upper(),
        project_id=str(project_id).strip(),
        mr_iid=str(mr_iid).strip(),
        discovery_methods=("manual",),
        evidence=(
            LinkEvidence(
                source_class="manual",
                discovery_method="manual",
                source_ref=f"studio:link/{lid}",
                excerpt_hash=digest,
                excerpt=excerpt,
            ),
        ),
        confidence=1.0,
        verification_status="human_confirmed",
        mr_title=mr_title.strip(),
        reviewer=reviewer.strip() or "reviewer",
        note=note.strip(),
    )
    async with _LINKS_WRITE_LOCK:
        existing_list = await list_links(graph_store)
        by_id = {c.link_id: c for c in existing_list}
        by_id[cand.link_id] = cand
        turtle = _serialize_links_graph(list(by_id.values()))
        await graph_store.replace_named_graph(_links_graph_iri(), turtle)
        return cand

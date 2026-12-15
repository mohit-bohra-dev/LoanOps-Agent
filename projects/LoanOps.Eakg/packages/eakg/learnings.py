"""Conversation-to-Knowledge learnings domain module (ADR-040).

Persists developer learnings in a dedicated GraphStore named graph
(``named_graph_iri("learnings")``) isolated from ``past-experience``,
validates evidence deterministically, scrubs secrets/PII, enforces
idempotency and duplicate detection, and exposes read-only search.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from packages.common.providers.chat import ChatProvider
from packages.common.providers.graph_store import AbstractGraphStore, named_graph_iri
from packages.common.providers.issue_tracker import AbstractIssueTrackerProvider
from packages.common.providers.pii import PiiProvider
from packages.common.providers.scm import AbstractScmProvider
from packages.eakg.artifact_store import AbstractEakgArtifactStore
from packages.eakg.past_experience import (
    DEFAULT_EAKG_CAPABILITIES,
    PAST_NS,
    CapabilityRef,
    PastExperienceResult,
    PrecedentMatch,
    _binding_val,
    _cap_ref_from_iri,
    _jaccard,
    _match_query_capabilities,
    _merge_capabilities,
    _recency_decay,
    _slug,
    _sparql_literal,
    _tokenize,
    _what_differs,
    match_files_to_capabilities,
    verify_quoted_span,
)
from pydantic import BaseModel, Field

LOANOPS_NS = "https://loanops.local/ontology/"
LEARNINGS_GRAPH_NAME = "learnings"
LEARNINGS_PROPOSAL_REPO = "learnings"
_ABSTAIN_THRESHOLD = 0.20

LearningKind = Literal["general", "fix", "decision"]
ReviewState = Literal["pending_review", "approved", "rejected"]
EvidenceKind = Literal[
    "transcript_quote",
    "code",
    "git_diff",
    "git_commit",
    "test_run",
    "jira",
    "gitlab",
]
ExternalLinkKind = Literal["jira", "merge_request", "commit", "doc", "adr"]

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"\b(?:sk|ghp|gho|glpat|xoxb|xoxp)-[A-Za-z0-9_\-]{8,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (
        re.compile(
            r"(?im)^(\s*(?:[A-Z0-9_]*(?:PASSWORD|SECRET|TOKEN|API_KEY|PRIVATE_KEY)[A-Z0-9_]*)\s*[:=]\s*)(.+)$"
        ),
        r"\1[REDACTED]",
    ),
)


class ExternalLink(BaseModel):
    """Typed link to an external artifact used in a coding session."""

    kind: ExternalLinkKind
    key: str
    url: str = ""
    title: str = ""
    role: str = "referenced_in_session"


class LearningEvidence(BaseModel):
    """Evidence item supporting a learning claim."""

    kind: EvidenceKind
    ref: str = ""
    file_path: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    commit_sha: str | None = None
    quote: str | None = None
    digest: str | None = None
    verified: bool = False
    verification_note: str = ""
    hypothesis: bool = False


class LearningContext(BaseModel):
    """Session and repository metadata captured when the learning was authored."""

    session_id: str = ""
    repository_id: str = ""
    branch: str = ""
    commit_sha: str = ""
    captured_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    submitted_by: str = ""
    transcript_available: bool = False
    references: list[ExternalLink] = Field(default_factory=list)


class LearningSubmissionPayload(BaseModel):
    """Developer-confirmed payload submitted to create a learning proposal."""

    kind: LearningKind = "general"
    title: str
    problem: str = ""
    investigation: str = ""
    root_cause: str = ""
    solution: str = ""
    decisions: list[str] = Field(default_factory=list)
    failed_approaches: list[str] = Field(default_factory=list)
    reusable_learnings: list[str] = Field(default_factory=list)
    prevention_rule: str = ""
    evidence: list[LearningEvidence] = Field(default_factory=list)
    unverified_claims: list[str] = Field(default_factory=list)
    context: LearningContext = Field(default_factory=LearningContext)
    source_excerpts: dict[str, str] = Field(default_factory=dict)
    capability_ids: list[str] = Field(default_factory=list)
    developer_confirmed: bool = False
    idempotency_key: str | None = None


class PotentialDuplicate(BaseModel):
    """Potential duplicate learning or past-experience precedent."""

    id: str
    entry_type: Literal["learning", "issue", "merge_request"]
    title: str
    review_state: str
    similarity: float


class LearningRecord(BaseModel):
    """Persisted learning record with governance and verification metadata."""

    learning_id: str
    kind: LearningKind
    title: str
    problem: str = ""
    investigation: str = ""
    root_cause: str = ""
    solution: str = ""
    decisions: list[str] = Field(default_factory=list)
    failed_approaches: list[str] = Field(default_factory=list)
    reusable_learnings: list[str] = Field(default_factory=list)
    prevention_rule: str = ""
    evidence: list[LearningEvidence] = Field(default_factory=list)
    unverified_claims: list[str] = Field(default_factory=list)
    evidence_status: Literal["verified", "partial", "unverified"] = "unverified"
    context: LearningContext = Field(default_factory=LearningContext)
    capability_ids: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    review_state: ReviewState = "pending_review"
    idempotency_key: str = ""
    deduplicated: bool = False
    potential_duplicates: list[PotentialDuplicate] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    review_note: str | None = None


class LearningSearchHit(BaseModel):
    """Ranked learning returned by ``search_learnings``."""

    learning_id: str
    kind: LearningKind
    title: str
    problem: str
    root_cause: str
    solution: str
    prevention_rule: str
    review_state: ReviewState
    evidence_status: str
    confidence: float
    what_differs: str
    repository_id: str
    submitted_by: str
    created_at: str
    evidence: list[LearningEvidence] = Field(default_factory=list)
    references: list[ExternalLink] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)


class LearningSearchResult(BaseModel):
    """Top-level response for ``search_learnings``."""

    abstained: bool
    reason: str | None = None
    matched_capabilities: list[str] = Field(default_factory=list)
    results: list[LearningSearchHit] = Field(default_factory=list)


def redact_secrets(text: str) -> str:
    """Deterministically redact secret/token patterns before persistence."""
    cleaned = text
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


async def scrub_text(text: str, pii_provider: PiiProvider | None = None) -> str:
    """Redact secrets and optionally scrub PII via ``PiiProvider``."""
    if not text:
        return ""
    cleaned = redact_secrets(text)
    if pii_provider is not None:
        res = await pii_provider.anonymise(cleaned)
        cleaned = res.anonymised
    return cleaned


async def scrub_payload(
    payload: LearningSubmissionPayload,
    pii_provider: PiiProvider | None = None,
) -> LearningSubmissionPayload:
    """Return a copy of ``payload`` with all text fields scrubbed of secrets/PII."""
    cleaned_evidence: list[LearningEvidence] = []
    for ev in payload.evidence:
        cleaned_evidence.append(
            ev.model_copy(
                update={
                    "quote": await scrub_text(ev.quote, pii_provider) if ev.quote else None,
                    "verification_note": redact_secrets(ev.verification_note),
                }
            )
        )
    cleaned_excerpts: dict[str, str] = {}
    for k, v in payload.source_excerpts.items():
        cleaned_excerpts[k] = await scrub_text(v, pii_provider)

    return payload.model_copy(
        update={
            "title": await scrub_text(payload.title, pii_provider),
            "problem": await scrub_text(payload.problem, pii_provider),
            "investigation": await scrub_text(payload.investigation, pii_provider),
            "root_cause": await scrub_text(payload.root_cause, pii_provider),
            "solution": await scrub_text(payload.solution, pii_provider),
            "decisions": [await scrub_text(d, pii_provider) for d in payload.decisions],
            "failed_approaches": [
                await scrub_text(f, pii_provider) for f in payload.failed_approaches
            ],
            "reusable_learnings": [
                await scrub_text(r, pii_provider) for r in payload.reusable_learnings
            ],
            "prevention_rule": await scrub_text(payload.prevention_rule, pii_provider),
            "unverified_claims": [
                await scrub_text(u, pii_provider) for u in payload.unverified_claims
            ],
            "evidence": cleaned_evidence,
            "source_excerpts": cleaned_excerpts,
        }
    )


def compute_idempotency_key(payload: LearningSubmissionPayload) -> str:
    """Compute canonical sha256 idempotency key when client omits ``Idempotency-Key``."""
    if payload.idempotency_key and payload.idempotency_key.strip():
        return payload.idempotency_key.strip()
    norm_title = re.sub(r"\s+", " ", payload.title.strip().lower())
    raw = json.dumps(
        [
            payload.kind,
            payload.context.repository_id.strip().lower(),
            norm_title,
            payload.problem.strip(),
            payload.root_cause.strip(),
            payload.solution.strip(),
        ],
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


async def validate_evidence(
    evidence: Sequence[LearningEvidence],
    *,
    source_excerpts: dict[str, str],
    workspace_root: Path | None = None,
    scm_provider: AbstractScmProvider | None = None,
    issue_tracker: AbstractIssueTrackerProvider | None = None,
) -> tuple[list[LearningEvidence], list[str], Literal["verified", "partial", "unverified"]]:
    """Deterministically verify evidence items; never treat LLM prose as verified."""
    validated: list[LearningEvidence] = []
    unverified_notes: list[str] = []
    verified_count = 0

    for item in evidence:
        ev = item.model_copy()
        if ev.kind == "transcript_quote":
            quote = (ev.quote or "").strip()
            if verify_quoted_span(ev.ref, quote, source_excerpts):
                ev.verified = True
                ev.hypothesis = False
                ev.verification_note = "verified verbatim quote in source_excerpts"
                verified_count += 1
            else:
                ev.verified = False
                ev.hypothesis = True
                ev.verification_note = "quote not found verbatim in source_excerpts"
                if quote:
                    unverified_notes.append(f"Unverified quote ({ev.ref}): {quote}")
        elif ev.kind in ("code", "git_diff", "git_commit", "test_run"):
            has_code_loc = bool(ev.file_path and (ev.line_start is not None or ev.digest))
            has_commit = bool(ev.commit_sha and len(ev.commit_sha.strip()) >= 7)
            has_test_digest = ev.kind == "test_run" and bool(ev.digest or ev.ref)
            if ev.file_path and workspace_root is not None:
                candidate_path = (workspace_root / ev.file_path).resolve()
                if candidate_path.exists():
                    ev.verified = True
                    ev.hypothesis = False
                    ev.verification_note = "verified workspace file path"
                    verified_count += 1
                else:
                    ev.verified = False
                    ev.hypothesis = True
                    ev.verification_note = f"file_path not found: {ev.file_path}"
                    unverified_notes.append(f"Missing file reference: {ev.file_path}")
            elif has_code_loc or has_commit or has_test_digest:
                ev.verified = True
                ev.hypothesis = False
                ev.verification_note = f"verified {ev.kind} structural evidence"
                verified_count += 1
            else:
                ev.verified = False
                ev.hypothesis = True
                ev.verification_note = f"insufficient {ev.kind} structural metadata"
                unverified_notes.append(f"Unverified {ev.kind}: {ev.ref or 'missing ref'}")
        elif ev.kind == "jira":
            if issue_tracker is not None and ev.ref:
                try:
                    found = await issue_tracker.get_issue(ev.ref)
                    if found is not None:
                        ev.verified = True
                        ev.hypothesis = False
                        ev.verification_note = f"verified Jira issue {found.key}"
                        verified_count += 1
                    else:
                        ev.verified = False
                        ev.hypothesis = True
                        ev.verification_note = f"Jira issue {ev.ref} not found"
                except Exception as exc:  # noqa: BLE001 — non-fatal offline fallback
                    ev.verified = False
                    ev.hypothesis = True
                    ev.verification_note = f"Jira verification unavailable: {exc}"
            else:
                ev.verified = False
                ev.hypothesis = True
                ev.verification_note = "Jira provider unconfigured"
        elif ev.kind == "gitlab":
            if scm_provider is not None and ev.ref:
                try:
                    mr = await scm_provider.get_merge_request(ev.ref)
                    if mr is not None:
                        ev.verified = True
                        ev.hypothesis = False
                        ev.verification_note = f"verified MR {mr.id}"
                        verified_count += 1
                    else:
                        ev.verified = False
                        ev.hypothesis = True
                        ev.verification_note = f"MR {ev.ref} not found"
                except Exception as exc:  # noqa: BLE001 — non-fatal offline fallback
                    ev.verified = False
                    ev.hypothesis = True
                    ev.verification_note = f"SCM verification unavailable: {exc}"
            else:
                ev.verified = False
                ev.hypothesis = True
                ev.verification_note = "SCM provider unconfigured"
        validated.append(ev)

    status: Literal["verified", "partial", "unverified"]
    if verified_count == 0:
        status = "unverified"
    elif verified_count == len(validated) and not unverified_notes:
        status = "verified"
    else:
        status = "partial"
    return validated, unverified_notes, status


def match_learning_capabilities(
    payload: LearningSubmissionPayload,
    capabilities: tuple[CapabilityRef, ...] = DEFAULT_EAKG_CAPABILITIES,
) -> list[CapabilityRef]:
    """Match changed files and text to EAKG capabilities deterministically."""
    explicit = {c.strip() for c in payload.capability_ids if c.strip()}
    matched: dict[str, CapabilityRef] = {}
    for cap in capabilities:
        if cap.iri in explicit or cap.label in explicit:
            matched[cap.iri] = cap
    file_paths = [ev.file_path for ev in payload.evidence if ev.file_path]
    for cap in match_files_to_capabilities(
        file_paths or [payload.title, payload.problem, payload.solution],
        payload.context.repository_id or None,
        capabilities,
    ):
        matched[cap.iri] = cap
    return list(matched.values())


def build_citations(
    learning_id: str,
    payload: LearningSubmissionPayload,
    matched_caps: Sequence[CapabilityRef],
) -> list[str]:
    """Build deterministic ``learning:``, ``git:``, ``jira:``, ``gitlab:``, ``eakg:`` citations."""
    citations: list[str] = [f"learning:{learning_id}"]
    if payload.context.commit_sha:
        citations.append(f"git:{payload.context.commit_sha[:12]}")
    for ref in payload.context.references:
        if ref.kind == "jira" and ref.key:
            citations.append(f"jira:{ref.key}")
        elif ref.kind == "merge_request" and ref.key:
            citations.append(f"gitlab:{ref.key}")
        elif ref.kind == "commit" and ref.key:
            citations.append(f"git:{ref.key[:12]}")
    for ev in payload.evidence:
        if ev.verified and ev.file_path:
            loc = f":{ev.line_start}" if ev.line_start is not None else ""
            citations.append(f"git:{ev.file_path}{loc}")
        elif ev.kind == "jira" and ev.ref:
            citations.append(f"jira:{ev.ref}")
        elif ev.kind == "gitlab" and ev.ref:
            citations.append(f"gitlab:{ev.ref}")
    for cap in matched_caps:
        citations.append(f"eakg:{cap.label}")
    return list(dict.fromkeys(citations))


def _learning_iri(learning_id: str) -> str:
    return f"<{PAST_NS}learning/{_slug(learning_id)}>"


def learning_to_turtle_triples(
    record: LearningRecord,
    matched_caps: Sequence[CapabilityRef] = (),
) -> str:
    """Serialize a ``LearningRecord`` into Turtle triples (no @prefix headers)."""
    iri = _learning_iri(record.learning_id)
    lines: list[str] = [
        f"{iri} a <{PAST_NS}Learning> ;",
        f"  <{PAST_NS}learningId> {_sparql_literal(record.learning_id)} ;",
        f"  <{PAST_NS}kind> {_sparql_literal(record.kind)} ;",
        f"  <{PAST_NS}title> {_sparql_literal(record.title)} ;",
        f"  <{PAST_NS}problem> {_sparql_literal(record.problem)} ;",
        f"  <{PAST_NS}investigation> {_sparql_literal(record.investigation)} ;",
        f"  <{PAST_NS}rootCause> {_sparql_literal(record.root_cause)} ;",
        f"  <{PAST_NS}solution> {_sparql_literal(record.solution)} ;",
        f"  <{PAST_NS}preventionRule> {_sparql_literal(record.prevention_rule)} ;",
        f"  <{PAST_NS}reviewState> {_sparql_literal(record.review_state)} ;",
        f"  <{LOANOPS_NS}hasReviewStatus> {_sparql_literal(record.review_state)} ;",
        f"  <{PAST_NS}evidenceStatus> {_sparql_literal(record.evidence_status)} ;",
        f"  <{PAST_NS}repositoryId> {_sparql_literal(record.context.repository_id)} ;",
        f"  <{PAST_NS}branch> {_sparql_literal(record.context.branch)} ;",
        f"  <{PAST_NS}commitSha> {_sparql_literal(record.context.commit_sha)} ;",
        f"  <{PAST_NS}sessionId> {_sparql_literal(record.context.session_id)} ;",
        f"  <{PAST_NS}submittedBy> {_sparql_literal(record.context.submitted_by)} ;",
        f"  <{PAST_NS}createdAt> {_sparql_literal(record.created_at)} ;",
        f"  <{PAST_NS}idempotencyKey> {_sparql_literal(record.idempotency_key)} ;",
    ]
    for item in record.decisions:
        lines.append(f"  <{PAST_NS}decision> {_sparql_literal(item)} ;")
    for item in record.failed_approaches:
        lines.append(f"  <{PAST_NS}failedApproach> {_sparql_literal(item)} ;")
    for item in record.reusable_learnings:
        lines.append(f"  <{PAST_NS}reusableLearning> {_sparql_literal(item)} ;")
    for cite in record.citations:
        lines.append(f"  <{PAST_NS}citation> {_sparql_literal(cite)} ;")
    for cap in matched_caps:
        lines.append(f"  <{PAST_NS}affects> <{cap.iri}> ;")
        lines.append(f"  <{PAST_NS}appliesTo> <{cap.iri}> ;")
        lines.append(f"  <{PAST_NS}capabilityLabel> {_sparql_literal(cap.label)} ;")
    for cap_id in record.capability_ids:
        if cap_id.startswith("http"):
            lines.append(f"  <{PAST_NS}affects> <{cap_id}> ;")
    for ref in record.context.references:
        if ref.kind == "jira" and ref.key:
            lines.append(f"  <{PAST_NS}relatedIssue> <{PAST_NS}issue/{_slug(ref.key)}> ;")
            lines.append(f"  <{PAST_NS}issueKey> {_sparql_literal(ref.key)} ;")
        elif ref.kind == "merge_request" and ref.key:
            lines.append(f"  <{PAST_NS}relatedMr> <{PAST_NS}mr/{_slug(ref.key)}> ;")
            lines.append(f"  <{PAST_NS}mrId> {_sparql_literal(ref.key)} ;")
        if ref.url:
            lines.append(f"  <{PAST_NS}webUrl> {_sparql_literal(ref.url)} ;")
    lines.append(f"  <{PAST_NS}payloadJson> {_sparql_literal(record.model_dump_json())} .")
    return "\n".join(lines)


async def insert_learning_triples(
    graph_store: AbstractGraphStore,
    record: LearningRecord,
    matched_caps: Sequence[CapabilityRef] = (),
) -> None:
    """Insert learning triples into ``named_graph_iri("learnings")``."""
    graph_iri = named_graph_iri(LEARNINGS_GRAPH_NAME)
    triples = learning_to_turtle_triples(record, matched_caps)
    sparql = f"INSERT DATA {{ GRAPH <{graph_iri}> {{\n{triples}\n}} }}"
    await graph_store.update(sparql)


async def update_learning_review_state(
    graph_store: AbstractGraphStore,
    learning_id: str,
    review_state: ReviewState,
    *,
    reviewer: str = "",
) -> None:
    """Update ``past:reviewState`` and ``loanops:hasReviewStatus`` in GraphStore."""
    graph_iri = named_graph_iri(LEARNINGS_GRAPH_NAME)
    iri = _learning_iri(learning_id)
    reviewer_triple = (
        f"  {iri} <{LOANOPS_NS}reviewedBy> {_sparql_literal(reviewer)} ."
        if reviewer
        else ""
    )
    sparql = f"""
    DELETE {{
      GRAPH <{graph_iri}> {{
        {iri} <{PAST_NS}reviewState> ?oldState .
        {iri} <{LOANOPS_NS}hasReviewStatus> ?oldStatus .
      }}
    }}
    INSERT {{
      GRAPH <{graph_iri}> {{
        {iri} <{PAST_NS}reviewState> {_sparql_literal(review_state)} .
        {iri} <{LOANOPS_NS}hasReviewStatus> {_sparql_literal(review_state)} .
        {reviewer_triple}
      }}
    }}
    WHERE {{
      GRAPH <{graph_iri}> {{
        OPTIONAL {{ {iri} <{PAST_NS}reviewState> ?oldState . }}
        OPTIONAL {{ {iri} <{LOANOPS_NS}hasReviewStatus> ?oldStatus . }}
      }}
    }}
    """
    await graph_store.update(sparql)


_REVIEW_STATE_MAP: dict[str, ReviewState] = {
    "pending_review": "pending_review",
    "approved": "approved",
    "rejected": "rejected",
}
_KIND_MAP: dict[str, LearningKind] = {
    "general": "general",
    "fix": "fix",
    "decision": "decision",
}
_EVIDENCE_STATUS_MAP: dict[str, Literal["verified", "partial", "unverified"]] = {
    "verified": "verified",
    "partial": "partial",
    "unverified": "unverified",
}


async def _query_learnings_from_graph(
    graph_store: AbstractGraphStore,
) -> list[tuple[LearningRecord, set[str], set[str], dict[str, str]]]:
    """Fetch learning records and capability iris/labels from ``named_graph_iri("learnings")``."""
    graph_iri = named_graph_iri(LEARNINGS_GRAPH_NAME)
    sparql = f"""
    PREFIX past: <{PAST_NS}>
    SELECT ?learningId ?kind ?title ?problem ?rootCause ?solution ?preventionRule
           ?reviewState ?evidenceStatus ?repositoryId ?submittedBy ?createdAt
           ?payloadJson ?cap ?capLabel
    WHERE {{
      GRAPH <{graph_iri}> {{
        ?s a past:Learning ;
           past:learningId ?learningId ;
           past:title ?title ;
           past:reviewState ?reviewState .
        OPTIONAL {{ ?s past:kind ?kind . }}
        OPTIONAL {{ ?s past:problem ?problem . }}
        OPTIONAL {{ ?s past:rootCause ?rootCause . }}
        OPTIONAL {{ ?s past:solution ?solution . }}
        OPTIONAL {{ ?s past:preventionRule ?preventionRule . }}
        OPTIONAL {{ ?s past:evidenceStatus ?evidenceStatus . }}
        OPTIONAL {{ ?s past:repositoryId ?repositoryId . }}
        OPTIONAL {{ ?s past:submittedBy ?submittedBy . }}
        OPTIONAL {{ ?s past:createdAt ?createdAt . }}
        OPTIONAL {{ ?s past:payloadJson ?payloadJson . }}
        OPTIONAL {{ ?s past:affects ?cap . }}
        OPTIONAL {{ ?s past:capabilityLabel ?capLabel . }}
      }}
    }}
    """
    raw = await graph_store.query(sparql)
    bindings_raw = raw.get("results", {}).get("bindings", [])
    bindings = bindings_raw if isinstance(bindings_raw, list) else []

    grouped: dict[str, tuple[LearningRecord, set[str], set[str], dict[str, str]]] = {}
    for row in bindings:
        if not isinstance(row, dict):
            continue
        lid = _binding_val(row, "learningId")
        if not lid:
            continue
        if lid not in grouped:
            payload_json = _binding_val(row, "payloadJson")
            review_state_raw = _binding_val(row, "reviewState") or "pending_review"
            review_state: ReviewState = _REVIEW_STATE_MAP.get(
                review_state_raw, "pending_review"
            )
            if payload_json:
                rec = LearningRecord.model_validate_json(payload_json)
                rec = rec.model_copy(update={"review_state": review_state})
            else:
                kind_raw = _binding_val(row, "kind") or "general"
                kind: LearningKind = _KIND_MAP.get(kind_raw, "general")
                ev_raw = _binding_val(row, "evidenceStatus") or "unverified"
                ev_status: Literal["verified", "partial", "unverified"] = (
                    _EVIDENCE_STATUS_MAP.get(ev_raw, "unverified")
                )
                rec = LearningRecord(
                    learning_id=lid,
                    kind=kind,
                    title=_binding_val(row, "title") or "",
                    problem=_binding_val(row, "problem") or "",
                    root_cause=_binding_val(row, "rootCause") or "",
                    solution=_binding_val(row, "solution") or "",
                    prevention_rule=_binding_val(row, "preventionRule") or "",
                    review_state=review_state,
                    evidence_status=ev_status,
                    created_at=_binding_val(row, "createdAt") or "",
                    context=LearningContext(
                        repository_id=_binding_val(row, "repositoryId") or "",
                        submitted_by=_binding_val(row, "submittedBy") or "",
                    ),
                )
            grouped[lid] = (rec, set(), set(), {})
        rec, caps, cap_labels, cap_iri_labels = grouped[lid]
        cap_iri = _binding_val(row, "cap")
        cap_label = _binding_val(row, "capLabel")
        if cap_iri:
            caps.add(cap_iri)
            if cap_label:
                cap_iri_labels[cap_iri] = cap_label
        if cap_label:
            cap_labels.add(cap_label)
    return list(grouped.values())


async def search_learnings(
    query: str,
    *,
    graph_store: AbstractGraphStore,
    kind: LearningKind | None = None,
    repository_id: str | None = None,
    capability_id: str | None = None,
    include_unapproved: bool = False,
    capabilities: tuple[CapabilityRef, ...] = DEFAULT_EAKG_CAPABILITIES,
    top_k: int = 5,
) -> LearningSearchResult:
    """Search ``named_graph_iri("learnings")``, returning approved items by default."""
    rows = await _query_learnings_from_graph(graph_store)
    graph_caps = tuple(
        {
            iri: _cap_ref_from_iri(iri, cap_iri_labels.get(iri))
            for _, caps, _, cap_iri_labels in rows
            for iri in caps
        }.values()
    )
    caps_for_match = _merge_capabilities(capabilities, graph_caps)
    matched_caps = _match_query_capabilities(query, capability_id, caps_for_match)
    matched_cap_iris = {c.iri for c in matched_caps}
    matched_cap_labels = [f"eakg:{c.label}" for c in matched_caps]
    q_tokens = _tokenize(query)

    scored: list[tuple[float, LearningSearchHit]] = []
    for rec, caps, cap_labels, _ in rows:
        if not include_unapproved and rec.review_state != "approved":
            continue
        if kind is not None and rec.kind != kind:
            continue
        if repository_id and rec.context.repository_id != repository_id:
            continue

        cap_hit = bool(caps & matched_cap_iris)
        cap_score = 1.0 if cap_hit else 0.0
        cand_text = " ".join(
            [
                rec.title,
                rec.problem,
                rec.root_cause,
                rec.solution,
                rec.prevention_rule,
                " ".join(rec.reusable_learnings),
                " ".join(sorted(cap_labels)),
            ]
        )
        cand_tokens = _tokenize(cand_text)
        overlap = _jaccard(q_tokens, cand_tokens) if q_tokens else (1.0 if cap_hit else 0.3)

        if q_tokens and cap_score == 0.0 and overlap < 0.15:
            continue
        total = 0.45 * cap_score + 0.40 * overlap + 0.15 * _recency_decay(rec.created_at)
        if q_tokens and total < _ABSTAIN_THRESHOLD:
            continue

        citations = list(rec.citations) or [f"learning:{rec.learning_id}"]
        for lbl in sorted(cap_labels):
            c = f"eakg:{lbl}"
            if c not in citations:
                citations.append(c)

        hit = LearningSearchHit(
            learning_id=rec.learning_id,
            kind=rec.kind,
            title=rec.title,
            problem=rec.problem,
            root_cause=rec.root_cause,
            solution=rec.solution,
            prevention_rule=rec.prevention_rule,
            review_state=rec.review_state,
            evidence_status=rec.evidence_status,
            confidence=min(0.99, round(total, 3)),
            what_differs=_what_differs(q_tokens, cand_tokens, rec.context.repository_id or None),
            repository_id=rec.context.repository_id,
            submitted_by=rec.context.submitted_by,
            created_at=rec.created_at,
            evidence=list(rec.evidence),
            references=list(rec.context.references),
            citations=citations,
        )
        scored.append((total, hit))

    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored:
        return LearningSearchResult(
            abstained=True,
            reason="No approved learnings matched the query and capability threshold.",
            matched_capabilities=matched_cap_labels,
            results=[],
        )
    return LearningSearchResult(
        abstained=False,
        reason=None,
        matched_capabilities=matched_cap_labels,
        results=[h for _, h in scored[:top_k]],
    )


async def find_approved_fix_precedents(
    query: str,
    *,
    graph_store: AbstractGraphStore,
    capability_id: str | None = None,
    capabilities: tuple[CapabilityRef, ...] = DEFAULT_EAKG_CAPABILITIES,
    top_k: int = 5,
) -> list[tuple[float, PrecedentMatch]]:
    """Format approved ``fix`` learnings as ``PrecedentMatch`` for ``find_similar_issues``."""
    res = await search_learnings(
        query,
        graph_store=graph_store,
        kind="fix",
        capability_id=capability_id,
        include_unapproved=False,
        capabilities=capabilities,
        top_k=top_k,
    )
    if res.abstained:
        return []
    out: list[tuple[float, PrecedentMatch]] = []
    for hit in res.results:
        mrs = tuple(
            {"id": ref.key, "title": ref.title, "url": ref.url}
            for ref in hit.references
            if ref.kind == "merge_request"
        )
        match = PrecedentMatch(
            issue_key=hit.learning_id,
            summary=hit.title,
            confidence=hit.confidence,
            what_differs=hit.what_differs,
            environment=hit.repository_id or None,
            resolved_at=hit.created_at or None,
            merge_requests=mrs,
            mr_status="linked" if mrs else "no_linked_mr",
            root_cause={"summary": hit.root_cause, "review_state": "approved"}
            if hit.root_cause
            else None,
            learning={
                "lesson": hit.solution,
                "prevention_rule": hit.prevention_rule,
                "review_state": "approved",
            },
            citations=tuple(hit.citations),
            status="approved",
            entry_type="learning",
        )
        out.append((hit.confidence, match))
    return out


async def find_potential_duplicates(
    payload: LearningSubmissionPayload,
    *,
    graph_store: AbstractGraphStore,
    past_experience_fn: PastExperienceResult | None = None,
    threshold: float = 0.35,
) -> list[PotentialDuplicate]:
    """Check existing learnings (approved + pending) and optional past-experience results."""
    query_tokens = _tokenize(
        f"{payload.title} {payload.problem} {payload.root_cause} {payload.solution}"
    )
    if not query_tokens:
        return []

    dupes: list[PotentialDuplicate] = []
    rows = await _query_learnings_from_graph(graph_store)
    for rec, _, _, _ in rows:
        if rec.review_state == "rejected":
            continue
        cand_tokens = _tokenize(f"{rec.title} {rec.problem} {rec.root_cause} {rec.solution}")
        sim = _jaccard(query_tokens, cand_tokens)
        if sim >= threshold:
            dupes.append(
                PotentialDuplicate(
                    id=rec.learning_id,
                    entry_type="learning",
                    title=rec.title,
                    review_state=rec.review_state,
                    similarity=round(sim, 3),
                )
            )
    if past_experience_fn is not None and not past_experience_fn.abstained:
        for m in past_experience_fn.results:
            cand_tokens = _tokenize(f"{m.summary} {m.root_cause or ''}")
            sim = _jaccard(query_tokens, cand_tokens)
            if sim >= threshold:
                dupes.append(
                    PotentialDuplicate(
                        id=m.issue_key,
                        entry_type="issue" if m.entry_type == "issue" else "merge_request",
                        title=m.summary,
                        review_state=m.status,
                        similarity=round(sim, 3),
                    )
                )
    dupes.sort(key=lambda d: d.similarity, reverse=True)
    return dupes[:5]


async def extract_learning_from_context(
    payload: LearningSubmissionPayload,
    *,
    graph_store: AbstractGraphStore,
    chat_provider: ChatProvider | None = None,
    pii_provider: PiiProvider | None = None,
    workspace_root: Path | None = None,
    scm_provider: AbstractScmProvider | None = None,
    issue_tracker: AbstractIssueTrackerProvider | None = None,
) -> tuple[
    LearningSubmissionPayload,
    list[PotentialDuplicate],
    Literal["verified", "partial", "unverified"],
]:
    """Extract/normalize a candidate learning from sanitized context without persisting."""
    scrubbed = await scrub_payload(payload, pii_provider)

    if chat_provider is not None and scrubbed.source_excerpts:
        prompt = (
            "Extract a structured engineering learning from the provided context.\n"
            "Return JSON with optional keys: title, problem, investigation, root_cause, "
            "solution, decisions (list), failed_approaches (list), reusable_learnings (list), "
            "prevention_rule, unverified_claims (list).\n"
            "CRITICAL: Do NOT invent quotes or commit SHAs. Any summary not directly tied "
            "to a file/commit/quote belongs in unverified_claims.\n\n"
            f"Draft title: {scrubbed.title}\n"
            f"Excerpts JSON:\n{json.dumps(scrubbed.source_excerpts, indent=2)}"
        )
        try:
            resp = await chat_provider.complete(prompt, json_mode=True, temperature=0.1)
            parsed = json.loads(resp.content)
            if isinstance(parsed, dict):
                scrubbed = scrubbed.model_copy(
                    update={
                        "title": str(parsed.get("title") or scrubbed.title),
                        "problem": str(parsed.get("problem") or scrubbed.problem),
                        "investigation": str(
                            parsed.get("investigation") or scrubbed.investigation
                        ),
                        "root_cause": str(parsed.get("root_cause") or scrubbed.root_cause),
                        "solution": str(parsed.get("solution") or scrubbed.solution),
                        "prevention_rule": str(
                            parsed.get("prevention_rule") or scrubbed.prevention_rule
                        ),
                    }
                )
        except (json.JSONDecodeError, ValueError):
            pass

    validated_ev, unverified_notes, ev_status = await validate_evidence(
        scrubbed.evidence,
        source_excerpts=scrubbed.source_excerpts,
        workspace_root=workspace_root,
        scm_provider=scm_provider,
        issue_tracker=issue_tracker,
    )
    merged_unverified = list(dict.fromkeys([*scrubbed.unverified_claims, *unverified_notes]))
    scrubbed = scrubbed.model_copy(
        update={"evidence": validated_ev, "unverified_claims": merged_unverified}
    )
    dupes = await find_potential_duplicates(scrubbed, graph_store=graph_store)
    return scrubbed, dupes, ev_status


async def submit_learning(
    payload: LearningSubmissionPayload,
    *,
    artifact_store: AbstractEakgArtifactStore,
    graph_store: AbstractGraphStore,
    pii_provider: PiiProvider | None = None,
    workspace_root: Path | None = None,
    scm_provider: AbstractScmProvider | None = None,
    issue_tracker: AbstractIssueTrackerProvider | None = None,
) -> LearningRecord:
    """Validate, scrub, deduplicate, and persist a developer-confirmed learning."""
    if not payload.developer_confirmed:
        raise ValueError("developer_confirmed must be True before submitting a learning")

    scrubbed = await scrub_payload(payload, pii_provider)
    idem_key = compute_idempotency_key(scrubbed)
    kv_idem_key = f"learning.idem.{idem_key}"

    existing_id = artifact_store.get_kv(kv_idem_key)
    if isinstance(existing_id, dict) and isinstance(existing_id.get("learning_id"), str):
        stored = artifact_store.get_kv(f"learning.record.{existing_id['learning_id']}")
        if isinstance(stored, dict):
            rec = LearningRecord.model_validate(stored)
            return rec.model_copy(update={"deduplicated": True})

    validated_ev, unverified_notes, ev_status = await validate_evidence(
        scrubbed.evidence,
        source_excerpts=scrubbed.source_excerpts,
        workspace_root=workspace_root,
        scm_provider=scm_provider,
        issue_tracker=issue_tracker,
    )
    merged_unverified = list(dict.fromkeys([*scrubbed.unverified_claims, *unverified_notes]))
    scrubbed = scrubbed.model_copy(
        update={"evidence": validated_ev, "unverified_claims": merged_unverified}
    )

    matched_caps = match_learning_capabilities(scrubbed)
    learning_id = f"lrn-{uuid4().hex[:12]}"
    citations = build_citations(learning_id, scrubbed, matched_caps)
    dupes = await find_potential_duplicates(scrubbed, graph_store=graph_store)
    now = datetime.now(UTC).isoformat()

    record = LearningRecord(
        learning_id=learning_id,
        kind=scrubbed.kind,
        title=scrubbed.title,
        problem=scrubbed.problem,
        investigation=scrubbed.investigation,
        root_cause=scrubbed.root_cause,
        solution=scrubbed.solution,
        decisions=scrubbed.decisions,
        failed_approaches=scrubbed.failed_approaches,
        reusable_learnings=scrubbed.reusable_learnings,
        prevention_rule=scrubbed.prevention_rule,
        evidence=validated_ev,
        unverified_claims=merged_unverified,
        evidence_status=ev_status,
        context=scrubbed.context,
        capability_ids=[c.iri for c in matched_caps],
        citations=citations,
        review_state="pending_review",
        idempotency_key=idem_key,
        deduplicated=False,
        potential_duplicates=dupes,
        created_at=now,
        updated_at=now,
    )

    # Proposal payload must remain pending_review (assert_proposal_writable).
    proposal_row = {
        "id": learning_id,
        "candidate_id": learning_id,
        "domain": LEARNINGS_PROPOSAL_REPO,
        "status": "pending_review",
        "proposed_by": scrubbed.context.submitted_by or "developer",
        "kind": scrubbed.kind,
        "title": scrubbed.title,
        "created_at": now,
    }
    artifact_store.append_proposal(LEARNINGS_PROPOSAL_REPO, proposal_row)
    artifact_store.put_kv(kv_idem_key, {"learning_id": learning_id, "created_at": now})
    artifact_store.put_kv(f"learning.record.{learning_id}", record.model_dump(mode="json"))

    index_raw = artifact_store.get_kv("learning.index")
    index_ids: list[str] = (
        list(index_raw.get("ids", []))
        if isinstance(index_raw, dict) and isinstance(index_raw.get("ids"), list)
        else []
    )
    if learning_id not in index_ids:
        index_ids.append(learning_id)
    artifact_store.put_kv("learning.index", {"ids": index_ids})

    await insert_learning_triples(graph_store, record, matched_caps)
    return record


def get_learning_record(
    learning_id: str,
    *,
    artifact_store: AbstractEakgArtifactStore,
) -> LearningRecord | None:
    """Load one learning record from ``eakg_kv``."""
    raw = artifact_store.get_kv(f"learning.record.{learning_id}")
    if not isinstance(raw, dict):
        return None
    return LearningRecord.model_validate(raw)


def list_learning_records(
    *,
    artifact_store: AbstractEakgArtifactStore,
    status: ReviewState | None = None,
    kind: LearningKind | None = None,
    repository_id: str | None = None,
) -> list[LearningRecord]:
    """List persisted learning records with optional filters."""
    index_raw = artifact_store.get_kv("learning.index")
    ids: list[str] = (
        list(index_raw.get("ids", []))
        if isinstance(index_raw, dict) and isinstance(index_raw.get("ids"), list)
        else []
    )
    out: list[LearningRecord] = []
    for lid in reversed(ids):
        rec = get_learning_record(str(lid), artifact_store=artifact_store)
        if rec is None:
            continue
        if status is not None and rec.review_state != status:
            continue
        if kind is not None and rec.kind != kind:
            continue
        if repository_id and rec.context.repository_id != repository_id:
            continue
        out.append(rec)
    return out

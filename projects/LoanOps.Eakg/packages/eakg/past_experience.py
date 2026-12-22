"""Past-experience issue analysis: GraphStore ingestion, quoted-source extraction, and query."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from packages.common.providers.chat import ChatProvider
from packages.common.providers.graph_store import AbstractGraphStore, named_graph_iri
from packages.common.providers.issue_tracker import (
    RESOLVED_STATUSES,
    AbstractIssueTrackerProvider,
    IssueRecord,
)
from packages.common.providers.scm import AbstractScmProvider, MergeRequestRecord
from packages.eakg.link_discovery import (
    CONFIRMED_STATUSES,
    PAST_LINKS_GRAPH_NAME,
    LinkCandidate,
    LinkDiscoveryService,
    mr_iri_slug,
    split_mr_id,
    upsert_links,
)

PAST_NS = "https://loanops.local/ontology/past#"
EAKG_CAP_NS = "https://loanops.local/ontology/capability/"
PAST_GRAPH_NAME = "past-experience"

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
        "in", "is", "it", "of", "on", "or", "the", "to", "was", "when",
        "with", "after", "before", "into", "via", "not", "no",
    }
)
_MIN_SPAN_LEN = 8
_ABSTAIN_THRESHOLD = 0.20


@dataclass(frozen=True)
class CapabilityRef:
    """Minimal EAKG capability descriptor used for deterministic file/query matching."""

    iri: str
    label: str
    app: str
    keywords: tuple[str, ...] = ()


DEFAULT_EAKG_CAPABILITIES: tuple[CapabilityRef, ...] = (
    CapabilityRef(
        iri=f"{EAKG_CAP_NS}escrow/annual-analysis",
        label="escrow/annual-analysis",
        app="escrow",
        keywords=("escrow", "annual", "analysis", "configcontroller", "shortage", "cushion", "mirhsexception"),
    ),
    CapabilityRef(
        iri=f"{EAKG_CAP_NS}escrow/secrets-cache",
        label="escrow/secrets-cache",
        app="escrow",
        keywords=("secretsmanager", "clearcache", "escrow"),
    ),
    CapabilityRef(
        iri=f"{EAKG_CAP_NS}fees/bulk-fee",
        label="fees/bulk-fee",
        app="fees",
        keywords=("bulkfee", "bulkclearfeesandadvances", "waiver", "fee", "fees"),
    ),
    CapabilityRef(
        iri=f"{EAKG_CAP_NS}fees/workflow",
        label="fees/workflow",
        app="fees",
        keywords=("feeworkflow", "applypendingworkflowchanges", "workflow"),
    ),
    CapabilityRef(
        iri=f"{EAKG_CAP_NS}fees/authorization",
        label="fees/authorization",
        app="fees",
        keywords=("authorizationcontroller", "roles", "scope"),
    ),
)


@dataclass(frozen=True)
class ExtractedRootCause:
    """Grounded RootCause node verified by a verbatim source span."""

    summary: str
    category: str
    source_ref: str
    source_span: str
    review_state: str = "auto"


@dataclass(frozen=True)
class ExtractedLearning:
    """Grounded Learning node derived from a RootCause and verified by a verbatim span."""

    lesson: str
    prevention_rule: str
    source_ref: str
    source_span: str
    review_state: str = "auto"


@dataclass(frozen=True)
class PrecedentMatch:
    """Single ranked past-experience precedent returned by find_similar_issues."""

    issue_key: str
    summary: str
    confidence: float
    what_differs: str
    environment: str | None
    resolved_at: str | None
    merge_requests: tuple[dict[str, Any], ...]
    mr_status: str
    root_cause: dict[str, Any] | None
    learning: dict[str, Any] | None
    citations: tuple[str, ...]
    status: str = "resolved"
    entry_type: str = "issue"


@dataclass(frozen=True)
class PastExperienceResult:
    """Top-level response for find_similar_issues."""

    abstained: bool
    reason: str | None
    matched_capabilities: tuple[str, ...]
    results: tuple[PrecedentMatch, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "abstained": self.abstained,
            "reason": self.reason,
            "matched_capabilities": list(self.matched_capabilities),
            "results": [
                {
                    "issue_key": m.issue_key,
                    "entry_type": m.entry_type,
                    "status": m.status,
                    "summary": m.summary,
                    "confidence": round(m.confidence, 3),
                    "what_differs": m.what_differs,
                    "environment": m.environment,
                    "resolved_at": m.resolved_at,
                    "merge_requests": list(m.merge_requests),
                    "mr_status": m.mr_status,
                    "root_cause": m.root_cause,
                    "learning": m.learning,
                    "citations": list(m.citations),
                }
                for m in self.results
            ],
        }


def _tokenize(text: str) -> set[str]:
    return {
        t
        for t in _TOKEN_RE.findall(text.lower())
        if len(t) > 1 and t not in _STOPWORDS
    }


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _ttl_escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _sparql_literal(value: str) -> str:
    return f'"{_ttl_escape(value)}"'


def _slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip("-") or "item"


def _mr_iri(mr: MergeRequestRecord) -> str:
    pid, iid = split_mr_id(mr.composite_id, mr.project_id)
    if mr.iid:
        iid = mr.iid
    return f"<{PAST_NS}mr/{mr_iri_slug(pid, iid)}>"


def build_source_map(issue: IssueRecord, mrs: list[MergeRequestRecord]) -> dict[str, str]:
    """Map canonical sourceRef strings to exact source text for quote verification."""
    sources: dict[str, str] = {
        f"jira:{issue.key}#description": issue.description,
    }
    for comment in issue.comments:
        sources[f"jira:{issue.key}#{comment.id}"] = comment.body
    for mr in mrs:
        cid = mr.composite_id
        sources[f"gitlab:{cid}#description"] = mr.description
        for note in mr.notes:
            sources[f"gitlab:{cid}#{note.id}"] = note.body
        if cid != mr.id:
            sources[f"gitlab:{mr.id}#description"] = mr.description
            for note in mr.notes:
                sources[f"gitlab:{mr.id}#{note.id}"] = note.body
    return sources


def verify_quoted_span(
    source_ref: str,
    source_span: str,
    sources: dict[str, str],
) -> bool:
    """Return True iff ``source_span`` (>= 8 chars) appears verbatim in ``sources[source_ref]``."""
    span = source_span.strip()
    if not source_ref or len(span) < _MIN_SPAN_LEN:
        return False
    raw = sources.get(source_ref)
    if raw is None:
        return False
    return span in raw


def _validate_review_state(raw: str | None) -> str:
    if raw and raw.strip().lower() == "reviewed":
        return "reviewed"
    return "auto"


async def extract_root_cause_and_learning(
    issue: IssueRecord,
    mrs: list[MergeRequestRecord],
    chat_provider: ChatProvider | None = None,
) -> tuple[ExtractedRootCause | None, ExtractedLearning | None]:
    """Extract RootCause and Learning nodes, enforcing the verbatim quoted-source gate."""
    sources = build_source_map(issue, mrs)

    rc_data: dict[str, Any] | None = dict(issue.root_cause_seed) if issue.root_cause_seed else None
    learn_data: dict[str, Any] | None = dict(issue.learning_seed) if issue.learning_seed else None

    if rc_data is None and chat_provider is not None:
        prompt = (
            "Extract a root cause and prevention learning from the following issue and merge request texts.\n"
            "Return JSON with keys `root_cause` (summary, category, sourceRef, sourceSpan) and "
            "`learning` (lesson, preventionRule, sourceRef, sourceSpan), or null if not explicitly stated.\n"
            "CRITICAL: `sourceSpan` MUST be an exact verbatim substring of the text at `sourceRef`.\n\n"
            f"Sources JSON:\n{json.dumps(sources, indent=2)}"
        )
        resp = await chat_provider.complete(
            prompt,
            system="You are a strict citation-grounded extraction engine. Never paraphrase sourceSpan.",
            temperature=0.0,
            json_mode=True,
        )
        try:
            parsed = json.loads(resp.content)
            if isinstance(parsed, dict):
                if isinstance(parsed.get("root_cause"), dict):
                    rc_data = parsed["root_cause"]
                if isinstance(parsed.get("learning"), dict):
                    learn_data = parsed["learning"]
        except json.JSONDecodeError:
            return None, None

    if not rc_data:
        return None, None

    rc_ref = str(rc_data.get("sourceRef", ""))
    rc_span = str(rc_data.get("sourceSpan", ""))
    if not verify_quoted_span(rc_ref, rc_span, sources):
        # Ungrounded RootCause -> drop both RootCause and any derived Learning.
        return None, None

    root_cause = ExtractedRootCause(
        summary=str(rc_data.get("summary", "")).strip(),
        category=str(rc_data.get("category", "unknown")).strip() or "unknown",
        source_ref=rc_ref,
        source_span=rc_span.strip(),
        review_state=_validate_review_state(
            str(rc_data.get("reviewState")) if rc_data.get("reviewState") is not None else None
        ),
    )

    learning: ExtractedLearning | None = None
    if learn_data:
        l_ref = str(learn_data.get("sourceRef", ""))
        l_span = str(learn_data.get("sourceSpan", ""))
        if verify_quoted_span(l_ref, l_span, sources):
            learning = ExtractedLearning(
                lesson=str(learn_data.get("lesson", "")).strip(),
                prevention_rule=str(learn_data.get("preventionRule", "")).strip(),
                source_ref=l_ref,
                source_span=l_span.strip(),
                review_state=_validate_review_state(
                    str(learn_data.get("reviewState"))
                    if learn_data.get("reviewState") is not None
                    else None
                ),
            )

    return root_cause, learning


def match_files_to_capabilities(
    changed_files: tuple[str, ...] | list[str],
    app_hint: str | None,
    capabilities: tuple[CapabilityRef, ...] = DEFAULT_EAKG_CAPABILITIES,
) -> list[CapabilityRef]:
    """Deterministically map MR changed files (and app_hint) to EAKG capability IRIs."""
    hint = app_hint.strip().lower() if app_hint else ""
    known_apps = {c.app.lower() for c in capabilities}
    is_known_app = hint in known_apps
    search_parts = list(changed_files)
    if hint and not is_known_app:
        # app_hint is a feature/label, not an app name: search it as text.
        search_parts.append(hint)
    joined = " ".join(search_parts).lower()
    matched: list[CapabilityRef] = []
    for cap in capabilities:
        if is_known_app and cap.app.lower() != hint:
            continue
        if any(kw in joined for kw in cap.keywords):
            matched.append(cap)
    if not matched and is_known_app:
        for cap in capabilities:
            if cap.app.lower() == hint:
                matched.append(cap)
                break
    return matched


async def ingest_past_experience(
    issue_tracker: AbstractIssueTrackerProvider,
    scm: AbstractScmProvider,
    graph_store: AbstractGraphStore,
    *,
    chat_provider: ChatProvider | None = None,
    capabilities: tuple[CapabilityRef, ...] = DEFAULT_EAKG_CAPABILITIES,
    include_open: bool = False,
    include_unlinked_mrs: bool = False,
    issue_keys: Sequence[str] | None = None,
    jira_project_to_gitlab: dict[str, list[str]] | None = None,
    max_http_calls: int = 30,
    pii_provider: Any | None = None,
    discovery_service: LinkDiscoveryService | None = None,
) -> dict[str, int]:
    """Ingest issues, MRs, links (into ``past-experience-links``), and RootCause/Learning nodes.

    Two-graph write model (ADR-041):
    - ``past-experience`` holds Issue / MR / RootCause / Learning nodes (NO ``past:fixedBy``).
    - ``past-experience-links`` holds ``past:IssueMrLink`` nodes and confirmed ``past:fixedBy``
      edges via merge/upsert so batch re-ingest never wipes webhook or manual decisions.
    """
    if issue_keys is not None:
        requested = list(dict.fromkeys(str(k).strip() for k in issue_keys if str(k).strip()))
        resolved_by_key: dict[str, IssueRecord] = {}
        for key in requested:
            found = await issue_tracker.get_issue(key)
            if found is not None:
                resolved_by_key.setdefault(found.key.strip().upper(), found)
        issues = list(resolved_by_key.values())
    else:
        issues = (
            await issue_tracker.search_issues()
            if include_open
            else await issue_tracker.search_resolved_issues()
        )
    lines: list[str] = [
        f"@prefix past: <{PAST_NS}> .",
        f"@prefix cap: <{EAKG_CAP_NS}> .",
        "",
    ]

    lds = discovery_service or LinkDiscoveryService(
        issue_tracker,
        scm,
        graph_store=graph_store,
        jira_project_to_gitlab=jira_project_to_gitlab,
        max_http_calls=max_http_calls,
        pii_provider=pii_provider,
    )

    issue_count = 0
    mr_count = 0
    rc_count = 0
    learning_count = 0
    all_candidates: list[LinkCandidate] = []
    seen_mr_ids: set[str] = set()

    for issue in issues:
        if not include_open and issue.status.strip().lower() not in RESOLVED_STATUSES:
            continue
        issue_count += 1
        issue_iri = f"<{PAST_NS}issue/{_slug(issue.key)}>"
        lines.append(f"{issue_iri} a past:Issue ;")
        lines.append(f"  past:issueKey {_sparql_literal(issue.key)} ;")
        lines.append(f"  past:summary {_sparql_literal(issue.summary)} ;")
        lines.append(f"  past:description {_sparql_literal(issue.description)} ;")
        lines.append(f"  past:status {_sparql_literal(issue.status)} ;")
        if issue.environment:
            lines.append(f"  past:environment {_sparql_literal(issue.environment)} ;")
        if issue.resolved_at:
            lines.append(f"  past:resolvedAt {_sparql_literal(issue.resolved_at)} ;")

        candidates = await lds.discover_links_for_issue_record(issue, persist=False)
        all_candidates.extend(candidates)

        linked_mrs: list[MergeRequestRecord] = []
        seen_issue_mr: set[str] = set()
        for cand in candidates:
            if cand.verification_status not in CONFIRMED_STATUSES:
                continue
            mr = await scm.get_merge_request(cand.mr_id)
            if mr is None and cand.mr_iid:
                mr = await scm.get_merge_request(cand.mr_iid)
            if mr is None:
                continue
            if not include_open and mr.state.strip().lower() != "merged":
                continue
            cid = mr.composite_id
            if cid in seen_issue_mr:
                continue
            seen_issue_mr.add(cid)
            linked_mrs.append(mr)

        cap_iris: dict[str, CapabilityRef] = {}
        for mr in linked_mrs:
            cid = mr.composite_id
            if cid not in seen_mr_ids:
                mr_count += 1
                seen_mr_ids.add(cid)
            for cap in match_files_to_capabilities(mr.changed_files, issue.app_hint, capabilities):
                cap_iris[cap.iri] = cap

        if not cap_iris:
            for cap in match_files_to_capabilities(
                [issue.summary, issue.description], issue.app_hint, capabilities
            ):
                cap_iris[cap.iri] = cap

        for cap_iri, cap in cap_iris.items():
            lines.append(f"  past:affects <{cap_iri}> ;")
            lines.append(f"  past:capabilityLabel {_sparql_literal(cap.label)} ;")

        root_cause, learning = await extract_root_cause_and_learning(
            issue, linked_mrs, chat_provider=chat_provider
        )
        rc_iri = f"<{PAST_NS}rootCause/{_slug(issue.key)}>"
        if root_cause is not None:
            rc_count += 1
            lines.append(f"  past:causedBy {rc_iri} ;")

        lines[-1] = lines[-1].rstrip(" ;") + " ."
        lines.append("")

        for mr in linked_mrs:
            mr_iri = _mr_iri(mr)
            pid, iid = split_mr_id(mr.composite_id, mr.project_id)
            if mr.iid:
                iid = mr.iid
            lines.append(f"{mr_iri} a past:MergeRequest ;")
            lines.append(f"  past:mrId {_sparql_literal(mr.composite_id)} ;")
            if pid:
                lines.append(f"  past:projectId {_sparql_literal(pid)} ;")
            if iid:
                lines.append(f"  past:mrIid {_sparql_literal(iid)} ;")
            lines.append(f"  past:title {_sparql_literal(mr.title)} ;")
            lines.append(f"  past:state {_sparql_literal(mr.state)} ;")
            lines.append(f"  past:webUrl {_sparql_literal(mr.web_url)} ;")
            for fpath in mr.changed_files:
                lines.append(f"  past:changedFile {_sparql_literal(fpath)} ;")
            for cap_iri, cap in cap_iris.items():
                lines.append(f"  past:affects <{cap_iri}> ;")
                lines.append(f"  past:capabilityLabel {_sparql_literal(cap.label)} ;")
            lines[-1] = lines[-1].rstrip(" ;") + " ."
            lines.append("")

        if root_cause is not None:
            lines.append(f"{rc_iri} a past:RootCause ;")
            lines.append(f"  past:summary {_sparql_literal(root_cause.summary)} ;")
            lines.append(f"  past:category {_sparql_literal(root_cause.category)} ;")
            lines.append(f"  past:sourceRef {_sparql_literal(root_cause.source_ref)} ;")
            lines.append(f"  past:sourceSpan {_sparql_literal(root_cause.source_span)} ;")
            lines.append(f"  past:reviewState {_sparql_literal(root_cause.review_state)} .")
            lines.append("")

        if learning is not None and root_cause is not None:
            learning_count += 1
            learn_iri = f"<{PAST_NS}learning/{_slug(issue.key)}>"
            lines.append(f"{learn_iri} a past:Learning ;")
            lines.append(f"  past:lesson {_sparql_literal(learning.lesson)} ;")
            lines.append(f"  past:preventionRule {_sparql_literal(learning.prevention_rule)} ;")
            lines.append(f"  past:sourceRef {_sparql_literal(learning.source_ref)} ;")
            lines.append(f"  past:sourceSpan {_sparql_literal(learning.source_span)} ;")
            lines.append(f"  past:reviewState {_sparql_literal(learning.review_state)} ;")
            lines.append(f"  past:derivedFrom {rc_iri} ;")
            for cap_iri in cap_iris:
                lines.append(f"  past:appliesTo <{cap_iri}> ;")
            lines[-1] = lines[-1].rstrip(" ;") + " ."
            lines.append("")

    if include_unlinked_mrs:
        all_mrs = await scm.search_merge_requests()
        for mr in all_mrs:
            cid = mr.composite_id
            if cid in seen_mr_ids:
                continue
            if not include_open and mr.state.strip().lower() != "merged":
                continue
            mr_count += 1
            seen_mr_ids.add(cid)
            mr_caps = match_files_to_capabilities(mr.changed_files, None, capabilities)
            if not mr_caps:
                mr_caps = match_files_to_capabilities([mr.title, mr.description], None, capabilities)
            mr_iri = _mr_iri(mr)
            pid, iid = split_mr_id(cid, mr.project_id)
            if mr.iid:
                iid = mr.iid
            lines.append(f"{mr_iri} a past:MergeRequest ;")
            lines.append(f"  past:mrId {_sparql_literal(cid)} ;")
            if pid:
                lines.append(f"  past:projectId {_sparql_literal(pid)} ;")
            if iid:
                lines.append(f"  past:mrIid {_sparql_literal(iid)} ;")
            lines.append(f"  past:title {_sparql_literal(mr.title)} ;")
            lines.append(f"  past:state {_sparql_literal(mr.state)} ;")
            lines.append(f"  past:webUrl {_sparql_literal(mr.web_url)} ;")
            if mr.merged_at:
                lines.append(f"  past:mergedAt {_sparql_literal(mr.merged_at)} ;")
            for fpath in mr.changed_files:
                lines.append(f"  past:changedFile {_sparql_literal(fpath)} ;")
            for cap in mr_caps:
                lines.append(f"  past:affects <{cap.iri}> ;")
                lines.append(f"  past:capabilityLabel {_sparql_literal(cap.label)} ;")
            lines[-1] = lines[-1].rstrip(" ;") + " ."
            lines.append("")

    turtle = "\n".join(lines)
    await graph_store.replace_named_graph(named_graph_iri(PAST_GRAPH_NAME), turtle)
    if all_candidates:
        await upsert_links(graph_store, all_candidates)
    return {
        "issues": issue_count,
        "merge_requests": mr_count,
        "root_causes": rc_count,
        "learnings": learning_count,
        "links": len(all_candidates),
    }


def _binding_val(row: dict[str, Any], key: str) -> str | None:
    cell = row.get(key)
    if isinstance(cell, dict):
        val = cell.get("value")
        return str(val) if val is not None else None
    return None


def _recency_decay(resolved_at: str | None) -> float:
    if not resolved_at:
        return 0.1
    try:
        dt = datetime.fromisoformat(resolved_at.replace("Z", "+00:00"))
        now = datetime.now(UTC)
        days = max(0.0, (now - dt).total_seconds() / 86400.0)
        return max(0.0, 1.0 - min(days, 365.0) / 365.0)
    except ValueError:
        return 0.1


def _cap_ref_from_iri(iri: str, label: str | None = None) -> CapabilityRef:
    """Build a CapabilityRef from a past:affects IRI (and optional capabilityLabel)."""
    path = (label or "").strip()
    if not path:
        marker = "/capability/"
        path = iri.split(marker, 1)[-1] if marker in iri else iri.rsplit("/", 1)[-1]
    app = path.split("/", 1)[0] if path else "unknown"
    bits = tuple(_TOKEN_RE.findall(path.lower()))
    return CapabilityRef(iri=iri, label=path, app=app, keywords=bits)


def _merge_capabilities(
    base: tuple[CapabilityRef, ...],
    extra: tuple[CapabilityRef, ...],
) -> tuple[CapabilityRef, ...]:
    by_iri = {c.iri: c for c in base}
    for cap in extra:
        by_iri.setdefault(cap.iri, cap)
    return tuple(by_iri.values())


def _match_query_capabilities(
    query: str,
    capability_id: str | None,
    capabilities: tuple[CapabilityRef, ...],
) -> list[CapabilityRef]:
    if capability_id:
        needle = capability_id.strip().lower()
        exact = [
            c
            for c in capabilities
            if needle in c.iri.lower() or needle in c.label.lower()
        ]
        if exact:
            return exact[:3]
    q_tokens = _tokenize(query)
    scored: list[tuple[int, CapabilityRef]] = []
    for cap in capabilities:
        hits = sum(1 for kw in cap.keywords if kw in q_tokens or kw in query.lower())
        if cap.app.lower() in q_tokens:
            hits += 2
        if hits > 0:
            scored.append((hits, cap))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[:3]]


def _what_differs(query_tokens: set[str], cand_tokens: set[str], env: str | None) -> str:
    only_query = sorted(query_tokens - cand_tokens)[:4]
    only_cand = sorted(cand_tokens - query_tokens)[:4]
    parts: list[str] = []
    if only_query:
        parts.append(f"new issue mentions [{', '.join(only_query)}]")
    if only_cand:
        parts.append(f"past bug involved [{', '.join(only_cand)}]")
    if env:
        parts.append(f"past env={env}")
    return "; ".join(parts) if parts else "matching capability and symptom profile"


async def find_similar_issues(
    query: str,
    *,
    graph_store: AbstractGraphStore,
    capability_id: str | None = None,
    capabilities: tuple[CapabilityRef, ...] = DEFAULT_EAKG_CAPABILITIES,
    top_k: int = 5,
    include_open: bool = False,
    include_standalone_mrs: bool = False,
) -> PastExperienceResult:
    """Query GraphStore for issues and/or standalone MRs matching a symptom or capability."""
    graph_iri = named_graph_iri(PAST_GRAPH_NAME)
    links_graph_iri = named_graph_iri(PAST_LINKS_GRAPH_NAME)
    sparql = f"""
    PREFIX past: <{PAST_NS}>
    SELECT ?issueKey ?summary ?description ?status ?env ?resolvedAt
           ?cap ?capLabel ?mrId ?mrTitle ?changedFile
           ?rcSummary ?rcCategory ?rcRef ?rcSpan ?rcReview
           ?lesson ?preventionRule ?learnReview
    WHERE {{
      GRAPH <{graph_iri}> {{
        ?issue a past:Issue ;
               past:issueKey ?issueKey ;
               past:summary ?summary ;
               past:description ?description ;
               past:status ?status .
        OPTIONAL {{ ?issue past:environment ?env . }}
        OPTIONAL {{ ?issue past:resolvedAt ?resolvedAt . }}
        OPTIONAL {{ ?issue past:affects ?cap . }}
        OPTIONAL {{ ?issue past:capabilityLabel ?capLabel . }}
        OPTIONAL {{
          ?issue past:causedBy ?rc .
          ?rc past:summary ?rcSummary ;
              past:category ?rcCategory ;
              past:sourceRef ?rcRef ;
              past:sourceSpan ?rcSpan ;
              past:reviewState ?rcReview .
          OPTIONAL {{
            ?learn past:derivedFrom ?rc ;
                   past:lesson ?lesson ;
                   past:preventionRule ?preventionRule ;
                   past:reviewState ?learnReview .
          }}
        }}
      }}
      OPTIONAL {{
        GRAPH <{links_graph_iri}> {{
          ?issue past:fixedBy ?mr .
        }}
        {{
          GRAPH <{graph_iri}> {{
            ?mr past:mrId ?mrId ;
                past:title ?mrTitle .
            OPTIONAL {{ ?mr past:changedFile ?changedFile . }}
          }}
        }} UNION {{
          GRAPH <{links_graph_iri}> {{
            ?mr past:mrId ?mrId ;
                past:title ?mrTitle .
          }}
        }}
      }}
    }}
    """
    raw = await graph_store.query(sparql)
    bindings: list[dict[str, Any]] = raw.get("results", {}).get("bindings", [])

    grouped: dict[str, dict[str, Any]] = {}
    for row in bindings:
        key = _binding_val(row, "issueKey")
        status = _binding_val(row, "status") or ""
        if not key:
            continue
        if not include_open and status.strip().lower() not in RESOLVED_STATUSES:
            continue
        entry = grouped.setdefault(
            key,
            {
                "issue_key": key,
                "status": status or "unknown",
                "summary": _binding_val(row, "summary") or "",
                "description": _binding_val(row, "description") or "",
                "environment": _binding_val(row, "env"),
                "resolved_at": _binding_val(row, "resolvedAt"),
                "caps": set(),
                "cap_labels": set(),
                "cap_iri_labels": {},
                "mrs": {},
                "root_cause": None,
                "learning": None,
            },
        )
        cap_iri = _binding_val(row, "cap")
        cap_label = _binding_val(row, "capLabel")
        if cap_iri:
            entry["caps"].add(cap_iri)
            if cap_label:
                entry["cap_iri_labels"][cap_iri] = cap_label
        if cap_label:
            entry["cap_labels"].add(cap_label)

        mr_id = _binding_val(row, "mrId")
        if mr_id:
            mr_entry = entry["mrs"].setdefault(
                mr_id,
                {"id": mr_id, "title": _binding_val(row, "mrTitle") or "", "changed_files": []},
            )
            cfile = _binding_val(row, "changedFile")
            if cfile and cfile not in mr_entry["changed_files"]:
                mr_entry["changed_files"].append(cfile)

        rc_summary = _binding_val(row, "rcSummary")
        if rc_summary and entry["root_cause"] is None:
            rc_review = _binding_val(row, "rcReview") or "auto"
            entry["root_cause"] = {
                "summary": rc_summary,
                "category": _binding_val(row, "rcCategory") or "unknown",
                "source_ref": _binding_val(row, "rcRef") or "",
                "source_span": _binding_val(row, "rcSpan") or "",
                "review_state": rc_review,
                "review_note": None if rc_review == "reviewed" else "not reviewed",
            }
        lesson = _binding_val(row, "lesson")
        if lesson and entry["learning"] is None:
            l_review = _binding_val(row, "learnReview") or "auto"
            entry["learning"] = {
                "lesson": lesson,
                "prevention_rule": _binding_val(row, "preventionRule") or "",
                "review_state": l_review,
                "review_note": None if l_review == "reviewed" else "not reviewed",
            }

    # Caps already stored on past issues (any app) — query match needs no capability_id.
    graph_caps = tuple(
        {
            iri: _cap_ref_from_iri(iri, entry["cap_iri_labels"].get(iri))
            for entry in grouped.values()
            for iri in entry["caps"]
        }.values()
    )
    caps_for_match = _merge_capabilities(capabilities, graph_caps)
    matched_caps = _match_query_capabilities(query, capability_id, caps_for_match)
    matched_cap_iris = {c.iri for c in matched_caps}
    matched_cap_labels = tuple(dict.fromkeys(f"eakg:{c.label}" for c in matched_caps))
    app_names = {c.app.lower() for c in caps_for_match}
    q_tokens = _tokenize(query)
    q_symptom_tokens = q_tokens - app_names

    scored: list[tuple[float, PrecedentMatch]] = []
    for entry in grouped.values():
        cap_hit = bool(entry["caps"] & matched_cap_iris)
        cap_score = 1.0 if cap_hit else 0.0
        rc_text = entry["root_cause"]["summary"] if entry["root_cause"] else ""
        label_text = " ".join(sorted(entry["cap_labels"]))
        cand_tokens = _tokenize(
            f"{entry['summary']} {entry['description']} {rc_text} {label_text}"
        )
        overlap = _jaccard(q_tokens, cand_tokens)
        summary_tokens = _tokenize(entry["summary"])
        if q_tokens:
            summary_recall = len(q_tokens & summary_tokens) / len(q_tokens)
        else:
            summary_recall = 0.0
        summary_jaccard = _jaccard(q_tokens, summary_tokens)
        text_score = max(overlap, 0.65 * summary_recall + 0.35 * summary_jaccard)
        symptom_hits = len(q_symptom_tokens & cand_tokens)

        if cap_score == 0.0 and text_score < 0.25:
            continue
        if cap_score == 1.0 and symptom_hits == 0 and len(q_symptom_tokens) >= 2:
            # Capability matched, but zero non-app symptom tokens overlap -> abstain
            continue

        total = (
            0.35 * cap_score
            + 0.50 * text_score
            + 0.15 * _recency_decay(entry["resolved_at"])
        )
        if total < _ABSTAIN_THRESHOLD:
            continue

        mrs_list = tuple(entry["mrs"].values())
        citations: list[str] = [f"jira:{entry['issue_key']}"]
        for mr in mrs_list:
            citations.append(f"gitlab:{mr['id']}")
        for lbl in sorted(entry["cap_labels"]):
            citations.append(f"eakg:{lbl}")

        match = PrecedentMatch(
            issue_key=entry["issue_key"],
            summary=entry["summary"],
            confidence=min(0.99, total),
            what_differs=_what_differs(q_tokens, cand_tokens, entry["environment"]),
            environment=entry["environment"],
            resolved_at=entry["resolved_at"],
            merge_requests=mrs_list,
            mr_status="linked" if mrs_list else "no_linked_mr",
            root_cause=entry["root_cause"],
            learning=entry["learning"],
            citations=tuple(citations),
            status=entry["status"],
            entry_type="issue",
        )
        scored.append((total, match))

    if include_standalone_mrs:
        mr_sparql = f"""
        PREFIX past: <{PAST_NS}>
        SELECT ?mrId ?mrTitle ?mrState ?mergedAt ?changedFile ?cap ?capLabel
        WHERE {{
          GRAPH <{graph_iri}> {{
            ?mr a past:MergeRequest ;
                past:mrId ?mrId ;
                past:title ?mrTitle ;
                past:state ?mrState .
            OPTIONAL {{ ?mr past:mergedAt ?mergedAt . }}
            OPTIONAL {{ ?mr past:changedFile ?changedFile . }}
            OPTIONAL {{ ?mr past:affects ?cap . }}
            OPTIONAL {{ ?mr past:capabilityLabel ?capLabel . }}
          }}
          FILTER NOT EXISTS {{
            GRAPH <{links_graph_iri}> {{ ?anyIssue past:fixedBy ?mr . }}
          }}
        }}
        """
        mr_raw = await graph_store.query(mr_sparql)
        mr_bindings: list[dict[str, Any]] = mr_raw.get("results", {}).get("bindings", [])
        mr_grouped: dict[str, dict[str, Any]] = {}
        for row in mr_bindings:
            mr_id = _binding_val(row, "mrId")
            mr_state = _binding_val(row, "mrState") or "opened"
            if not mr_id:
                continue
            if not include_open and mr_state.strip().lower() != "merged":
                continue
            m_entry = mr_grouped.setdefault(
                mr_id,
                {
                    "id": mr_id,
                    "title": _binding_val(row, "mrTitle") or "",
                    "state": mr_state,
                    "merged_at": _binding_val(row, "mergedAt"),
                    "changed_files": [],
                    "caps": set(),
                    "cap_labels": set(),
                },
            )
            cfile = _binding_val(row, "changedFile")
            if cfile and cfile not in m_entry["changed_files"]:
                m_entry["changed_files"].append(cfile)
            cap_iri = _binding_val(row, "cap")
            if cap_iri:
                m_entry["caps"].add(cap_iri)
            cap_label = _binding_val(row, "capLabel")
            if cap_label:
                m_entry["cap_labels"].add(cap_label)

        for m_entry in mr_grouped.values():
            cap_hit = bool(m_entry["caps"] & matched_cap_iris)
            cap_score = 1.0 if cap_hit else 0.0
            files_text = " ".join(m_entry["changed_files"])
            cand_tokens = _tokenize(f"{m_entry['title']} {files_text}")
            overlap = _jaccard(q_tokens, cand_tokens)
            symptom_hits = len(q_symptom_tokens & cand_tokens)
            if cap_score == 0.0 and overlap < 0.15:
                continue
            if cap_score == 1.0 and symptom_hits == 0 and len(q_symptom_tokens) >= 2:
                continue
            total = 0.50 * cap_score + 0.35 * overlap + 0.15 * _recency_decay(m_entry["merged_at"])
            if total < _ABSTAIN_THRESHOLD:
                continue
            citations_mr = [f"gitlab:{m_entry['id']}"] + [
                f"eakg:{lbl}" for lbl in sorted(m_entry["cap_labels"])
            ]
            mr_dict = {
                "id": m_entry["id"],
                "title": m_entry["title"],
                "state": m_entry["state"],
                "changed_files": m_entry["changed_files"],
            }
            scored.append(
                (
                    total,
                    PrecedentMatch(
                        issue_key=m_entry["id"],
                        summary=m_entry["title"],
                        confidence=min(0.99, total),
                        what_differs=_what_differs(q_tokens, cand_tokens, None),
                        environment=None,
                        resolved_at=m_entry["merged_at"],
                        merge_requests=(mr_dict,),
                        mr_status=m_entry["state"],
                        root_cause=None,
                        learning=None,
                        citations=tuple(citations_mr),
                        status=m_entry["state"],
                        entry_type="merge_request",
                    ),
                )
            )

    from packages.eakg.learnings import find_approved_fix_precedents

    fix_precedents = await find_approved_fix_precedents(
        query,
        graph_store=graph_store,
        capability_id=capability_id,
        capabilities=capabilities,
        top_k=top_k,
    )
    scored.extend(fix_precedents)

    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored:
        return PastExperienceResult(
            abstained=True,
            reason="No resolved past issues matched the symptom and capability threshold.",
            matched_capabilities=matched_cap_labels,
            results=(),
        )

    return PastExperienceResult(
        abstained=False,
        reason=None,
        matched_capabilities=matched_cap_labels,
        results=tuple(m for _, m in scored[:top_k]),
    )

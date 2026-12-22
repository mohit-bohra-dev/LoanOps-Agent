"""LinkDiscoveryService orchestrating deterministic strategies and webhooks (ADR-041)."""

from __future__ import annotations

from typing import Any

from packages.common.providers.graph_store import AbstractGraphStore
from packages.common.providers.issue_tracker import AbstractIssueTrackerProvider, IssueRecord
from packages.common.providers.scm import AbstractScmProvider

from .models import (
    LinkCandidate,
    LinkEvidence,
    scrub_evidence_excerpt,
    split_mr_id,
)
from .normalize import dedupe_candidates
from .persist import upsert_links
from .score import score_candidates
from .strategies import (
    DiscoveryBudget,
    DiscoveryContext,
    DiscoveryStrategy,
    default_strategies,
    extract_jira_keys,
)


class LinkDiscoveryService:
    """Multi-strategy Jira–GitLab link discovery with evidence & confidence scoring."""

    def __init__(
        self,
        issue_tracker: AbstractIssueTrackerProvider,
        scm: AbstractScmProvider,
        *,
        graph_store: AbstractGraphStore | None = None,
        jira_project_to_gitlab: dict[str, list[str]] | None = None,
        max_http_calls: int = 30,
        pii_provider: Any | None = None,
        strategies: tuple[DiscoveryStrategy, ...] | None = None,
    ) -> None:
        self._issue_tracker = issue_tracker
        self._scm = scm
        self._graph_store = graph_store
        self._mapping = dict(jira_project_to_gitlab or {})
        self._max_calls = max_http_calls
        self._pii = pii_provider
        self._strategies: tuple[DiscoveryStrategy, ...] = strategies or default_strategies()

    def _new_context(self) -> DiscoveryContext:
        return DiscoveryContext(
            issue_tracker=self._issue_tracker,
            scm=self._scm,
            jira_project_to_gitlab=self._mapping,
            pii_provider=self._pii,
            budget=DiscoveryBudget(max_calls=self._max_calls),
        )

    async def discover_links_for_issue_record(
        self,
        issue: IssueRecord,
        *,
        persist: bool = False,
    ) -> list[LinkCandidate]:
        """Run all configured strategies for an already-loaded ``IssueRecord``."""
        ctx = self._new_context()
        raw: list[LinkCandidate] = []
        for strategy in self._strategies:
            found = await strategy.discover_for_issue(issue, ctx)
            raw.extend(found)
        candidates = score_candidates(dedupe_candidates(raw))
        if persist and self._graph_store is not None and candidates:
            stats = await upsert_links(self._graph_store, candidates)
            post_links = stats.get("links")
            if isinstance(post_links, list):
                return post_links
        return candidates

    async def discover_links_for_issue(
        self,
        issue_key: str,
        *,
        persist: bool = False,
    ) -> list[LinkCandidate]:
        """Fetch ``issue_key`` and discover candidate MR links across all strategies."""
        issue = await self._issue_tracker.get_issue(issue_key)
        if issue is None:
            return []
        return await self.discover_links_for_issue_record(issue, persist=persist)

    async def discover_links_for_mr(
        self,
        project_id: str,
        mr_iid: str,
        *,
        persist: bool = False,
    ) -> list[LinkCandidate]:
        """Discover candidate Jira issue links starting from a GitLab MR."""
        composite = f"{project_id}!{mr_iid}" if project_id else mr_iid
        mr = await self._scm.get_merge_request(composite)
        if mr is None:
            return []

        pid, iid = split_mr_id(mr.composite_id, project_id or mr.project_id)
        if mr.iid:
            iid = mr.iid

        raw: list[LinkCandidate] = []
        updated_at = mr.updated_at or mr.merged_at

        # mr_text (title + description share one source class)
        for key in extract_jira_keys(f"{mr.title}\n{mr.description}"):
            digest, excerpt = await scrub_evidence_excerpt(
                f"{mr.title} — {mr.description}", self._pii
            )
            raw.append(
                LinkCandidate(
                    issue_key=key,
                    project_id=pid,
                    mr_iid=iid,
                    discovery_methods=("mr_text",),
                    mr_updated_at=updated_at,
                    mr_title=mr.title,
                    evidence=(
                        LinkEvidence(
                            source_class="mr_text",
                            discovery_method="mr_text",
                            source_ref=f"gitlab:{mr.composite_id}#text",
                            excerpt_hash=digest,
                            excerpt=excerpt,
                        ),
                    ),
                )
            )

        # source branch
        for key in extract_jira_keys(mr.source_branch):
            digest, excerpt = await scrub_evidence_excerpt(mr.source_branch, self._pii)
            raw.append(
                LinkCandidate(
                    issue_key=key,
                    project_id=pid,
                    mr_iid=iid,
                    discovery_methods=("branch",),
                    mr_updated_at=updated_at,
                    mr_title=mr.title,
                    evidence=(
                        LinkEvidence(
                            source_class="branch",
                            discovery_method="branch",
                            source_ref=f"gitlab:{mr.composite_id}#branch",
                            excerpt_hash=digest,
                            excerpt=excerpt,
                        ),
                    ),
                )
            )

        # commits
        for msg in mr.commit_messages:
            for key in extract_jira_keys(msg):
                digest, excerpt = await scrub_evidence_excerpt(msg, self._pii)
                raw.append(
                    LinkCandidate(
                        issue_key=key,
                        project_id=pid,
                        mr_iid=iid,
                        discovery_methods=("commit",),
                        mr_updated_at=updated_at,
                        mr_title=mr.title,
                        evidence=(
                            LinkEvidence(
                                source_class="commit",
                                discovery_method="commit",
                                source_ref=f"gitlab:{mr.composite_id}#commit",
                                excerpt_hash=digest,
                                excerpt=excerpt,
                            ),
                        ),
                    )
                )

        # related issues metadata
        related = await self._scm.get_related_issues_for_mr(mr.composite_id)
        for key in related:
            k_upper = key.strip().upper()
            if not k_upper:
                continue
            digest, excerpt = await scrub_evidence_excerpt(
                f"related_issues={','.join(related)}", self._pii
            )
            raw.append(
                LinkCandidate(
                    issue_key=k_upper,
                    project_id=pid,
                    mr_iid=iid,
                    discovery_methods=("gitlab_related",),
                    mr_updated_at=updated_at,
                    mr_title=mr.title,
                    evidence=(
                        LinkEvidence(
                            source_class="gitlab_meta",
                            discovery_method="gitlab_related",
                            source_ref=f"gitlab:{mr.composite_id}#related",
                            excerpt_hash=digest,
                            excerpt=excerpt,
                        ),
                    ),
                )
            )

        candidates = score_candidates(dedupe_candidates(raw))
        if persist and self._graph_store is not None and candidates:
            stats = await upsert_links(self._graph_store, candidates)
            post_links = stats.get("links")
            if isinstance(post_links, list):
                return post_links
        return candidates

    async def ingest_webhook_event(
        self,
        payload: dict[str, Any],
        *,
        persist: bool = True,
    ) -> list[LinkCandidate]:
        """Extract Jira–MR link candidates from a GitLab merge_request webhook payload.

        Webhook candidates inherit the evidence source class of the payload field
        that produced the Jira key (never auto-confirming from webhook alone).
        For unknown issue keys, only candidate links are stored — no stub Issue nodes.
        """
        attrs = payload.get("object_attributes")
        if not isinstance(attrs, dict):
            return []
        raw_project = payload.get("project")
        project: dict[str, Any] = raw_project if isinstance(raw_project, dict) else {}
        project_id = str(attrs.get("target_project_id") or project.get("id") or "")
        mr_iid = str(attrs.get("iid") or "")
        if not project_id or not mr_iid:
            return []

        updated_at = str(attrs.get("updated_at") or "") or None
        title = str(attrs.get("title") or "")
        description = str(attrs.get("description") or "")
        source_branch = str(attrs.get("source_branch") or "")
        raw_last_commit = attrs.get("last_commit")
        last_commit: dict[str, Any] = (
            raw_last_commit if isinstance(raw_last_commit, dict) else {}
        )
        last_commit_msg = str(last_commit.get("message") or "")

        raw: list[LinkCandidate] = []
        ref_base = f"gitlab:{project_id}!{mr_iid}"

        # Title + description share source class 'mr_text'
        for key in extract_jira_keys(f"{title}\n{description}"):
            digest, excerpt = await scrub_evidence_excerpt(f"{title} — {description}", self._pii)
            raw.append(
                LinkCandidate(
                    issue_key=key,
                    project_id=project_id,
                    mr_iid=mr_iid,
                    discovery_methods=("webhook", "mr_text"),
                    mr_updated_at=updated_at,
                    mr_title=title,
                    evidence=(
                        LinkEvidence(
                            source_class="mr_text",
                            discovery_method="webhook",
                            source_ref=f"{ref_base}#webhook:text",
                            excerpt_hash=digest,
                            excerpt=excerpt,
                        ),
                    ),
                )
            )

        # Source branch -> source class 'branch'
        for key in extract_jira_keys(source_branch):
            digest, excerpt = await scrub_evidence_excerpt(source_branch, self._pii)
            raw.append(
                LinkCandidate(
                    issue_key=key,
                    project_id=project_id,
                    mr_iid=mr_iid,
                    discovery_methods=("webhook", "branch"),
                    mr_updated_at=updated_at,
                    mr_title=title,
                    evidence=(
                        LinkEvidence(
                            source_class="branch",
                            discovery_method="webhook",
                            source_ref=f"{ref_base}#webhook:branch",
                            excerpt_hash=digest,
                            excerpt=excerpt,
                        ),
                    ),
                )
            )

        # Last commit message -> source class 'commit'
        for key in extract_jira_keys(last_commit_msg):
            digest, excerpt = await scrub_evidence_excerpt(last_commit_msg, self._pii)
            raw.append(
                LinkCandidate(
                    issue_key=key,
                    project_id=project_id,
                    mr_iid=mr_iid,
                    discovery_methods=("webhook", "commit"),
                    mr_updated_at=updated_at,
                    mr_title=title,
                    evidence=(
                        LinkEvidence(
                            source_class="commit",
                            discovery_method="webhook",
                            source_ref=f"{ref_base}#webhook:commit",
                            excerpt_hash=digest,
                            excerpt=excerpt,
                        ),
                    ),
                )
            )

        candidates = score_candidates(dedupe_candidates(raw))
        if persist and self._graph_store is not None and candidates:
            stats = await upsert_links(self._graph_store, candidates)
            post_links = stats.get("links")
            if isinstance(post_links, list):
                return post_links
        return candidates

"""Deterministic v1 link discovery strategies (ADR-041)."""

from __future__ import annotations

from packages.common.providers.issue_tracker import IssueRecord

from ..models import (
    LinkCandidate,
    LinkEvidence,
    scrub_evidence_excerpt,
    split_mr_id,
)
from .base import DiscoveryContext, extract_mr_iids_from_urls


class ExplicitUrlStrategy:
    """Priority 1: explicit GitLab MR URL found in the Jira issue description."""

    name = "explicit_url"

    async def discover_for_issue(
        self,
        issue: IssueRecord,
        ctx: DiscoveryContext,
    ) -> list[LinkCandidate]:
        out: list[LinkCandidate] = []
        for url, iid in extract_mr_iids_from_urls(issue.description):
            pid = await ctx.resolve_project_for_url(url, iid)
            digest, excerpt = await scrub_evidence_excerpt(url, ctx.pii_provider)
            out.append(
                LinkCandidate(
                    issue_key=issue.key,
                    project_id=pid,
                    mr_iid=iid,
                    discovery_methods=("explicit_url",),
                    evidence=(
                        LinkEvidence(
                            source_class="jira_side",
                            discovery_method="explicit_url",
                            source_ref=f"jira:{issue.key}#description",
                            excerpt_hash=digest,
                            excerpt=excerpt,
                        ),
                    ),
                )
            )
        return out


class RemoteLinkStrategy:
    """Priority 2: documented Jira REST remotelink endpoint."""

    name = "remote_link"

    async def discover_for_issue(
        self,
        issue: IssueRecord,
        ctx: DiscoveryContext,
    ) -> list[LinkCandidate]:
        if not ctx.budget.consume(1):
            return []
        remote_links = await ctx.issue_tracker.get_remote_links(issue.key)
        out: list[LinkCandidate] = []
        for rl in remote_links:
            for url, iid in extract_mr_iids_from_urls(rl.url):
                pid = await ctx.resolve_project_for_url(url, iid)
                label = f"{rl.title} {url}".strip()
                digest, excerpt = await scrub_evidence_excerpt(label, ctx.pii_provider)
                out.append(
                    LinkCandidate(
                        issue_key=issue.key,
                        project_id=pid,
                        mr_iid=iid,
                        discovery_methods=("remote_link",),
                        mr_title=rl.title,
                        evidence=(
                            LinkEvidence(
                                source_class="jira_side",
                                discovery_method="remote_link",
                                source_ref=f"jira:{issue.key}#remotelink:{rl.id}",
                                excerpt_hash=digest,
                                excerpt=excerpt,
                            ),
                        ),
                    )
                )
        return out


class MrTextStrategy:
    """Priority 3: Jira key in MR title or description (single class ``mr_text``)."""

    name = "mr_text"

    async def discover_for_issue(
        self,
        issue: IssueRecord,
        ctx: DiscoveryContext,
    ) -> list[LinkCandidate]:
        if not ctx.budget.consume(1):
            return []
        mrs = await ctx.scm.find_merge_requests_for_issue(issue.key)
        out: list[LinkCandidate] = []
        for mr in mrs:
            pid, iid = split_mr_id(mr.composite_id, mr.project_id)
            if mr.iid:
                iid = mr.iid
            digest, excerpt = await scrub_evidence_excerpt(
                f"{mr.title} — {mr.description}", ctx.pii_provider
            )
            out.append(
                LinkCandidate(
                    issue_key=issue.key,
                    project_id=pid,
                    mr_iid=iid,
                    discovery_methods=("mr_text",),
                    mr_updated_at=mr.updated_at or mr.merged_at,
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
        return out


class CommitKeyStrategy:
    """Priority 4: Jira key in commit message (mapped GitLab projects only)."""

    name = "commit"

    async def discover_for_issue(
        self,
        issue: IssueRecord,
        ctx: DiscoveryContext,
    ) -> list[LinkCandidate]:
        mapped = ctx.mapped_project_ids(issue.key)
        if not mapped or not ctx.budget.consume(1):
            return []
        mrs = await ctx.scm.search_commits_for_issue(issue.key, project_ids=mapped)
        out: list[LinkCandidate] = []
        key_upper = issue.key.upper()
        for mr in mrs:
            pid, iid = split_mr_id(mr.composite_id, mr.project_id)
            if mr.iid:
                iid = mr.iid
            matching = next(
                (msg for msg in mr.commit_messages if key_upper in msg.upper()),
                mr.commit_messages[0] if mr.commit_messages else mr.title,
            )
            digest, excerpt = await scrub_evidence_excerpt(matching, ctx.pii_provider)
            out.append(
                LinkCandidate(
                    issue_key=issue.key,
                    project_id=pid,
                    mr_iid=iid,
                    discovery_methods=("commit",),
                    mr_updated_at=mr.updated_at or mr.merged_at,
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
        return out


class BranchKeyStrategy:
    """Priority 5: Jira key in MR source branch name (mapped GitLab projects only)."""

    name = "branch"

    async def discover_for_issue(
        self,
        issue: IssueRecord,
        ctx: DiscoveryContext,
    ) -> list[LinkCandidate]:
        mapped = ctx.mapped_project_ids(issue.key)
        if not mapped or not ctx.budget.consume(1):
            return []
        mrs = await ctx.scm.find_merge_requests_by_branch_key(issue.key, project_ids=mapped)
        out: list[LinkCandidate] = []
        for mr in mrs:
            pid, iid = split_mr_id(mr.composite_id, mr.project_id)
            if mr.iid:
                iid = mr.iid
            digest, excerpt = await scrub_evidence_excerpt(mr.source_branch, ctx.pii_provider)
            out.append(
                LinkCandidate(
                    issue_key=issue.key,
                    project_id=pid,
                    mr_iid=iid,
                    discovery_methods=("branch",),
                    mr_updated_at=mr.updated_at or mr.merged_at,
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
        return out


class JiraCommentUrlStrategy:
    """Priority 6: GitLab MR URLs mentioned in Jira comments."""

    name = "jira_comment"

    async def discover_for_issue(
        self,
        issue: IssueRecord,
        ctx: DiscoveryContext,
    ) -> list[LinkCandidate]:
        out: list[LinkCandidate] = []
        for comment in issue.comments:
            for url, iid in extract_mr_iids_from_urls(comment.body):
                pid = await ctx.resolve_project_for_url(url, iid)
                digest, excerpt = await scrub_evidence_excerpt(comment.body, ctx.pii_provider)
                out.append(
                    LinkCandidate(
                        issue_key=issue.key,
                        project_id=pid,
                        mr_iid=iid,
                        discovery_methods=("jira_comment",),
                        evidence=(
                            LinkEvidence(
                                source_class="jira_side",
                                discovery_method="jira_comment",
                                source_ref=f"jira:{issue.key}#{comment.id}",
                                excerpt_hash=digest,
                                excerpt=excerpt,
                            ),
                        ),
                    )
                )
        return out


class GitLabRelatedIssueStrategy:
    """Priority 7: GitLab closing/related issue metadata on candidate MRs."""

    name = "gitlab_related"

    async def discover_for_issue(
        self,
        issue: IssueRecord,
        ctx: DiscoveryContext,
    ) -> list[LinkCandidate]:
        if not ctx.budget.consume(1):
            return []
        key_upper = issue.key.strip().upper()
        mrs = await ctx.scm.find_merge_requests_for_issue(issue.key)
        out: list[LinkCandidate] = []
        for mr in mrs:
            if not ctx.budget.consume(1):
                break
            related = await ctx.scm.get_related_issues_for_mr(mr.composite_id)
            if any(r.strip().upper() == key_upper for r in related):
                pid, iid = split_mr_id(mr.composite_id, mr.project_id)
                if mr.iid:
                    iid = mr.iid
                digest, excerpt = await scrub_evidence_excerpt(
                    f"related_issues={','.join(related)}", ctx.pii_provider
                )
                out.append(
                    LinkCandidate(
                        issue_key=issue.key,
                        project_id=pid,
                        mr_iid=iid,
                        discovery_methods=("gitlab_related",),
                        mr_updated_at=mr.updated_at or mr.merged_at,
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
        return out


def default_strategies() -> tuple[
    ExplicitUrlStrategy,
    RemoteLinkStrategy,
    MrTextStrategy,
    CommitKeyStrategy,
    BranchKeyStrategy,
    JiraCommentUrlStrategy,
    GitLabRelatedIssueStrategy,
]:
    return (
        ExplicitUrlStrategy(),
        RemoteLinkStrategy(),
        MrTextStrategy(),
        CommitKeyStrategy(),
        BranchKeyStrategy(),
        JiraCommentUrlStrategy(),
        GitLabRelatedIssueStrategy(),
    )

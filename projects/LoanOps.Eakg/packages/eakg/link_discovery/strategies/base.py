"""Shared strategy protocol, context, and regex helpers for link discovery."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from packages.common.providers.issue_tracker import AbstractIssueTrackerProvider, IssueRecord
from packages.common.providers.scm import AbstractScmProvider, MergeRequestRecord

from ..models import LinkCandidate

JIRA_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
GITLAB_MR_URL_RE = re.compile(
    r"https?://[^\s)>\"']+/merge_requests/(\d+)",
    re.IGNORECASE,
)


def extract_jira_keys(text: str) -> list[str]:
    """Extract unique uppercase Jira issue keys from ``text`` in order of appearance."""
    seen: list[str] = []
    for match in JIRA_KEY_RE.findall(text or ""):
        key = match.upper()
        if key not in seen:
            seen.append(key)
    return seen


def extract_mr_iids_from_urls(text: str) -> list[tuple[str, str]]:
    """Extract ``(url, mr_iid)`` pairs for GitLab merge request URLs found in ``text``."""
    found: list[tuple[str, str]] = []
    seen_urls: set[str] = set()
    for match in GITLAB_MR_URL_RE.finditer(text or ""):
        url = match.group(0)
        iid = match.group(1)
        if url not in seen_urls:
            seen_urls.add(url)
            found.append((url, iid))
    return found


def jira_project_key(issue_key: str) -> str:
    """Return the Jira project prefix (e.g. ``'ESC-101'`` -> ``'ESC'``)."""
    return issue_key.strip().upper().split("-", 1)[0]


@dataclass
class DiscoveryBudget:
    """Simple per-discovery-run call counter to prevent runaway external HTTP requests."""

    max_calls: int = 30
    calls: int = 0

    def consume(self, count: int = 1) -> bool:
        if self.calls + count > self.max_calls:
            return False
        self.calls += count
        return True


@dataclass
class DiscoveryContext:
    """Shared dependencies and cost controls passed to each discovery strategy."""

    issue_tracker: AbstractIssueTrackerProvider
    scm: AbstractScmProvider
    jira_project_to_gitlab: dict[str, list[str]] = field(default_factory=dict)
    pii_provider: Any | None = None
    budget: DiscoveryBudget = field(default_factory=DiscoveryBudget)
    # Optional cache of MRs for resolving URL -> project_id when URLs lack numeric ids
    _mr_by_iid_cache: dict[str, list[MergeRequestRecord]] | None = None

    def mapped_project_ids(self, issue_key: str) -> list[str]:
        proj = jira_project_key(issue_key)
        raw = self.jira_project_to_gitlab.get(proj) or self.jira_project_to_gitlab.get(
            proj.lower(), []
        )
        return [str(p).strip() for p in raw if str(p).strip()]

    async def resolve_project_for_url(self, url: str, iid: str) -> str:
        """Resolve GitLab ``project_id`` for an MR URL using cached MR search."""
        if self._mr_by_iid_cache is None:
            self._mr_by_iid_cache = {}
            if self.budget.consume(1):
                for mr in await self.scm.search_merge_requests(limit=200):
                    key = mr.iid or mr.id
                    self._mr_by_iid_cache.setdefault(key, []).append(mr)
        candidates = self._mr_by_iid_cache.get(iid, [])
        url_norm = url.rstrip("/").lower()
        for mr in candidates:
            if mr.web_url.rstrip("/").lower() == url_norm and mr.project_id:
                return mr.project_id
        if len(candidates) == 1 and candidates[0].project_id:
            return candidates[0].project_id
        return ""


class DiscoveryStrategy(Protocol):
    """Protocol implemented by each v1 deterministic link discovery strategy."""

    name: str

    async def discover_for_issue(
        self,
        issue: IssueRecord,
        ctx: DiscoveryContext,
    ) -> list[LinkCandidate]: ...

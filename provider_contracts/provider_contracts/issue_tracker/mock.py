"""In-memory mock issue tracker provider for unit and contract tests."""

from __future__ import annotations

from ._base import RESOLVED_STATUSES, AbstractIssueTrackerProvider, IssueRecord


class MockIssueTrackerProvider(AbstractIssueTrackerProvider):
    """Deterministic in-memory issue tracker provider."""

    def __init__(self, issues: list[IssueRecord] | None = None) -> None:
        self._issues: list[IssueRecord] = list(issues or [])

    def seed(self, issues: list[IssueRecord]) -> None:
        """Replace stored issues with a new list."""
        self._issues = list(issues)

    async def search_issues(
        self,
        query: str | None = None,
        *,
        statuses: frozenset[str] | None = None,
        limit: int = 50,
    ) -> list[IssueRecord]:
        issues = list(self._issues)
        if statuses is not None:
            allowed = {s.strip().lower() for s in statuses}
            issues = [i for i in issues if i.status.strip().lower() in allowed]
        if query:
            needle = query.strip().lower()
            issues = [
                i
                for i in issues
                if needle in i.key.lower()
                or needle in i.summary.lower()
                or needle in i.description.lower()
                or (i.app_hint and needle in i.app_hint.lower())
            ]
        return issues[:limit]

    async def search_resolved_issues(
        self,
        query: str | None = None,
        *,
        limit: int = 50,
    ) -> list[IssueRecord]:
        return await self.search_issues(query, statuses=RESOLVED_STATUSES, limit=limit)

    async def get_issue(self, key: str) -> IssueRecord | None:
        target = key.strip().upper()
        for issue in self._issues:
            if issue.key.strip().upper() == target:
                return issue
        return None

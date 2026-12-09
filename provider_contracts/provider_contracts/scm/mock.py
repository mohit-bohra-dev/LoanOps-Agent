"""In-memory mock SCM provider for unit and contract tests."""

from __future__ import annotations

import re

from ._base import AbstractScmProvider, MergeRequestRecord


def _matches_key(mr: MergeRequestRecord, issue_key: str) -> bool:
    key = issue_key.strip()
    if not key:
        return False
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(key)}(?![A-Za-z0-9])", re.IGNORECASE)
    return bool(pattern.search(mr.title) or pattern.search(mr.description))


class MockScmProvider(AbstractScmProvider):
    """Deterministic in-memory SCM provider."""

    def __init__(self, merge_requests: list[MergeRequestRecord] | None = None) -> None:
        self._mrs: list[MergeRequestRecord] = list(merge_requests or [])

    def seed(self, merge_requests: list[MergeRequestRecord]) -> None:
        """Replace stored merge requests with a new list."""
        self._mrs = list(merge_requests)

    async def search_merge_requests(
        self,
        query: str | None = None,
        *,
        states: frozenset[str] | None = None,
        limit: int = 50,
    ) -> list[MergeRequestRecord]:
        mrs = list(self._mrs)
        if states is not None:
            allowed = {s.strip().lower() for s in states}
            mrs = [mr for mr in mrs if mr.state.strip().lower() in allowed]
        if query:
            needle = query.strip().lower()
            mrs = [
                mr
                for mr in mrs
                if needle in mr.id.lower()
                or needle in mr.title.lower()
                or needle in mr.description.lower()
                or any(needle in f.lower() for f in mr.changed_files)
            ]
        return mrs[:limit]

    async def find_merge_requests_for_issue(
        self,
        issue_key: str,
    ) -> list[MergeRequestRecord]:
        return [mr for mr in self._mrs if _matches_key(mr, issue_key)]

    async def get_merge_request(self, mr_id: str) -> MergeRequestRecord | None:
        target = mr_id.strip().upper()
        for mr in self._mrs:
            if mr.id.strip().upper() == target:
                return mr
        return None

    async def get_changed_files(self, mr_id: str) -> list[str]:
        mr = await self.get_merge_request(mr_id)
        return list(mr.changed_files) if mr is not None else []

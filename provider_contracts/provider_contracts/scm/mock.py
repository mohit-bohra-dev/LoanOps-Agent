"""In-memory mock SCM provider for unit and contract tests."""

from __future__ import annotations

import re

from ._base import AbstractScmProvider, MergeRequestRecord


def _text_has_key(text: str, issue_key: str) -> bool:
    key = issue_key.strip()
    if not key or not text:
        return False
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(key)}(?![A-Za-z0-9])", re.IGNORECASE)
    return bool(pattern.search(text))


def _matches_key(mr: MergeRequestRecord, issue_key: str) -> bool:
    return _text_has_key(mr.title, issue_key) or _text_has_key(mr.description, issue_key)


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
            if mr.id.strip().upper() == target or mr.composite_id.strip().upper() == target:
                return mr
        return None

    async def get_changed_files(self, mr_id: str) -> list[str]:
        mr = await self.get_merge_request(mr_id)
        return list(mr.changed_files) if mr is not None else []

    async def find_merge_requests_by_branch_key(
        self,
        issue_key: str,
        *,
        project_ids: tuple[str, ...] | list[str] = (),
    ) -> list[MergeRequestRecord]:
        allowed = {str(p).strip() for p in project_ids if str(p).strip()}
        return [
            mr
            for mr in self._mrs
            if (not allowed or mr.project_id in allowed)
            and _text_has_key(mr.source_branch, issue_key)
        ]

    async def search_commits_for_issue(
        self,
        issue_key: str,
        *,
        project_ids: tuple[str, ...] | list[str] = (),
    ) -> list[MergeRequestRecord]:
        allowed = {str(p).strip() for p in project_ids if str(p).strip()}
        return [
            mr
            for mr in self._mrs
            if (not allowed or mr.project_id in allowed)
            and any(_text_has_key(msg, issue_key) for msg in mr.commit_messages)
        ]

    async def get_related_issues_for_mr(self, mr_id: str) -> list[str]:
        mr = await self.get_merge_request(mr_id)
        return list(mr.related_issue_keys) if mr is not None else []

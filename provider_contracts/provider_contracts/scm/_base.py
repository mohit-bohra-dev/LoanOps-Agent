"""Abstract base class and DTOs for read-only SCM (GitLab) providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class ScmError(Exception):
    """Base error for SCM provider failures."""


class ScmUnavailable(ScmError):
    """SCM source or fixture directory unavailable."""


@dataclass(frozen=True)
class MergeRequestNote:
    """Single review/discussion note on a merge request (synthetic role handle, no PII)."""

    id: str
    author_role: str
    body: str
    created_at: str


@dataclass(frozen=True)
class MergeRequestRecord:
    """Read-only representation of a merge request."""

    id: str
    title: str
    description: str
    state: str
    web_url: str
    changed_files: tuple[str, ...] = ()
    notes: tuple[MergeRequestNote, ...] = ()
    merged_at: str | None = None
    project_id: str = ""
    iid: str = ""
    source_branch: str = ""
    commit_messages: tuple[str, ...] = ()
    related_issue_keys: tuple[str, ...] = ()
    updated_at: str | None = None

    @property
    def composite_id(self) -> str:
        """Canonical composite MR identifier ``{project_id}!{iid}`` (falls back to ``id``)."""
        if self.project_id and self.iid:
            return f"{self.project_id}!{self.iid}"
        return self.id


class AbstractScmProvider(ABC):
    """Strictly read-only SCM query surface."""

    @abstractmethod
    async def search_merge_requests(
        self,
        query: str | None = None,
        *,
        states: frozenset[str] | None = None,
        limit: int = 50,
    ) -> list[MergeRequestRecord]:
        """Return merge requests matching an optional text query and optional state filter."""

    @abstractmethod
    async def find_merge_requests_for_issue(
        self,
        issue_key: str,
    ) -> list[MergeRequestRecord]:
        """Return merge requests whose title or description references ``issue_key``."""

    @abstractmethod
    async def get_merge_request(self, mr_id: str) -> MergeRequestRecord | None:
        """Return a single merge request by ID (e.g. 'MR-401'), or None."""

    @abstractmethod
    async def get_changed_files(self, mr_id: str) -> list[str]:
        """Return changed file paths for ``mr_id`` (empty list if not found)."""

    async def find_merge_requests_by_branch_key(
        self,
        issue_key: str,
        *,
        project_ids: tuple[str, ...] | list[str] = (),
    ) -> list[MergeRequestRecord]:
        """Return MRs whose source branch references ``issue_key`` (optionally scoped to projects)."""
        return []

    async def search_commits_for_issue(
        self,
        issue_key: str,
        *,
        project_ids: tuple[str, ...] | list[str] = (),
    ) -> list[MergeRequestRecord]:
        """Return MRs whose commit messages reference ``issue_key`` (optionally scoped to projects)."""
        return []

    async def get_related_issues_for_mr(self, mr_id: str) -> list[str]:
        """Return Jira issue keys declared as related/closing on ``mr_id``."""
        return []

    async def aclose(self) -> None:
        """Release any underlying resources (optional)."""

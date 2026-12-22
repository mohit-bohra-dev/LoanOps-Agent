"""Abstract base class and DTOs for read-only issue tracker providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

RESOLVED_STATUSES = frozenset({"resolved", "done", "closed"})


class IssueTrackerError(Exception):
    """Base error for issue tracker provider failures."""


class IssueTrackerUnavailable(IssueTrackerError):
    """Issue tracker source or fixture directory unavailable."""


@dataclass(frozen=True)
class IssueComment:
    """Single comment on an issue (synthetic role handle, no PII)."""

    id: str
    author_role: str
    body: str
    created_at: str


@dataclass(frozen=True)
class IssueRemoteLink:
    """Single remote link on an issue (from Jira REST remotelink endpoint)."""

    id: str
    url: str
    title: str = ""
    relationship: str = ""
    application_name: str = ""


@dataclass(frozen=True)
class IssueRecord:
    """Read-only representation of an issue from an issue tracker."""

    key: str
    summary: str
    description: str
    status: str
    resolution: str | None = None
    app_hint: str | None = None
    environment: str | None = None
    resolved_at: str | None = None
    comments: tuple[IssueComment, ...] = ()
    linked_keys: tuple[str, ...] = ()
    remote_links: tuple[IssueRemoteLink, ...] = ()
    root_cause_seed: dict[str, str] | None = None
    learning_seed: dict[str, str] | None = None


class AbstractIssueTrackerProvider(ABC):
    """Strictly read-only issue tracker query surface."""

    @abstractmethod
    async def search_issues(
        self,
        query: str | None = None,
        *,
        statuses: frozenset[str] | None = None,
        limit: int = 50,
    ) -> list[IssueRecord]:
        """Return issues matching an optional text query and optional status filter."""

    @abstractmethod
    async def search_resolved_issues(
        self,
        query: str | None = None,
        *,
        limit: int = 50,
    ) -> list[IssueRecord]:
        """Return resolved issues matching an optional text query."""

    @abstractmethod
    async def get_issue(self, key: str) -> IssueRecord | None:
        """Return a single issue by key (e.g. 'ESC-101'), or None if not found."""

    async def get_remote_links(self, issue_key: str) -> list[IssueRemoteLink]:
        """Return remote links attached to ``issue_key`` (empty list if none/unsupported)."""
        return []

    async def aclose(self) -> None:
        """Release any underlying resources (optional)."""

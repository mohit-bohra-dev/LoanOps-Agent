"""Read-only issue tracker provider interfaces and adapters."""

from ._base import (
    RESOLVED_STATUSES,
    AbstractIssueTrackerProvider,
    IssueComment,
    IssueRecord,
    IssueRemoteLink,
    IssueTrackerError,
    IssueTrackerUnavailable,
)
from .fixture import FixtureIssueTrackerProvider
from .jira import JiraIssueTrackerProvider
from .mock import MockIssueTrackerProvider

__all__ = [
    "RESOLVED_STATUSES",
    "AbstractIssueTrackerProvider",
    "FixtureIssueTrackerProvider",
    "IssueComment",
    "IssueRecord",
    "IssueRemoteLink",
    "IssueTrackerError",
    "IssueTrackerUnavailable",
    "JiraIssueTrackerProvider",
    "MockIssueTrackerProvider",
]

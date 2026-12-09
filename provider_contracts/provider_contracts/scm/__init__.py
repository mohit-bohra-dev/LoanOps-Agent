"""Read-only SCM provider interfaces and adapters."""

from ._base import (
    AbstractScmProvider,
    MergeRequestNote,
    MergeRequestRecord,
    ScmError,
    ScmUnavailable,
)
from .fixture import FixtureScmProvider
from .gitlab import GitLabScmProvider
from .mock import MockScmProvider

__all__ = [
    "AbstractScmProvider",
    "FixtureScmProvider",
    "GitLabScmProvider",
    "MergeRequestNote",
    "MergeRequestRecord",
    "MockScmProvider",
    "ScmError",
    "ScmUnavailable",
]

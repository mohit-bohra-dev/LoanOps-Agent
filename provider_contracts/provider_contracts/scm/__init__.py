"""Read-only SCM provider interfaces and adapters."""

from ._base import (
    AbstractScmProvider,
    MergeRequestNote,
    MergeRequestRecord,
    ScmError,
    ScmUnavailable,
)
from .fixture import FixtureScmProvider
from .mock import MockScmProvider

__all__ = [
    "AbstractScmProvider",
    "FixtureScmProvider",
    "MergeRequestNote",
    "MergeRequestRecord",
    "MockScmProvider",
    "ScmError",
    "ScmUnavailable",
]

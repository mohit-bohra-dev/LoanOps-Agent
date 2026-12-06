"""Read-only SCM provider — re-exports from provider_contracts."""

from provider_contracts.scm import (
    AbstractScmProvider,
    FixtureScmProvider,
    MergeRequestNote,
    MergeRequestRecord,
    MockScmProvider,
    ScmError,
    ScmUnavailable,
)

__all__ = [
    "AbstractScmProvider",
    "FixtureScmProvider",
    "MergeRequestNote",
    "MergeRequestRecord",
    "MockScmProvider",
    "ScmError",
    "ScmUnavailable",
]

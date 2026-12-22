"""Discovery strategy protocol and deterministic v1 strategies."""

from .base import (
    GITLAB_MR_URL_RE,
    JIRA_KEY_RE,
    DiscoveryBudget,
    DiscoveryContext,
    DiscoveryStrategy,
    extract_jira_keys,
    extract_mr_iids_from_urls,
    jira_project_key,
)
from .deterministic import (
    BranchKeyStrategy,
    CommitKeyStrategy,
    ExplicitUrlStrategy,
    GitLabRelatedIssueStrategy,
    JiraCommentUrlStrategy,
    MrTextStrategy,
    RemoteLinkStrategy,
    default_strategies,
)

__all__ = [
    "GITLAB_MR_URL_RE",
    "JIRA_KEY_RE",
    "BranchKeyStrategy",
    "CommitKeyStrategy",
    "DiscoveryBudget",
    "DiscoveryContext",
    "DiscoveryStrategy",
    "ExplicitUrlStrategy",
    "GitLabRelatedIssueStrategy",
    "JiraCommentUrlStrategy",
    "MrTextStrategy",
    "RemoteLinkStrategy",
    "default_strategies",
    "extract_jira_keys",
    "extract_mr_iids_from_urls",
    "jira_project_key",
]

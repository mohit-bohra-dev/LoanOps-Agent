"""Tool allow-lists by role / API key scope."""

from __future__ import annotations

# Keep constants inline — avoid importing docs/sse packages (heavy providers).
SSE_TOOL_NAMES = ("search_sse_apis", "list_sse_apis", "call_sse_api")
EAKG_TOOL_NAMES = (
    "search_capabilities",
    "explain_capability",
    "find_providers",
    "impact_of_change",
    "describe_application",
    "search_code",
    "find_similar_issues",
    "search_learnings",
)
DB_TOOL_NAMES = ("get_customer_servicing_summary", "run_read_only_sql")
DOCS_TOOL_NAMES = ("search_docs", "index_docs")
WIKI_TOOL_NAMES = (
    "wiki_document_feature",
    "wiki_search_gitlab",
    "wiki_get_jira_ticket",
    "wiki_resolve_package",
    "wiki_read_page",
)

SCOPE_TOOLS: dict[str, frozenset[str]] = {
    "sse.read": frozenset(SSE_TOOL_NAMES),
    "eakg.read": frozenset(EAKG_TOOL_NAMES),
    "docs.search": frozenset({"search_docs"}),
    "docs.index": frozenset({"index_docs"}),
    "db.read": frozenset(DB_TOOL_NAMES),
    "wiki.write_docs": frozenset({"wiki_document_feature"}),
    "wiki.gitlab": frozenset({"wiki_search_gitlab"}),
    "wiki.jira": frozenset({"wiki_get_jira_ticket"}),
    "wiki.packages": frozenset({"wiki_resolve_package"}),
    "wiki.screen": frozenset({"wiki_read_page"}),
}

_DEFAULT_USER_SCOPES = frozenset({"sse.read", "docs.search", "eakg.read"})

ROLE_SCOPES: dict[str, frozenset[str]] = {
    # Default agent path: live SSE OpenAPI + docs + enterprise capability graph queries.
    "system": frozenset({"sse.read", "docs.search", "eakg.read"}),
    "dev": frozenset(
        {
            "sse.read",
            "eakg.read",
            "docs.search",
            "docs.index",
            "db.read",
            "wiki.write_docs",
            "wiki.gitlab",
            "wiki.jira",
            "wiki.packages",
            "wiki.screen",
        }
    ),
    "pm": frozenset({"sse.read", "docs.search", "wiki.jira", "eakg.read"}),
    # Canonical general-internal role (ADR-021). Not job-title-specific.
    "user": _DEFAULT_USER_SCOPES,
    # Deprecated alias — same scopes as `user` (kept for env/tests).
    "care_rep": _DEFAULT_USER_SCOPES,
    "customer": frozenset({"sse.read"}),
}


def tools_for_scopes(scopes: list[str] | frozenset[str]) -> frozenset[str]:
    allowed: set[str] = set()
    for scope in scopes:
        allowed |= SCOPE_TOOLS.get(scope, frozenset())
    return frozenset(allowed)


def tools_for_role(role: str) -> frozenset[str]:
    return tools_for_scopes(ROLE_SCOPES.get(role, frozenset()))


def filter_tool_names(names: list[str], allowed: frozenset[str]) -> list[str]:
    return [n for n in names if n in allowed]


DIRECT_MCP_PREFIXES: tuple[str, ...] = ("jira.", "gitlab.")

import re

_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])|([A-Z]+)([A-Z][a-z])")

_MUTATING_VERB_TOKENS: frozenset[str] = frozenset(
    {
        "create",
        "update",
        "delete",
        "remove",
        "edit",
        "post",
        "put",
        "patch",
        "write",
        "close",
        "reopen",
        "approve",
        "transition",
        "assign",
        "unlink",
        "push",
        "upsert",
        "modify",
        "archive",
        "submit",
    }
)

_LEADING_MUTATING_VERBS: frozenset[str] = frozenset(
    {"merge", "comment", "add", "set", "label", "move", "link", "accept", "trigger"}
)


def _split_identifier_tokens(name: str) -> list[str]:
    """Split snake_case, kebab-case, and camelCase/PascalCase into lowercase tokens."""
    expanded = _CAMEL_BOUNDARY_RE.sub(
        lambda m: f"{m.group(1) or m.group(3)}_{m.group(2) or m.group(4)}",
        name,
    )
    return [t for t in expanded.replace("-", "_").lower().split("_") if t]


def is_direct_mcp_tool(name: str) -> bool:
    """Return True if *name* is a namespaced external Jira/GitLab MCP tool."""
    return name.startswith(DIRECT_MCP_PREFIXES)


def is_graph_arm_tool(name: str) -> bool:
    """Return True if *name* belongs to the EAKG Graph comparison arm."""
    return name in EAKG_TOOL_NAMES


def is_read_only_tool_name(name: str) -> bool:
    """Return False for obviously mutating tool names (defense-in-depth)."""
    if name in EAKG_TOOL_NAMES or name in {"search_docs", "search_sse_apis", "list_sse_apis", "call_sse_api"}:
        return True
    leaf = name.split(".", 1)[-1]
    tokens = _split_identifier_tokens(leaf)
    if not tokens:
        return False
    if tokens[0] in _LEADING_MUTATING_VERBS:
        return False
    return not (set(tokens) & _MUTATING_VERB_TOKENS)


def is_tool_allowed_for_scopes(name: str, scopes: list[str] | frozenset[str]) -> bool:
    """Return True if *name* is permitted by *scopes* (supports jira.*/gitlab.*)."""
    if name.startswith("jira."):
        return "wiki.jira" in scopes and is_read_only_tool_name(name)
    if name.startswith("gitlab."):
        return "wiki.gitlab" in scopes and is_read_only_tool_name(name)
    return name in tools_for_scopes(scopes)


def role_has_direct_mcp_scopes(role: str | None) -> bool:
    """Return True when *role* includes wiki.jira and/or wiki.gitlab."""
    if role is None:
        return False
    scopes = ROLE_SCOPES.get(role, frozenset())
    return "wiki.jira" in scopes or "wiki.gitlab" in scopes


def resolve_role_for_arm(
    role: str | None,
    arm: str,
    *,
    elevate_direct_mcp: bool = False,
) -> str | None:
    """Resolve the effective role for arm-scoped tool filtering.

    When ``elevate_direct_mcp`` is True and ``arm == "direct_mcp"``, roles that
    lack ``wiki.jira`` / ``wiki.gitlab`` (e.g. default ``AGENT_ROLE=system``)
    are elevated to ``dev`` so /chat Compare can advertise live MCP tools.
    Eval harnesses that pass an explicit role leave ``elevate_direct_mcp=False``
    to assert fail-closed behavior for under-scoped roles.
    """
    if arm != "direct_mcp" or not elevate_direct_mcp:
        return role
    if role_has_direct_mcp_scopes(role):
        return role
    return "dev"


def filter_tools_for_arm_and_mode(
    names: list[str],
    *,
    role: str | None = None,
    arm: str = "default",
    mode: str = "auto",
    requested_tools: list[str] | frozenset[str] | None = None,
) -> list[str]:
    """Compute ``role ∩ mode ∩ arm ∩ requested`` for tool advertisement/dispatch.

    - ``arm == "graph"``: EAKG tools only (no live Jira/GitLab MCP tools).
    - ``arm == "direct_mcp"``: read-only ``jira.*`` / ``gitlab.*`` tools only (no EAKG).
    - ``mode == "plan"``: read-only subset only (no mutating tools).
    """
    role_scopes = ROLE_SCOPES.get(role, frozenset()) if role is not None else None
    requested_set = frozenset(requested_tools) if requested_tools is not None else None
    out: list[str] = []
    for name in names:
        if role_scopes is not None and not is_tool_allowed_for_scopes(name, role_scopes):
            continue
        if arm == "graph" and not is_graph_arm_tool(name):
            continue
        if arm == "direct_mcp" and not is_direct_mcp_tool(name):
            continue
        if arm in ("graph", "direct_mcp") or mode == "plan":
            if not is_read_only_tool_name(name):
                continue
        if requested_set is not None and name not in requested_set:
            continue
        out.append(name)
    return out

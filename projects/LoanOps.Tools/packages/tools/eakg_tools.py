"""EAKG discovery tools (search / explain / find / impact / describe / code)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from packages.common.providers.graph_store import AbstractGraphStore, GraphStoreError
from packages.common.scopes import EAKG_TOOL_NAMES
from packages.common.settings import Settings
from packages.eakg.engineering import search_code
from packages.eakg.learnings import LearningKind, search_learnings
from packages.eakg.past_experience import find_similar_issues
from packages.eakg.query import (
    describe_application,
    explain_capability,
    find_providers,
    impact_of_change,
    safe_application_id,
    search_capabilities,
)
from packages.tools.policy import ToolPolicyError

EAKG_TOOLS = EAKG_TOOL_NAMES


def _approved_only_rows(
    rows: list[dict[str, Any]], *, enabled: bool
) -> list[dict[str, Any]]:
    if not enabled:
        return rows
    return [r for r in rows if r.get("review_status") == "approved"]


async def dispatch_eakg_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    catalog_service: Any | None = None,
    settings: Settings,
    graph_store: AbstractGraphStore | None = None,
) -> str:
    """Run EAKG query tools against the configured SPARQL graph store."""
    _ = catalog_service  # retained for call-site compatibility; unused (ADR-026)
    if name not in EAKG_TOOLS:
        raise ToolPolicyError(f"Unknown EAKG tool: {name}")

    store = graph_store
    if store is None:
        from packages.common.providers.factory import get_graph_store

        store = get_graph_store()

    ns = settings.capability_kg.namespace
    approved_only = bool(settings.capability_kg.approved_only)
    try:
        if name == "search_capabilities":
            rows = await search_capabilities(
                store,
                str(arguments.get("query") or ""),
                namespace=ns,
                limit=int(arguments.get("limit") or 15),
            )
            rows = _approved_only_rows(rows, enabled=approved_only)
            return json.dumps(rows, indent=2)
        if name == "explain_capability":
            row = await explain_capability(
                store,
                str(arguments.get("capability_id") or ""),
                namespace=ns,
            )
            if row is not None and approved_only and row.get("review_status") != "approved":
                row = None
            return json.dumps(row or {"error": "not found"}, indent=2)
        if name == "find_providers":
            rows = await find_providers(
                store, str(arguments.get("query") or ""), namespace=ns
            )
            rows = _approved_only_rows(rows, enabled=approved_only)
            return json.dumps(rows, indent=2)
        if name == "impact_of_change":
            rows = await impact_of_change(
                store, str(arguments.get("target") or ""), namespace=ns
            )
            rows = _approved_only_rows(rows, enabled=approved_only)
            return json.dumps(rows, indent=2)
        if name == "describe_application":
            app_raw = safe_application_id(str(arguments.get("application_id") or ""))
            if app_raw is None:
                return json.dumps(
                    {"error": "application_id required (alphanumeric / ._- only)"}
                )
            app_id: str = app_raw
            from packages.eakg.runtime import eakg_runtime

            _reg, shard, _arts = eakg_runtime(settings)

            def _load_iface() -> Any:
                return shard.read_interface(app_id)

            row = await describe_application(
                store,
                app_id,
                namespace=ns,
                interface_fallback=_load_iface,
            )
            return json.dumps(row, indent=2)
        if name == "search_code":
            code_raw = safe_application_id(str(arguments.get("application_id") or ""))
            if code_raw is None:
                return json.dumps(
                    {"error": "application_id required (alphanumeric / ._- only)"}
                )
            code_app: str = code_raw
            from packages.eakg.runtime import eakg_runtime

            _reg, shard, _arts = eakg_runtime(settings)
            eng_path = shard.engineering_dir(code_app) / "graph.json"
            row = await asyncio.to_thread(
                search_code,
                code_app,
                str(arguments.get("query") or ""),
                engineering_graph_path=eng_path,
                limit=int(arguments.get("limit") or 20),
            )
            return json.dumps(row, indent=2)
        if name == "find_similar_issues":
            cap_arg = arguments.get("capability_id")
            res = await find_similar_issues(
                str(arguments.get("query") or ""),
                graph_store=store,
                capability_id=str(cap_arg) if cap_arg else None,
                top_k=int(arguments.get("top_k") or 5),
                include_open=bool(arguments.get("include_open", False)),
                include_standalone_mrs=bool(arguments.get("include_standalone_mrs", False)),
            )
            return json.dumps(res.to_dict(), indent=2)
        if name == "search_learnings":
            raw_kind = arguments.get("kind")
            kind_map: dict[str, LearningKind] = {
                "general": "general",
                "fix": "fix",
                "decision": "decision",
            }
            kind_val: LearningKind | None = (
                kind_map.get(raw_kind) if isinstance(raw_kind, str) else None
            )
            cap_arg = arguments.get("capability_id")
            repo_arg = arguments.get("repository_id")
            learn_res = await search_learnings(
                str(arguments.get("query") or ""),
                graph_store=store,
                kind=kind_val,
                repository_id=str(repo_arg) if repo_arg else None,
                capability_id=str(cap_arg) if cap_arg else None,
                include_unapproved=bool(arguments.get("include_unapproved", False)),
                top_k=int(arguments.get("top_k") or 5),
            )
            return json.dumps(learn_res.model_dump(mode="json"), indent=2)
    except GraphStoreError as exc:
        raise ToolPolicyError(f"graph store unavailable: {exc}") from exc
    raise ToolPolicyError(f"Unknown EAKG tool: {name}")

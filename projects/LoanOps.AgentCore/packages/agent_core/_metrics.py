"""Token, latency, and USD cost accounting for arm comparisons (ADR-042)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from packages.common.schemas import PriceRates, ToolCallItem, TurnMetrics
from packages.common.scopes import EAKG_TOOL_NAMES


def aggregate_usage(
    *,
    token_usage: dict[str, int] | None = None,
    llm_calls: Sequence[Any] | None = None,
) -> tuple[int | None, int | None, int | None]:
    """Return ``(prompt_tokens, completion_tokens, total_tokens)`` or Nones when unavailable."""
    if llm_calls:
        has_any = False
        prompt_sum = 0
        comp_sum = 0
        for call in llm_calls:
            p = getattr(call, "prompt_tokens", None)
            c = getattr(call, "completion_tokens", None)
            if p is not None or c is not None:
                pv = int(p or 0)
                cv = int(c or 0)
                if pv > 0 or cv > 0:
                    has_any = True
                prompt_sum += pv
                comp_sum += cv
        if has_any:
            return prompt_sum, comp_sum, prompt_sum + comp_sum

    if token_usage:
        p_raw = token_usage.get("prompt_tokens", token_usage.get("prompt"))
        c_raw = token_usage.get("completion_tokens", token_usage.get("completion"))
        t_raw = token_usage.get("total_tokens", token_usage.get("total"))
        if p_raw is not None or c_raw is not None or t_raw is not None:
            pv = int(p_raw or 0)
            cv = int(c_raw or 0)
            tv = int(t_raw) if t_raw is not None else (pv + cv)
            if pv > 0 or cv > 0 or tv > 0:
                return pv, cv, tv

    return None, None, None


def estimate_cost_usd(
    *,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    price_rates: PriceRates | None,
) -> tuple[float | None, bool]:
    """Estimate USD cost from editable $/1M rates. Never fakes ``0.0`` when unavailable."""
    if (
        prompt_tokens is None
        or completion_tokens is None
        or price_rates is None
        or price_rates.input_per_1m is None
        or price_rates.output_per_1m is None
    ):
        return None, False
    cost = (
        prompt_tokens * price_rates.input_per_1m
        + completion_tokens * price_rates.output_per_1m
    ) / 1_000_000.0
    return round(cost, 6), True


def compute_turn_metrics(
    *,
    arm: str,
    mode: str,
    elapsed_ms: float,
    tool_calls: Sequence[ToolCallItem],
    token_usage: dict[str, int] | None = None,
    llm_calls: Sequence[Any] | None = None,
    price_rates: PriceRates | None = None,
) -> TurnMetrics:
    """Build ``TurnMetrics`` for an agent turn."""
    prompt_t, comp_t, total_t = aggregate_usage(
        token_usage=token_usage,
        llm_calls=llm_calls,
    )
    est_usd, has_cost = estimate_cost_usd(
        prompt_tokens=prompt_t,
        completion_tokens=comp_t,
        price_rates=price_rates,
    )
    tools_used = [tc.name for tc in tool_calls]
    server_ids: list[str] = []
    for tc in tool_calls:
        sid = tc.attributes.get("server_id")
        if isinstance(sid, str) and sid and sid not in server_ids:
            server_ids.append(sid)
        elif tc.name.startswith("jira.") and "jira" not in server_ids:
            server_ids.append("jira")
        elif tc.name.startswith("gitlab.") and "gitlab" not in server_ids:
            server_ids.append("gitlab")
    graph_queries = sum(1 for name in tools_used if name in EAKG_TOOL_NAMES)
    return TurnMetrics(
        arm=arm,
        mode=mode,
        elapsed_ms=round(elapsed_ms, 2),
        prompt_tokens=prompt_t,
        completion_tokens=comp_t,
        total_tokens=total_t,
        tool_round_trips=len(tool_calls),
        graph_query_count=graph_queries,
        tools_used=tools_used,
        mcp_server_ids=server_ids,
        estimated_cost_usd=est_usd,
        cost_status="computed" if has_cost else "unavailable",
        usage_status="available" if total_t is not None else "unavailable",
    )

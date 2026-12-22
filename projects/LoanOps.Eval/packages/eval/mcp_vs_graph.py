"""Replayable eval harness comparing EAKG Graph vs live DirectMCP (ADR-042).

Does NOT replace ``run_eakg_token_benchmark`` in ``benchmarks.py``.
Winner per metric is reported ONLY when both arms succeeded; otherwise ``incomplete``.
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any, Literal

from packages.agent_core import run_agent_turn
from packages.common.providers import ChatProvider, PromptStoreProvider, ToolsClientProvider
from packages.common.schemas import AgentTurnOutput, PriceRates
from pydantic import BaseModel, Field


class GoldenArmTask(BaseModel):
    """A task answerable in principle by both Graph and DirectMCP arms."""

    id: str
    prompt: str
    mode: Literal["auto", "plan", "analyze"] = "analyze"
    expected_keys: list[str] = Field(default_factory=list)
    expected_citation_prefixes: list[str] = Field(default_factory=list)


class ArmRunRecord(BaseModel):
    """Result and metrics for a single arm on a single task."""

    arm: Literal["graph", "direct_mcp"]
    succeeded: bool
    matched_keys: list[str] = Field(default_factory=list)
    missing_keys: list[str] = Field(default_factory=list)
    has_expected_citation: bool = False
    error: str | None = None
    elapsed_ms: float = 0.0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    estimated_cost_usd: float | None = None
    cost_status: Literal["computed", "unavailable"] = "unavailable"
    usage_status: Literal["available", "unavailable"] = "unavailable"
    tool_round_trips: int = 0
    graph_query_count: int = 0
    tools_used: list[str] = Field(default_factory=list)
    mcp_server_ids: list[str] = Field(default_factory=list)


class TaskComparison(BaseModel):
    """Side-by-side comparison of both arms for one task."""

    task_id: str
    prompt: str
    graph: ArmRunRecord
    direct_mcp: ArmRunRecord
    latency_winner: str = "incomplete"
    tokens_winner: str = "incomplete"
    cost_winner: str = "incomplete"


class ArmSummary(BaseModel):
    """Aggregate summary across tasks for one arm."""

    arm: Literal["graph", "direct_mcp"]
    task_count: int
    success_count: int
    success_rate: float
    mean_latency_ms: float | None = None
    median_latency_ms: float | None = None
    mean_tokens: float | None = None
    mean_cost_usd: float | None = None


class ArmComparisonReport(BaseModel):
    """Full replayable comparison report."""

    tasks: list[TaskComparison]
    graph_summary: ArmSummary
    direct_mcp_summary: ArmSummary


def _resolve_golden_path(path: str | Path) -> Path:
    """Resolve golden JSONL from CWD or by walking up from this package."""
    p = Path(path)
    if p.is_file():
        return p
    if not p.is_absolute():
        for parent in Path(__file__).resolve().parents:
            candidate = parent / p
            if candidate.is_file():
                return candidate
            alt = parent / "data" / "mcp_vs_graph_golden.jsonl"
            if alt.is_file():
                return alt
    raise FileNotFoundError(f"Golden arm tasks not found: {path}")


def load_golden_arm_tasks(path: str | Path = "data/mcp_vs_graph_golden.jsonl") -> list[GoldenArmTask]:
    """Load golden tasks from JSONL."""
    p = _resolve_golden_path(path)
    items: list[GoldenArmTask] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        items.append(GoldenArmTask.model_validate(json.loads(raw)))
    return items


def _score_output(task: GoldenArmTask, output: AgentTurnOutput, arm: Literal["graph", "direct_mcp"]) -> ArmRunRecord:
    text = f"{output.answer}\n" + "\n".join(c.source for c in output.citations)
    haystack = text.lower()
    matched = [k for k in task.expected_keys if k.lower() in haystack]
    missing = [k for k in task.expected_keys if k.lower() not in haystack]

    if task.expected_citation_prefixes:
        has_cit = any(
            any(c.source.startswith(pref) for pref in task.expected_citation_prefixes)
            for c in output.citations
        )
    else:
        has_cit = len(output.citations) > 0

    succeeded = bool(output.answer) and not output.refusal and not missing and has_cit
    m = output.metrics
    return ArmRunRecord(
        arm=arm,
        succeeded=succeeded,
        matched_keys=matched,
        missing_keys=missing,
        has_expected_citation=has_cit,
        error=output.refusal,
        elapsed_ms=m.elapsed_ms if m else 0.0,
        prompt_tokens=m.prompt_tokens if m else None,
        completion_tokens=m.completion_tokens if m else None,
        total_tokens=m.total_tokens if m else None,
        estimated_cost_usd=m.estimated_cost_usd if m else None,
        cost_status=m.cost_status if m else "unavailable",
        usage_status=m.usage_status if m else "unavailable",
        tool_round_trips=m.tool_round_trips if m else len(output.tool_calls),
        graph_query_count=m.graph_query_count if m else 0,
        tools_used=list(m.tools_used) if m else [tc.name for tc in output.tool_calls],
        mcp_server_ids=list(m.mcp_server_ids) if m else [],
    )


def _winner_lower_is_better(
    graph_rec: ArmRunRecord,
    direct_rec: ArmRunRecord,
    graph_val: float | int | None,
    direct_val: float | int | None,
) -> str:
    if not (graph_rec.succeeded and direct_rec.succeeded):
        return "incomplete"
    if graph_val is None or direct_val is None:
        return "unavailable"
    if graph_val < direct_val:
        return "graph"
    if direct_val < graph_val:
        return "direct_mcp"
    return "tie"


def _summarize(arm: Literal["graph", "direct_mcp"], records: list[ArmRunRecord]) -> ArmSummary:
    n = len(records)
    succ = sum(1 for r in records if r.succeeded)
    latencies = [r.elapsed_ms for r in records]
    tokens = [float(r.total_tokens) for r in records if r.total_tokens is not None]
    costs = [r.estimated_cost_usd for r in records if r.estimated_cost_usd is not None]
    return ArmSummary(
        arm=arm,
        task_count=n,
        success_count=succ,
        success_rate=round(succ / n, 4) if n else 0.0,
        mean_latency_ms=round(statistics.mean(latencies), 2) if latencies else None,
        median_latency_ms=round(statistics.median(latencies), 2) if latencies else None,
        mean_tokens=round(statistics.mean(tokens), 2) if tokens else None,
        mean_cost_usd=round(statistics.mean(costs), 6) if costs else None,
    )


async def run_mcp_vs_graph_eval(
    tasks: list[GoldenArmTask],
    *,
    chat_provider: ChatProvider,
    tools_client: ToolsClientProvider,
    prompt_store: PromptStoreProvider,
    role: str = "dev",
    price_rates: PriceRates | None = None,
) -> ArmComparisonReport:
    """Run each task isolated on both Graph and DirectMCP arms."""
    comparisons: list[TaskComparison] = []
    for task in tasks:
        arm_records: dict[Literal["graph", "direct_mcp"], ArmRunRecord] = {}
        for arm in ("graph", "direct_mcp"):
            arm_lit: Literal["graph", "direct_mcp"] = arm
            try:
                output = await run_agent_turn(
                    prompt=task.prompt,
                    chat_provider=chat_provider,
                    tools_client=tools_client,
                    prompt_store=prompt_store,
                    history=None,  # strictly isolated
                    mode=task.mode,
                    arm=arm_lit,
                    role=role,
                    price_rates=price_rates,
                )
                arm_records[arm_lit] = _score_output(task, output, arm_lit)
            except Exception as exc:  # noqa: BLE001
                arm_records[arm_lit] = ArmRunRecord(
                    arm=arm_lit,
                    succeeded=False,
                    missing_keys=list(task.expected_keys),
                    error=str(exc),
                )
        g = arm_records["graph"]
        d = arm_records["direct_mcp"]
        comparisons.append(
            TaskComparison(
                task_id=task.id,
                prompt=task.prompt,
                graph=g,
                direct_mcp=d,
                latency_winner=_winner_lower_is_better(g, d, g.elapsed_ms, d.elapsed_ms),
                tokens_winner=_winner_lower_is_better(g, d, g.total_tokens, d.total_tokens),
                cost_winner=_winner_lower_is_better(g, d, g.estimated_cost_usd, d.estimated_cost_usd),
            )
        )
    return ArmComparisonReport(
        tasks=comparisons,
        graph_summary=_summarize("graph", [c.graph for c in comparisons]),
        direct_mcp_summary=_summarize("direct_mcp", [c.direct_mcp for c in comparisons]),
    )


def render_markdown_report(report: ArmComparisonReport) -> str:
    """Render a stakeholder-friendly Markdown table and summary."""
    lines = [
        "# Live DirectMCP vs EAKG Graph Comparison",
        "",
        "| Task | Graph OK | DirectMCP OK | Graph ms | DirectMCP ms | Latency Winner | Graph tok | DirectMCP tok | Tokens Winner | Graph USD | DirectMCP USD | Cost Winner |",
        "|------|----------|--------------|----------|--------------|----------------|-----------|---------------|---------------|-----------|---------------|-------------|",
    ]

    def _fmt(val: Any) -> str:
        return "unavailable" if val is None else str(val)

    for c in report.tasks:
        lines.append(
            f"| {c.task_id} | {c.graph.succeeded} | {c.direct_mcp.succeeded} | "
            f"{c.graph.elapsed_ms:.1f} | {c.direct_mcp.elapsed_ms:.1f} | {c.latency_winner} | "
            f"{_fmt(c.graph.total_tokens)} | {_fmt(c.direct_mcp.total_tokens)} | {c.tokens_winner} | "
            f"{_fmt(c.graph.estimated_cost_usd)} | {_fmt(c.direct_mcp.estimated_cost_usd)} | {c.cost_winner} |"
        )
    lines.extend(
        [
            "",
            "## Summary",
            "",
            "| Arm | Success | Mean ms | Median ms | Mean Tokens | Mean USD |",
            "|-----|---------|---------|-----------|-------------|----------|",
            f"| graph | {report.graph_summary.success_count}/{report.graph_summary.task_count} ({report.graph_summary.success_rate:.0%}) | "
            f"{_fmt(report.graph_summary.mean_latency_ms)} | {_fmt(report.graph_summary.median_latency_ms)} | "
            f"{_fmt(report.graph_summary.mean_tokens)} | {_fmt(report.graph_summary.mean_cost_usd)} |",
            f"| direct_mcp | {report.direct_mcp_summary.success_count}/{report.direct_mcp_summary.task_count} ({report.direct_mcp_summary.success_rate:.0%}) | "
            f"{_fmt(report.direct_mcp_summary.mean_latency_ms)} | {_fmt(report.direct_mcp_summary.median_latency_ms)} | "
            f"{_fmt(report.direct_mcp_summary.mean_tokens)} | {_fmt(report.direct_mcp_summary.mean_cost_usd)} |",
        ]
    )
    return "\n".join(lines)

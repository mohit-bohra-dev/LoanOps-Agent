"""Unit tests for ADR-042 arm routing, cost arithmetic, isolation, and eval harness."""

from __future__ import annotations

import asyncio
import json

import pytest
from packages.agent_core._metrics import compute_turn_metrics, estimate_cost_usd
from packages.common.providers.chat import LLMResponse, ToolCallRequest
from packages.common.providers.tools_client import (
    CompositeToolsClientProvider,
    ToolCall,
    ToolDescriptor,
    ToolResult,
    ToolsClientProvider,
)
from packages.common.schemas import PriceRates, ToolCallItem
from packages.common.scopes import filter_tools_for_arm_and_mode
from packages.eval.mcp_vs_graph import (
    load_golden_arm_tasks,
    render_markdown_report,
    run_mcp_vs_graph_eval,
)


class _StubPromptStore:
    async def get(self, name: str, version: str | None = None) -> str:
        return f"System prompt for {name}"

    async def get_prompt(self, name: str, version: str | None = None) -> str:
        return f"System prompt for {name}"

    async def list_prompts(self) -> list[str]:
        return ["agent.system"]

    async def health(self) -> object:
        return {"ok": True}


class _ArmAwareChat:
    """Fake chat provider that inspects offered tools and cites appropriately."""

    def __init__(self, *, report_usage: bool = True) -> None:
        self.offered_tools_seen: list[list[str]] = []
        self._report_usage = report_usage

    async def chat(
        self,
        messages: list[object],
        *,
        tools: list[object] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> LLMResponse:
        names = [getattr(t, "name", "") for t in (tools or [])]
        self.offered_tools_seen.append(names)
        call_idx = len(self.offered_tools_seen)
        usage = (
            {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}
            if self._report_usage
            else {}
        )
        if call_idx % 2 == 1 and names:
            chosen = "find_similar_issues" if "find_similar_issues" in names else names[0]
            return LLMResponse(
                content="",
                tool_calls=[ToolCallRequest(name=chosen, arguments={"query": "ESC-101"})],
                usage=usage,
                model="fake-model",
            )
        cite_tool = "find_similar_issues" if "find_similar_issues" in names else "jira.get_issue"
        payload = {
            "answer": "Found ticket ESC-101 and MR !17 (FEE-204, LS-305, ESC-102, ESC-109).",
            "citations": [{"id": 1, "source": f"tool:{cite_tool}", "snippet": "match"}],
            "confidence": 0.9,
            "refusal": None,
            "requires_human_approval": True,
        }
        return LLMResponse(
            content=json.dumps(payload),
            usage=usage,
            model="fake-model",
        )

    async def health(self) -> object:
        return {"ok": True}


class _ServerStub(ToolsClientProvider):
    def __init__(self, tools: list[str], *, fail_with: str | None = None) -> None:
        self._tools = tools
        self._fail_with = fail_with
        self.calls: list[ToolCall] = []

    async def list_tools(self) -> list[str]:
        if self._fail_with:
            raise RuntimeError(self._fail_with)
        return list(self._tools)

    async def list_tool_descriptors(self) -> list[ToolDescriptor]:
        if self._fail_with:
            raise RuntimeError(self._fail_with)
        return [ToolDescriptor(name=t, description=f"d:{t}") for t in self._tools]

    async def call(self, tool: ToolCall) -> ToolResult:
        if self._fail_with:
            raise RuntimeError(self._fail_with)
        self.calls.append(tool)
        return ToolResult(tool_name=tool.tool_name, success=True, data={"text": "ESC-101 ok"})


def test_filter_tools_for_arms_and_plan_mode() -> None:
    universe = [
        "search_capabilities",
        "find_similar_issues",
        "jira.get_issue",
        "jira.create_issue",
        "gitlab.get_merge_request",
        "search_docs",
    ]
    graph = filter_tools_for_arm_and_mode(universe, role="dev", arm="graph", mode="analyze")
    assert graph == ["search_capabilities", "find_similar_issues"]

    direct = filter_tools_for_arm_and_mode(universe, role="dev", arm="direct_mcp", mode="analyze")
    assert direct == ["jira.get_issue", "gitlab.get_merge_request"]

    pm_direct = filter_tools_for_arm_and_mode(universe, role="pm", arm="direct_mcp", mode="analyze")
    assert pm_direct == ["jira.get_issue"]

    plan = filter_tools_for_arm_and_mode(universe, role="dev", arm="default", mode="plan")
    assert "jira.create_issue" not in plan

    # camelCase mutating verbs must be blocked; getMergeRequest stays allowed
    camel = [
        "jira.createIssue",
        "jira.updateTicket",
        "jira.deleteComment",
        "gitlab.mergeMR",
        "gitlab.getMergeRequest",
    ]
    assert filter_tools_for_arm_and_mode(camel, role="dev", arm="direct_mcp", mode="analyze") == [
        "gitlab.getMergeRequest"
    ]

    # default arm with system role must never expose jira.*/gitlab.*
    assert filter_tools_for_arm_and_mode(
        ["find_similar_issues", "jira.get_issue", "gitlab.get_merge_request"],
        role="system",
        arm="default",
        mode="auto",
    ) == ["find_similar_issues"]


@pytest.mark.asyncio
async def test_direct_mcp_empty_or_system_role_fails_closed() -> None:
    tasks = load_golden_arm_tasks("data/mcp_vs_graph_golden.jsonl")
    comp = CompositeToolsClientProvider(
        {
            "loanops": _ServerStub(["find_similar_issues"]),
            "jira": _ServerStub(["get_issue"]),
        }
    )
    chat = _ArmAwareChat(report_usage=True)
    report = await run_mcp_vs_graph_eval(
        tasks[:1],
        chat_provider=chat,  # type: ignore[arg-type]
        tools_client=comp,
        prompt_store=_StubPromptStore(),  # type: ignore[arg-type]
        role="system",
    )
    assert report.tasks[0].direct_mcp.succeeded is False
    assert "directmcp unavailable" in (report.tasks[0].direct_mcp.error or "").lower()
    assert "role='system'" in (report.tasks[0].direct_mcp.error or "").lower()
    assert report.tasks[0].latency_winner == "incomplete"


def test_cost_arithmetic_and_unavailable_handling() -> None:
    est, ok = estimate_cost_usd(
        prompt_tokens=1000,
        completion_tokens=500,
        price_rates=PriceRates(input_per_1m=2.0, output_per_1m=10.0),
    )
    assert ok is True
    assert est == pytest.approx(0.007, abs=1e-9)

    missing_rates, ok2 = estimate_cost_usd(
        prompt_tokens=1000,
        completion_tokens=500,
        price_rates=None,
    )
    assert ok2 is False
    assert missing_rates is None

    m = compute_turn_metrics(
        arm="graph",
        mode="analyze",
        elapsed_ms=42.5,
        tool_calls=[ToolCallItem(name="find_similar_issues", args={}, result_summary="ok")],
        token_usage={},
        price_rates=PriceRates(input_per_1m=2.0, output_per_1m=10.0),
    )
    assert m.usage_status == "unavailable"
    assert m.cost_status == "unavailable"
    assert m.estimated_cost_usd is None
    assert m.graph_query_count == 1


@pytest.mark.asyncio
async def test_eval_harness_runs_both_arms_and_renders_report() -> None:
    tasks = load_golden_arm_tasks("data/mcp_vs_graph_golden.jsonl")
    assert len(tasks) == 5

    comp = CompositeToolsClientProvider(
        {
            "loanops": _ServerStub(["find_similar_issues", "search_capabilities"]),
            "jira": _ServerStub(["get_issue"]),
            "gitlab": _ServerStub(["get_merge_request"]),
        }
    )
    chat = _ArmAwareChat(report_usage=True)
    report = await run_mcp_vs_graph_eval(
        tasks[:2],
        chat_provider=chat,  # type: ignore[arg-type]
        tools_client=comp,
        prompt_store=_StubPromptStore(),  # type: ignore[arg-type]
        role="dev",
        price_rates=PriceRates(input_per_1m=1.0, output_per_1m=2.0),
    )
    assert report.graph_summary.success_count == 2
    assert report.direct_mcp_summary.success_count == 2
    assert all(c.tokens_winner in {"graph", "direct_mcp", "tie"} for c in report.tasks)
    md = render_markdown_report(report)
    assert "Live DirectMCP vs EAKG Graph Comparison" in md


@pytest.mark.asyncio
async def test_direct_mcp_fail_closed_marks_incomplete() -> None:
    tasks = load_golden_arm_tasks("data/mcp_vs_graph_golden.jsonl")
    comp = CompositeToolsClientProvider(
        {
            "loanops": _ServerStub(["find_similar_issues"]),
            "jira": _ServerStub(["get_issue"], fail_with="connection refused"),
        },
        fail_closed_servers=frozenset({"jira"}),
    )
    chat = _ArmAwareChat(report_usage=False)
    report = await run_mcp_vs_graph_eval(
        tasks[:1],
        chat_provider=chat,  # type: ignore[arg-type]
        tools_client=comp,
        prompt_store=_StubPromptStore(),  # type: ignore[arg-type]
        role="dev",
    )
    assert report.tasks[0].direct_mcp.succeeded is False
    assert "unavailable" in (report.tasks[0].direct_mcp.error or "").lower()
    assert report.tasks[0].latency_winner == "incomplete"
    assert report.tasks[0].cost_winner == "incomplete"
    assert report.tasks[0].graph.cost_status == "unavailable"


@pytest.mark.asyncio
async def test_concurrent_compare_isolation() -> None:
    loanops = _ServerStub(["find_similar_issues"])
    jira = _ServerStub(["get_issue"])
    comp = CompositeToolsClientProvider({"loanops": loanops, "jira": jira})
    chat_g = _ArmAwareChat(report_usage=True)
    chat_d = _ArmAwareChat(report_usage=True)
    tasks = load_golden_arm_tasks("data/mcp_vs_graph_golden.jsonl")

    res_g, res_d = await asyncio.gather(
        run_mcp_vs_graph_eval(
            tasks[:1],
            chat_provider=chat_g,  # type: ignore[arg-type]
            tools_client=comp,
            prompt_store=_StubPromptStore(),  # type: ignore[arg-type]
            role="dev",
        ),
        run_mcp_vs_graph_eval(
            tasks[:1],
            chat_provider=chat_d,  # type: ignore[arg-type]
            tools_client=comp,
            prompt_store=_StubPromptStore(),  # type: ignore[arg-type]
            role="dev",
        ),
    )
    assert res_g.tasks[0].graph.graph_query_count >= 1
    assert res_d.tasks[0].direct_mcp.graph_query_count == 0

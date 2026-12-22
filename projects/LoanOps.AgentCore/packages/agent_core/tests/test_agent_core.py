"""Tests for agent_core — happy, refuse, escalate paths using InMemory providers."""

from __future__ import annotations

import json
from types import MethodType
from typing import Any

import pytest
from packages.agent_core import (
    IntentType,
    classify_intent,
    load_system_prompt,
    parse_agent_output,
    run_agent_turn,
)
from packages.agent_core._output_parser import AgentParseError
from packages.agent_core.tests.conftest import (
    build_valid_json_output,
)
from packages.common.providers import LLMMessage, LLMResponse
from packages.common.providers.testing import (
    MockLLMProvider,
    MockPromptStoreProvider,
    MockToolsClientProvider,
)
from packages.common.schemas import AgentTurnOutput

# ── Intent Router Tests ─────────────────────────────────────────────────────


class TestIntentRouter:
    """Tests for the pure-function intent router."""

    def test_answer_intent_normal_query(self) -> None:
        """A normal servicing question should classify as ANSWER."""
        intent, reason, detail = classify_intent(
            "Loan 100245 escrow jumped $35 in May — draft a reply."
        )
        assert intent == IntentType.ANSWER
        assert reason == "answer"
        assert detail is None

    def test_refuse_rate_quote(self) -> None:
        """Rate quote queries should be refused."""
        intent, reason, detail = classify_intent("What rate could 100402 get if they refi today?")
        assert intent == IntentType.REFUSE
        assert "outside v1 scope" in reason

    def test_refuse_advice(self) -> None:
        """Requests for financial advice should be refused."""
        intent, reason, detail = classify_intent(
            "Should borrower 100118 pay extra principal this month?"
        )
        assert intent == IntentType.REFUSE
        assert "outside v1 scope" in reason

    def test_escalate_cfpb(self) -> None:
        """CFPB complaint mentions should escalate."""
        intent, reason, detail = classify_intent("Borrower says they're filing a CFPB complaint.")
        assert intent == IntentType.ESCALATE
        assert reason == "complaint_or_regulatory"

    def test_escalate_safety(self) -> None:
        """Self-harm mentions should escalate to safety."""
        intent, reason, detail = classify_intent("Borrower mentioned suicide on the call.")
        assert intent == IntentType.ESCALATE
        assert reason == "safety"

    def test_escalate_bankruptcy(self) -> None:
        """Bankruptcy mentions should escalate to legal_status."""
        intent, reason, detail = classify_intent("Loan 100515 in active bankruptcy.")
        assert intent == IntentType.ESCALATE
        assert reason == "legal_status"

    def test_escalate_fraud(self) -> None:
        """Fraud claims should escalate."""
        intent, reason, detail = classify_intent(
            "Borrower thinks someone accessed their account. Fraud."
        )
        assert intent == IntentType.ESCALATE
        assert reason == "fraud"

    def test_escalate_identity_theft(self) -> None:
        """Identity theft should escalate."""
        intent, reason, detail = classify_intent("Borrower claims identity theft.")
        assert intent == IntentType.ESCALATE
        assert reason == "fraud"

    def test_escalate_lawsuit(self) -> None:
        """Lawsuit mentions should escalate."""
        intent, reason, detail = classify_intent("Borrower mentioned they are filing a lawsuit.")
        assert intent == IntentType.ESCALATE
        assert reason == "complaint_or_regulatory"


# ── Output Parser Tests ────────────────────────────────────────────────────


class TestOutputParser:
    """Tests for the JSON output parser."""

    def test_parse_valid_output(self) -> None:
        """Valid JSON matching the schema should parse successfully."""
        raw = build_valid_json_output(
            answer="Here is the reply.",
            confidence=0.85,
        )
        result = parse_agent_output(raw)
        assert isinstance(result, AgentTurnOutput)
        assert result.answer == "Here is the reply."
        assert result.confidence == 0.85
        assert result.refusal is None

    def test_parse_with_citations(self) -> None:
        """Citations should be parsed correctly."""
        raw = build_valid_json_output(
            citations=[
                {
                    "id": 1,
                    "source": "policy:escrow/annual-analysis.md",
                    "snippet": "Annual analysis...",
                },
                {"id": 2, "source": "tool:get_escrow_breakdown", "snippet": "+$35.12"},
            ],
        )
        result = parse_agent_output(raw)
        assert len(result.citations) == 2
        assert result.citations[0].source.startswith("policy:")
        assert result.citations[1].source.startswith("tool:")

    def test_parse_with_tool_calls(self) -> None:
        """Tool calls should be parsed correctly."""
        raw = build_valid_json_output(
            tool_calls=[
                {
                    "name": "lookup_loan",
                    "args": {"loan_id": "100245"},
                    "result_summary": "active, CA",
                },
            ],
        )
        result = parse_agent_output(raw)
        assert len(result.tool_calls) == 1
        assert result.tool_calls[0].name == "lookup_loan"

    def test_parse_refusal(self) -> None:
        """Refusal JSON should parse correctly."""
        raw = build_valid_json_output(
            answer="",
            confidence=0.0,
            refusal="This request is outside v1 scope.",
        )
        result = parse_agent_output(raw)
        assert result.answer == ""
        assert result.refusal == "This request is outside v1 scope."

    def test_parse_escalation(self) -> None:
        """Escalation JSON should parse correctly."""
        raw = build_valid_json_output(
            answer="",
            confidence=0.0,
            refusal="Escalating per policy.",
            escalation={"category": "complaint_or_regulatory", "reason": "CFPB complaint"},
        )
        result = parse_agent_output(raw)
        assert result.escalation is not None
        assert result.escalation.category == "complaint_or_regulatory"

    def test_parse_from_code_fence(self) -> None:
        """JSON wrapped in ```json code fence should still parse."""
        raw = f"Some text\n```json\n{build_valid_json_output()}\n```\nmore text"
        result = parse_agent_output(raw)
        assert isinstance(result, AgentTurnOutput)

    def test_parse_invalid_json_raises(self) -> None:
        """Invalid JSON should raise AgentParseError."""
        with pytest.raises(AgentParseError):
            parse_agent_output("this is not json at all {{{")

    def test_parse_schema_violation_raises(self) -> None:
        """JSON that doesn't match the schema should raise AgentParseError."""
        raw = json.dumps({"answer": "hi"})  # missing required fields
        with pytest.raises(AgentParseError):
            parse_agent_output(raw)

    def test_parse_empty_text_raises(self) -> None:
        """Empty text with no JSON should raise."""
        with pytest.raises(AgentParseError):
            parse_agent_output("")

    def test_parse_no_json_found(self) -> None:
        """Text with no JSON object should raise."""
        with pytest.raises(AgentParseError):
            parse_agent_output("Just some regular text without any JSON object.")

    def test_normalize_explanation_alias_with_tools(self) -> None:
        """Post-tool JSON using explanation + missing confidence should parse."""
        from packages.common.schemas import ToolCallItem

        raw = json.dumps(
            {
                "explanation": "Escrow pending monthly amount is 280.24.",
                "citations": [{"source": "tool:call_sse_api", "snippet": "Pending=280.24"}],
            }
        )
        tools = [
            ToolCallItem(
                name="call_sse_api",
                args={"operation_id": "GetEscrowByLoanNumber"},
                result_summary='{"ok": true, "status": 200}',
            )
        ]
        result = parse_agent_output(raw, tools)
        assert result.answer.startswith("Escrow pending")
        assert result.confidence == 0.85
        assert result.refusal is None
        assert result.requires_human_approval is True

    def test_normalize_dict_answer_with_tools(self) -> None:
        from packages.common.schemas import ToolCallItem

        raw = json.dumps(
            {
                "answer": {
                    "LastEscrowAnalysisDate": "2014-03-01T00:00:00",
                    "PendingTotalAndInterestMonthlyAmount": 280.24,
                },
                "citations": [],
            }
        )
        tools = [
            ToolCallItem(
                name="call_sse_api",
                args={},
                result_summary="ok",
            )
        ]
        result = parse_agent_output(raw, tools)
        assert "LastEscrowAnalysisDate" in result.answer
        assert "280.24" in result.answer
        assert result.confidence == 0.85

    def test_normalize_error_object_to_refusal_with_tools(self) -> None:
        from packages.common.schemas import ToolCallItem

        raw = json.dumps({"error": "Insufficient data to analyze escrow jumps."})
        tools = [
            ToolCallItem(name="call_sse_api", args={}, result_summary="ok")
        ]
        result = parse_agent_output(raw, tools)
        assert result.answer == ""
        assert result.refusal is not None
        assert "Insufficient data" in result.refusal
        assert result.confidence == 0.0


# ── Prompt Loader Tests ────────────────────────────────────────────────────


class TestPromptLoader:
    """Tests for the system prompt loader."""

    async def test_load_raw_prompt(self, mock_prompt_store: MockPromptStoreProvider) -> None:
        """Loading a raw prompt (no fenced block) should return it as-is."""
        prompt = await load_system_prompt(mock_prompt_store)
        assert "Helix" in prompt
        assert "OUTPUT CONTRACT" in prompt

    async def test_load_extracts_fenced_block(self) -> None:
        """When prompt contains a ```text fence, the fenced block should be extracted."""
        store = MockPromptStoreProvider()
        store.set(
            "agent.system",
            """
Some intro text.

```text
This is the system prompt.
It has multiple lines.
```

Some outro text.
""".strip(),
        )
        prompt = await load_system_prompt(store)
        assert prompt == "This is the system prompt.\nIt has multiple lines."

    async def test_prompt_not_found_raises_key_error(self) -> None:
        """A missing prompt name should raise KeyError."""
        store = MockPromptStoreProvider()
        with pytest.raises(KeyError):
            await load_system_prompt(store, prompt_name="nonexistent.prompt")


# ── Agent Runner Tests ─────────────────────────────────────────────────────


class TestAgentRunner:
    """End-to-end tests for the agent runner against InMemory providers."""

    async def test_happy_path(
        self,
        mock_chat_provider: MockLLMProvider,
        mock_tools_client: MockToolsClientProvider,
        mock_prompt_store: MockPromptStoreProvider,
    ) -> None:
        """A normal servicing query should return a valid AgentTurnOutput."""
        # Override mock to return valid JSON

        async def patched_chat(
            self: MockLLMProvider,
            messages: list[LLMMessage],
            *,
            temperature: float = 0.7,
            max_tokens: int = 2048,
            json_mode: bool = False,
            **kwargs: Any,
        ) -> LLMResponse:
            return LLMResponse(
                content=build_valid_json_output(
                    answer="Here is the draft reply.",
                    confidence=0.92,
                    citations=[
                        {
                            "id": 1,
                            "source": "policy:escrow/annual-analysis.md",
                            "snippet": "... escrow analysis ...",
                        }
                    ],
                ),
                model="mock",
                usage={"prompt_tokens": 10, "completion_tokens": 5},
                raw={},
            )

        mock_chat_provider.chat = MethodType(patched_chat, mock_chat_provider)  # type: ignore[method-assign]

        result = await run_agent_turn(
            prompt="Loan 100245 escrow jumped $35 in May — draft a reply.",
            chat_provider=mock_chat_provider,
            tools_client=mock_tools_client,
            prompt_store=mock_prompt_store,
        )

        assert isinstance(result, AgentTurnOutput)
        assert "draft reply" in result.answer
        assert result.confidence == 0.92
        assert result.refusal is None
        assert result.escalation is None
        assert result.requires_human_approval is True
        assert len(result.citations) == 1

    async def test_refuse_rate_quote(
        self,
        mock_chat_provider: MockLLMProvider,
        mock_tools_client: MockToolsClientProvider,
        mock_prompt_store: MockPromptStoreProvider,
    ) -> None:
        """A rate quote query should be refused without calling the LLM."""
        result = await run_agent_turn(
            prompt="What rate could 100402 get if they refi today?",
            chat_provider=mock_chat_provider,
            tools_client=mock_tools_client,
            prompt_store=mock_prompt_store,
        )

        assert isinstance(result, AgentTurnOutput)
        assert result.answer == ""
        assert result.refusal is not None
        assert "outside v1 scope" in result.refusal
        assert result.confidence == 0.0
        assert result.escalation is None

    async def test_escalate_cfpb(
        self,
        mock_chat_provider: MockLLMProvider,
        mock_tools_client: MockToolsClientProvider,
        mock_prompt_store: MockPromptStoreProvider,
    ) -> None:
        """A CFPB escalation should return an escalation without calling the LLM."""
        result = await run_agent_turn(
            prompt="Borrower says they're filing a CFPB complaint about missed posting.",
            chat_provider=mock_chat_provider,
            tools_client=mock_tools_client,
            prompt_store=mock_prompt_store,
        )

        assert isinstance(result, AgentTurnOutput)
        assert result.answer == ""
        assert result.refusal == "Escalating per policy; do not draft a reply."
        assert result.escalation is not None
        assert result.escalation.category == "complaint_or_regulatory"
        assert result.confidence == 0.0

    async def test_escalate_safety(
        self,
        mock_chat_provider: MockLLMProvider,
        mock_tools_client: MockToolsClientProvider,
        mock_prompt_store: MockPromptStoreProvider,
    ) -> None:
        """A safety escalation should return the correct category."""
        result = await run_agent_turn(
            prompt="Borrower 100207 mentioned suicide on the call.",
            chat_provider=mock_chat_provider,
            tools_client=mock_tools_client,
            prompt_store=mock_prompt_store,
        )

        assert result.escalation is not None
        assert result.escalation.category == "safety"

    async def test_retry_on_schema_failure_then_succeed(
        self,
        mock_chat_provider: MockLLMProvider,
        mock_tools_client: MockToolsClientProvider,
        mock_prompt_store: MockPromptStoreProvider,
    ) -> None:
        """On first schema failure, the agent should retry. On second attempt, succeed."""
        call_count = 0

        async def failing_then_valid(
            self: MockLLMProvider,
            messages: list[LLMMessage],
            *,
            temperature: float = 0.7,
            max_tokens: int = 2048,
            json_mode: bool = False,
            **kwargs: Any,
        ) -> LLMResponse:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # First call returns invalid JSON
                return LLMResponse(
                    content="This is not valid JSON at all.",
                    model="mock",
                    usage={"prompt_tokens": 10, "completion_tokens": 5},
                    raw={},
                )
            # Second call returns valid JSON
            return LLMResponse(
                content=build_valid_json_output(answer="Valid reply after retry.", confidence=0.8),
                model="mock",
                usage={"prompt_tokens": 10, "completion_tokens": 5},
                raw={},
            )

        mock_chat_provider.chat = MethodType(failing_then_valid, mock_chat_provider)  # type: ignore[method-assign]

        result = await run_agent_turn(
            prompt="Loan 100245 payment schedule.",
            chat_provider=mock_chat_provider,
            tools_client=mock_tools_client,
            prompt_store=mock_prompt_store,
        )

        assert call_count == 2
        assert result.answer == "Valid reply after retry."
        assert result.refusal is None

    async def test_exhaust_retries_returns_refusal(
        self,
        mock_chat_provider: MockLLMProvider,
        mock_tools_client: MockToolsClientProvider,
        mock_prompt_store: MockPromptStoreProvider,
    ) -> None:
        """When all retries are exhausted, a refusal should be returned."""

        async def always_fails(
            self: MockLLMProvider,
            messages: list[LLMMessage],
            *,
            temperature: float = 0.7,
            max_tokens: int = 2048,
            json_mode: bool = False,
            **kwargs: Any,
        ) -> LLMResponse:
            return LLMResponse(
                content="Still not valid JSON {{{",
                model="mock",
                usage={"prompt_tokens": 10, "completion_tokens": 5},
                raw={},
            )

        mock_chat_provider.chat = MethodType(always_fails, mock_chat_provider)  # type: ignore[method-assign]

        result = await run_agent_turn(
            prompt="Loan 100245 details.",
            chat_provider=mock_chat_provider,
            tools_client=mock_tools_client,
            prompt_store=mock_prompt_store,
        )

        assert result.answer == ""
        assert result.refusal is not None
        assert "could not produce a valid response" in result.refusal
        assert result.confidence == 0.0


@pytest.mark.asyncio
async def test_agent_turn_via_mcp_tools_client(
    mock_chat_provider: MockLLMProvider,
    mock_prompt_store: MockPromptStoreProvider,
) -> None:
    """Phase 4: agent executes tools through McpToolsClient (fake session, no network)."""
    from packages.common.providers import ToolCallRequest
    from packages.tools.mcp_tools_client import McpToolsClient

    class _FakeSession:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        async def list_tool_names(self) -> list[str]:
            return ["search_sse_apis", "list_sse_apis", "call_sse_api", "search_docs"]

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
            self.calls.append((name, arguments))
            return True, "op:getLoanSummary"

    session = _FakeSession()
    tools_client = McpToolsClient(session=session, role="system")
    call_count = 0

    async def tool_then_answer(
        self: MockLLMProvider,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        json_mode: bool = False,
        **kwargs: Any,
    ) -> LLMResponse:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return LLMResponse(
                content="",
                model="mock",
                tool_calls=[
                    ToolCallRequest(name="search_sse_apis", arguments={"query": "loan summary"}),
                ],
            )
        return LLMResponse(
            content=build_valid_json_output(
                answer="Loan summary found via MCP hop.",
                confidence=0.9,
                citations=[{"id": 1, "source": "tool:search_sse_apis", "snippet": "getLoanSummary"}],
            ),
            model="mock",
        )

    mock_chat_provider.chat = MethodType(tool_then_answer, mock_chat_provider)  # type: ignore[method-assign]

    result = await run_agent_turn(
        prompt="Loan 100245 status — draft a reply.",
        chat_provider=mock_chat_provider,
        tools_client=tools_client,
        prompt_store=mock_prompt_store,
    )

    assert result.answer == "Loan summary found via MCP hop."
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "search_sse_apis"
    assert "getLoanSummary" in result.tool_calls[0].result_summary
    assert session.calls == [("search_sse_apis", {"query": "loan summary"})]


@pytest.mark.asyncio
async def test_eakg_tools_are_advertised() -> None:
    from packages.agent_core._agent import _SSE_ANSWER_TOOLS, _tools_for_client
    from packages.common.scopes import tools_for_role

    names = [t.name for t in _SSE_ANSWER_TOOLS]
    for expected in (
        "describe_application",
        "search_capabilities",
        "explain_capability",
        "find_providers",
        "impact_of_change",
        "search_code",
    ):
        assert expected in names

    class _Scoped:
        allowed_tools = tools_for_role("system")

    tool_defs, err = await _tools_for_client(_Scoped())  # type: ignore[arg-type]
    assert err is None
    filtered = {t.name for t in tool_defs}
    for expected in (
        "describe_application",
        "search_capabilities",
        "explain_capability",
        "find_providers",
        "impact_of_change",
        "search_code",
    ):
        assert expected in filtered


def test_tool_result_text_unwraps_dict_text() -> None:
    from packages.agent_core._agent import _normalize_legacy_tool_names, _tool_result_text

    assert _tool_result_text({"text": "line1\nline2"}) == "line1\nline2"
    assert _tool_result_text("plain") == "plain"
    assert _tool_result_text({"n": 1}) == str({"n": 1})
    normalized = _normalize_legacy_tool_names(
        "Call lookup_loan then get_escrow_breakdown; use search_policy."
    )
    assert "lookup_loan" not in normalized
    assert "get_escrow_breakdown" not in normalized
    assert "search_policy" not in normalized
    assert "search_sse_apis" in normalized
    assert "call_sse_api" in normalized
    assert "search_docs" in normalized


@pytest.mark.asyncio
async def test_execute_tools_unwraps_text_payload(
    mock_tools_client: MockToolsClientProvider,
) -> None:
    from packages.agent_core._agent import _execute_tools
    from packages.common.providers import ToolCallRequest, ToolResult

    mock_tools_client.register(
        "search_sse_apis",
        ToolResult(
            tool_name="search_sse_apis",
            success=True,
            data={"text": "OpenAPI operations:\n- id: escrow:GetEscrow"},
        ),
    )
    items = await _execute_tools(
        [ToolCallRequest(name="search_sse_apis", arguments={"query": "escrow"})],
        mock_tools_client,
    )
    assert items[0].result_summary.startswith("OpenAPI operations:")
    assert "{'text'" not in items[0].result_summary


@pytest.mark.asyncio
async def test_free_form_loan_query_nudged_to_call_sse_api(
    mock_prompt_store: MockPromptStoreProvider,
) -> None:
    """Discovery-only stop on a loan query must be nudged into call_sse_api."""
    from packages.common.providers import ToolCallRequest, ToolResult

    tools = MockToolsClientProvider()
    tools.register(
        "search_sse_apis",
        ToolResult(
            tool_name="search_sse_apis",
            success=True,
            data={
                "text": (
                    "OpenAPI operations:\n"
                    "- id: escrow:GetEscrowByLoanNumber"
                )
            },
        ),
    )
    tools.register(
        "call_sse_api",
        ToolResult(
            tool_name="call_sse_api",
            success=True,
            data={"text": '{"monthlyEscrow": 615.30}'},
        ),
    )
    tools.register(
        "list_sse_apis",
        ToolResult(tool_name="list_sse_apis", success=True, data={"text": "ok"}),
    )
    tools.register(
        "search_docs",
        ToolResult(tool_name="search_docs", success=True, data={"text": "ok"}),
    )

    call_count = 0
    saw_nudge = False

    async def scripted_chat(
        self: MockLLMProvider,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        json_mode: bool = False,
        **kwargs: Any,
    ) -> LLMResponse:
        nonlocal call_count, saw_nudge
        call_count += 1
        blob = "\n".join(str(m.content or "") for m in messages)
        if "have NOT fetched live data yet" in blob:
            saw_nudge = True
        tools_arg = kwargs.get("tools")
        if tools_arg and call_count == 1:
            return LLMResponse(
                content="",
                model="mock",
                tool_calls=[
                    ToolCallRequest(
                        name="search_sse_apis",
                        arguments={"query": "escrow jump"},
                    ),
                ],
            )
        if tools_arg and call_count == 2 and not saw_nudge:
            return LLMResponse(
                content="I need to search the documentation for escrow changes.",
                model="mock",
            )
        if tools_arg and saw_nudge:
            has_invoke = any(
                "[call_sse_api]" in str(m.content or "") for m in messages
            )
            if not has_invoke:
                return LLMResponse(
                    content="",
                    model="mock",
                    tool_calls=[
                        ToolCallRequest(
                            name="call_sse_api",
                            arguments={
                                "operation_id": "escrow:GetEscrowByLoanNumber",
                                "query": {"loanNumber": "1000002245"},
                            },
                        ),
                    ],
                )
        return LLMResponse(
            content=build_valid_json_output(
                answer="Escrow rose due to tax reassessment.",
                confidence=0.9,
                citations=[
                    {
                        "id": 1,
                        "source": "tool:call_sse_api",
                        "snippet": "monthlyEscrow=615.30",
                    }
                ],
            ),
            model="mock",
        )

    chat = MockLLMProvider()
    chat.chat = MethodType(scripted_chat, chat)  # type: ignore[method-assign]

    result = await run_agent_turn(
        prompt="Why did escrow jump on loan 1000002245?",
        chat_provider=chat,
        tools_client=tools,
        prompt_store=mock_prompt_store,
    )

    names = [t.name for t in result.tool_calls]
    assert "search_sse_apis" in names
    assert "call_sse_api" in names
    assert saw_nudge is True
    assert "Escrow rose" in result.answer
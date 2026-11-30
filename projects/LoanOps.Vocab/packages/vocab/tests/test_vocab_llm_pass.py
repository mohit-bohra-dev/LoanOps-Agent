"""Tests for optional quote-grounded LLM Pass extractor in Vocabulary Lab."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest
from apps.agent_api.main import app
from fastapi.testclient import TestClient
from packages.vocab.config_schema import CommonRunConfig, RunRequestConfig
from packages.vocab.extractors.llm_pass import LlmPassExtractor
from packages.vocab.models import DocumentSegment
from packages.vocab.orchestrator import ExtractionOrchestrator


class _FakeChatProvider:
    def __init__(self, payload: str, model: str = "fake-llm-v1") -> None:
        self._payload = payload
        self._model = model
        self.calls: list[dict[str, object]] = []

    async def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> SimpleNamespace:
        self.calls.append(
            {
                "prompt": prompt,
                "system": system,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "json_mode": json_mode,
            }
        )
        return SimpleNamespace(content=self._payload, model=self._model)


def _sample_segment() -> DocumentSegment:
    return DocumentSegment(
        doc_id="doc-escrow-1",
        segment_id="doc-escrow-1#s1",
        source_type="inline_text",
        title="Escrow Policy",
        section_key="escrow-shortage",
        text=(
            "An Escrow Shortage occurs when the projected minimum balance falls "
            "below the required cushion under RESPA Section 10."
        ),
    )


def test_llm_pass_extracts_grounded_terms_and_drops_ungrounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = json.dumps(
        {
            "items": [
                {
                    "label": "Escrow Shortage",
                    "kind": "concept",
                    "definition": "Projected minimum balance falls below the required cushion.",
                    "alt_labels": ["shortage"],
                    "quote": "Escrow Shortage occurs when the projected minimum balance",
                },
                {
                    "label": "Hallucinated Term",
                    "kind": "concept",
                    "definition": "Not in text.",
                    "quote": "This quote does not appear in the segment.",
                },
            ]
        }
    )
    fake = _FakeChatProvider(payload)
    monkeypatch.setattr("packages.vocab.extractors.llm_pass.get_chat_provider", lambda: fake)

    ext = LlmPassExtractor()
    health = ext.health_check()
    assert health.available is True
    assert ext.metadata().extractor_id == "llm_pass"

    mentions = ext.extract([_sample_segment()], {"require_quote_grounding": True})
    assert len(mentions) == 1
    m = mentions[0]
    assert m.surface_form == "Escrow Shortage"
    assert m.extractor_id == "llm_pass"
    assert m.quote == "Escrow Shortage occurs when the projected minimum balance"
    assert m.start_char >= 0
    assert m.end_char > m.start_char
    assert m.features["grounded"] is True
    assert m.features["llm_model"] == "fake-llm-v1"
    assert len(fake.calls) == 1


def test_llm_pass_respects_cancel_event(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeChatProvider('{"items": []}')
    monkeypatch.setattr("packages.vocab.extractors.llm_pass.get_chat_provider", lambda: fake)

    ev = threading.Event()
    ev.set()
    mentions = LlmPassExtractor().extract([_sample_segment()], {}, cancel_event=ev)
    assert mentions == []
    assert fake.calls == []


def test_llm_pass_orchestrator_hybrid_and_api_routes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = json.dumps(
        {
            "items": [
                {
                    "label": "RESPA Section 10",
                    "kind": "code",
                    "definition": "Federal regulation governing escrow cushions.",
                    "quote": "RESPA Section 10",
                }
            ]
        }
    )
    fake = _FakeChatProvider(payload)
    monkeypatch.setattr("packages.vocab.extractors.llm_pass.get_chat_provider", lambda: fake)

    orch = ExtractionOrchestrator()
    req = RunRequestConfig(
        selected_extractors=["regex_rules", "llm_pass"],
        common_config=CommonRunConfig(
            domain="escrow",
            source_types=["inline_text"],
            save_extraction_run=False,
        ),
        inline_texts=[
            {
                "doc_id": "doc-1",
                "title": "Escrow Policy",
                "text": _sample_segment().text,
            }
        ],
    )
    run, cands = orch.execute_run(req)
    assert run.status == "completed"
    assert any("llm_pass" in c.extractors for c in cands)

    client = TestClient(app)
    r_ext = client.get("/vocab/extractors")
    assert r_ext.status_code == 200
    ids = {e["extractor_id"] for e in r_ext.json()["extractors"]}
    assert "llm_pass" in ids

    r_run = client.post("/vocab/runs", json=req.model_dump())
    assert r_run.status_code == 200
    assert r_run.json()["candidate_count"] > 0

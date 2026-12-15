"""Tests for Cursor learning_session hook and capture_context helper."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType


def _load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_hook_and_capture_graceful_when_transcript_null(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[5]
    hook_mod = _load_module(
        "learning_session_hook",
        root / ".cursor" / "hooks" / "learning_session.py",
    )
    cap_mod = _load_module(
        "capture_context_script",
        root / ".cursor" / "skills" / "cursor-learning-workflow" / "scripts" / "capture_context.py",
    )

    # Hook handles transcript_path: null without failing closed
    res = hook_mod.handle_hook_event(
        "sessionStart",
        {"conversation_id": "conv-123", "transcript_path": None, "composer_mode": "agent"},
        workspace_root=tmp_path,
    )
    assert res["continue"] is True
    assert res["env"]["LOANOPS_SESSION_ID"] == "conv-123"
    assert (tmp_path / ".cursor" / "state" / "sessions" / "conv-123.json").exists()

    # Collect with null transcript_path emits transcript_available=False and note
    collected = cap_mod.collect_context(
        workspace_root=tmp_path,
        session_id="conv-123",
        extra_jira=["LOAN-555"],
        extra_mr=["!99"],
        test_output="Authorization: Bearer super_secret_token_12345\n2 passed",
    )
    assert collected["context"]["transcript_available"] is False
    assert "null" in collected["transcript_note"].lower()
    assert "super_secret_token_12345" not in collected["source_excerpts"]["test:run"]
    keys = {(r["kind"], r["key"]) for r in collected["context"]["references"]}
    assert ("jira", "LOAN-555") in keys
    assert ("merge_request", "!99") in keys


def test_capture_handles_malformed_jsonl_transcript(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[5]
    cap_mod = _load_module(
        "capture_context_script_malformed",
        root / ".cursor" / "skills" / "cursor-learning-workflow" / "scripts" / "capture_context.py",
    )
    transcript = tmp_path / "chat.jsonl"
    transcript.write_text(
        "not-valid-json\n"
        + json.dumps({"role": "user", "content": "Fix LOAN-777 and sk-1234567890abcdef"})
        + "\n",
        encoding="utf-8",
    )
    collected = cap_mod.collect_context(
        workspace_root=tmp_path,
        transcript_path=transcript,
    )
    assert collected["context"]["transcript_available"] is True
    text = collected["source_excerpts"]["transcript:user#L2"]
    assert "LOAN-777" in text
    assert "sk-1234567890abcdef" not in text
    assert any(r["key"] == "LOAN-777" for r in collected["context"]["references"])

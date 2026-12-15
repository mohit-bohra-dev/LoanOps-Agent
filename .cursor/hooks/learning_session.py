"""Cursor hook handler for LoanOps conversation-to-knowledge session tracking."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _run_git(args: list[str], cwd: Path) -> str:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return res.stdout.strip() if res.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _state_dir(workspace_root: Path) -> Path:
    path = workspace_root / ".cursor" / "state" / "sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def handle_hook_event(
    event: str,
    payload: dict[str, Any],
    *,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    """Persist session metadata safely without failing closed on missing transcripts."""
    roots = payload.get("workspace_roots") or []
    root = workspace_root or (Path(str(roots[0])) if roots else Path.cwd())
    conversation_id = str(
        payload.get("conversation_id") or payload.get("session_id") or "default"
    ).strip()
    safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in conversation_id) or "default"
    session_file = _state_dir(root) / f"{safe_id}.json"

    existing: dict[str, Any] = {}
    if session_file.exists():
        try:
            loaded = json.loads(session_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            existing = {}

    now = datetime.now(UTC).isoformat()
    transcript_path = payload.get("transcript_path")
    if transcript_path is None:
        transcript_path = existing.get("transcript_path")

    state: dict[str, Any] = {
        **existing,
        "conversation_id": conversation_id,
        "workspace_roots": roots or existing.get("workspace_roots", [str(root)]),
        "composer_mode": payload.get("composer_mode") or existing.get("composer_mode", ""),
        "transcript_path": transcript_path,
        "last_event": event,
        "updated_at": now,
    }
    state.setdefault("started_at", now)

    if event in ("sessionStart", "beforeSubmitPrompt"):
        branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], root)
        head_sha = _run_git(["rev-parse", "HEAD"], root)
        remote = _run_git(["config", "--get", "remote.origin.url"], root)
        if branch:
            state["branch"] = branch
        if head_sha:
            state["commit_sha"] = head_sha
        if remote:
            state["remote_url"] = remote

    session_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    out: dict[str, Any] = {"continue": True}
    if event == "sessionStart":
        out["env"] = {
            "LOANOPS_SESSION_ID": conversation_id,
            "LOANOPS_TRANSCRIPT_PATH": str(transcript_path or ""),
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LoanOps Cursor session hook")
    parser.add_argument("--event", required=True)
    args = parser.parse_args(argv)

    raw = sys.stdin.read().strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    result = handle_hook_event(args.event, payload)
    sys.stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

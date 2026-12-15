"""Local context collector and submitter for Cursor learning workflow."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_JIRA_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
_MR_RE = re.compile(r"(?:\bMR-(\d+)\b|!(\d+)\b)")
_URL_RE = re.compile(r"https?://[^\s)>\"']+")
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"\b(?:sk|ghp|gho|glpat|xoxb|xoxp)-[A-Za-z0-9_\-]{8,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (
        re.compile(
            r"(?im)^(\s*(?:[A-Z0-9_]*(?:PASSWORD|SECRET|TOKEN|API_KEY|PRIVATE_KEY)[A-Z0-9_]*)\s*[:=]\s*)(.+)$"
        ),
        r"\1[REDACTED]",
    ),
)


def redact_secrets(text: str) -> str:
    """Strip common token, password, and .env secret patterns."""
    cleaned = text
    for pattern, repl in _SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


def _run_git(args: list[str], cwd: Path) -> str:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return res.stdout.strip() if res.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _parse_transcript(transcript_path: Path | None) -> tuple[bool, dict[str, str], str]:
    """Read visible user/assistant text + tool calls from Cursor JSONL transcript."""
    if transcript_path is None or not str(transcript_path).strip():
        return False, {}, "transcript_path is null or not provided"
    if not transcript_path.exists():
        return False, {}, f"transcript_path does not exist: {transcript_path}"
    excerpts: dict[str, str] = {}
    lines_out: list[str] = []
    try:
        for idx, raw_line in enumerate(
            transcript_path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
        ):
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                obj = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            role = str(obj.get("role") or obj.get("type") or "").strip()
            content = obj.get("content") or obj.get("text") or ""
            if isinstance(content, list):
                text_parts = [
                    str(c.get("text", ""))
                    for c in content
                    if isinstance(c, dict) and c.get("type") == "text"
                ]
                content = "\n".join(p for p in text_parts if p)
            text = redact_secrets(str(content).strip())
            if role in ("user", "assistant", "tool") and text:
                key = f"transcript:{role}#L{idx}"
                excerpts[key] = text
                lines_out.append(f"[{role}] {text}")
    except OSError as exc:
        return False, {}, f"unable to read transcript: {exc}"
    if not excerpts:
        return False, {}, "transcript contained no readable user/assistant turns"
    return True, excerpts, ""


def _extract_references(
    texts: list[str],
    extra_jira: list[str],
    extra_mr: list[str],
) -> list[dict[str, str]]:
    refs: dict[tuple[str, str], dict[str, str]] = {}
    combined = "\n".join(texts)

    for key in [*extra_jira, *_JIRA_RE.findall(combined)]:
        k = key.strip().upper()
        if k:
            refs[("jira", k)] = {
                "kind": "jira",
                "key": k,
                "url": "",
                "title": "",
                "role": "referenced_in_session",
            }

    mr_matches = [
        f"!{m[0] or m[1]}" for m in _MR_RE.findall(combined) if (m[0] or m[1])
    ]
    for mr in [*extra_mr, *mr_matches]:
        k = mr.strip()
        if k:
            refs[("merge_request", k)] = {
                "kind": "merge_request",
                "key": k,
                "url": "",
                "title": "",
                "role": "referenced_in_session",
            }

    for url in _URL_RE.findall(combined):
        if "/merge_requests/" in url or "/pull/" in url:
            key = url.rstrip("/").split("/")[-1]
            refs[("merge_request", key)] = {
                "kind": "merge_request",
                "key": f"!{key}" if key.isdigit() else key,
                "url": url,
                "title": "",
                "role": "referenced_in_session",
            }
        elif "/browse/" in url:
            key = url.rstrip("/").split("/")[-1]
            refs[("jira", key)] = {
                "kind": "jira",
                "key": key,
                "url": url,
                "title": "",
                "role": "referenced_in_session",
            }
    return list(refs.values())


def collect_context(
    *,
    workspace_root: Path,
    session_id: str | None = None,
    transcript_path: Path | None = None,
    extra_jira: list[str] | None = None,
    extra_mr: list[str] | None = None,
    test_command: str = "",
    test_output: str = "",
) -> dict[str, Any]:
    """Gather git, session, reference, and transcript context safely."""
    sessions_dir = workspace_root / ".cursor" / "state" / "sessions"
    session_state: dict[str, Any] = {}
    if session_id and (sessions_dir / f"{session_id}.json").exists():
        try:
            session_state = json.loads(
                (sessions_dir / f"{session_id}.json").read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError):
            session_state = {}

    if transcript_path is None:
        raw_tp = session_state.get("transcript_path") or os.environ.get("LOANOPS_TRANSCRIPT_PATH")
        if raw_tp:
            transcript_path = Path(str(raw_tp))

    eff_session_id = (
        session_id
        or str(session_state.get("conversation_id") or os.environ.get("LOANOPS_SESSION_ID") or "")
    )
    branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], workspace_root)
    commit_sha = _run_git(["rev-parse", "HEAD"], workspace_root)
    remote_url = _run_git(["config", "--get", "remote.origin.url"], workspace_root)
    repo_id = workspace_root.name
    if remote_url:
        repo_id = remote_url.rstrip("/").split("/")[-1].removesuffix(".git") or repo_id

    changed_files = [
        line.strip()
        for line in _run_git(["diff", "--name-only", "HEAD"], workspace_root).splitlines()
        if line.strip()
    ]
    recent_commits = [
        redact_secrets(line.strip())
        for line in _run_git(["log", "-n", "5", "--oneline"], workspace_root).splitlines()
        if line.strip()
    ]

    transcript_ok, source_excerpts, transcript_note = _parse_transcript(transcript_path)
    if test_output:
        clean_test = redact_secrets(test_output)
        source_excerpts["test:run"] = clean_test

    evidence: list[dict[str, Any]] = []
    for fpath in changed_files[:20]:
        evidence.append(
            {
                "kind": "git_diff",
                "ref": commit_sha or "HEAD",
                "file_path": fpath,
                "commit_sha": commit_sha or None,
                "verified": False,
            }
        )
    if commit_sha:
        evidence.append(
            {
                "kind": "git_commit",
                "ref": commit_sha,
                "commit_sha": commit_sha,
                "verified": False,
            }
        )
    if test_command or test_output:
        digest = hashlib.sha256((test_output or test_command).encode("utf-8")).hexdigest()[:16]
        evidence.append(
            {
                "kind": "test_run",
                "ref": test_command or "test_run",
                "digest": digest,
                "verified": False,
            }
        )

    references = _extract_references(
        [branch, *recent_commits, *source_excerpts.values()],
        extra_jira or [],
        extra_mr or [],
    )

    return {
        "context": {
            "session_id": eff_session_id,
            "repository_id": repo_id,
            "branch": branch,
            "commit_sha": commit_sha,
            "captured_at": datetime.now(UTC).isoformat(),
            "submitted_by": "",
            "transcript_available": transcript_ok,
            "references": references,
        },
        "transcript_note": transcript_note,
        "recent_commits": recent_commits,
        "changed_files": changed_files,
        "evidence": evidence,
        "source_excerpts": source_excerpts,
    }


def submit_payload(
    *,
    payload_path: Path,
    api_url: str,
    api_key: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """POST developer-confirmed learning payload to LoanOps Agent API."""
    body = payload_path.read_text(encoding="utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-API-Key": api_key,
    }
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    req = urllib.request.Request(
        f"{api_url.rstrip('/')}/learnings/submissions",
        data=body.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))  # type: ignore[no-any-return]
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Connection failed: {exc.reason}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cursor learning context helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_collect = sub.add_parser("collect")
    p_collect.add_argument("--workspace", default=".")
    p_collect.add_argument("--session-id", default=None)
    p_collect.add_argument("--transcript-path", default=None)
    p_collect.add_argument("--jira", action="append", default=[])
    p_collect.add_argument("--mr", action="append", default=[])
    p_collect.add_argument("--test-command", default="")
    p_collect.add_argument("--test-output", default="")

    p_submit = sub.add_parser("submit")
    p_submit.add_argument("--payload", required=True)
    p_submit.add_argument("--api-url", default="http://127.0.0.1:8000")
    p_submit.add_argument("--api-key", default=os.environ.get("LOANOPS_API_KEY", ""))
    p_submit.add_argument("--idempotency-key", default=None)

    args = parser.parse_args(argv)
    if args.cmd == "collect":
        out = collect_context(
            workspace_root=Path(args.workspace).resolve(),
            session_id=args.session_id,
            transcript_path=Path(args.transcript_path) if args.transcript_path else None,
            extra_jira=args.jira,
            extra_mr=args.mr,
            test_command=args.test_command,
            test_output=args.test_output,
        )
        sys.stdout.write(json.dumps(out, indent=2) + "\n")
        return 0

    if not args.api_key:
        sys.stderr.write("Error: X-API-Key required (--api-key or LOANOPS_API_KEY)\n")
        return 2
    try:
        res = submit_payload(
            payload_path=Path(args.payload),
            api_url=args.api_url,
            api_key=args.api_key,
            idempotency_key=args.idempotency_key,
        )
        sys.stdout.write(json.dumps(res, indent=2) + "\n")
        return 0
    except RuntimeError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

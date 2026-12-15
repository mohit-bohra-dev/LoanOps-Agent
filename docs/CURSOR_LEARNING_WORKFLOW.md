# Cursor Agent Learning Workflow (ADR-040)

An approval-gated Conversation-to-Knowledge workflow connecting Cursor commands and hooks to LoanOps API, `EakgArtifactStore`, `GraphStore` (`namedGraph/learnings`), Knowledge Studio (`Learnings` tab), and the read-only MCP server (`search_learnings`).

## Prerequisites

- LoanOps Agent API running on `http://127.0.0.1:8000`
- LoanOps MCP Server running on `http://127.0.0.1:8001` (with `eakg.read` scope)
- Python 3.11+ available as `python` in Cursor's shell

## API Key Setup

Register distinct developer and steward keys via `POST /ontology/keys` (or `POST /mcp/keys`):

- Developer key (`ontology.review`): used by `capture_context.py submit` (set `LOANOPS_API_KEY` or pass `--api-key`).
- Steward key (`ontology.review` or `ontology.publish`): used in Knowledge Studio's `Learnings` tab by a **different** human reviewer.

## Cursor Hooks & Commands

- Hooks (`.cursor/hooks.json` + `.cursor/hooks/learning_session.py`): tracks session metadata, git branch/SHA, and `transcript_path` into gitignored `.cursor/state/sessions/<conversation_id>.json`. Never fails closed (`failClosed: false`) when transcripts are disabled or `null`.
- Commands (`.cursor/commands/`):
  - `/learn` — capture a general learning
  - `/learn-fix` — capture a bug-fix learning (symptom, investigation, failed approaches, root cause, fix, tests)
  - `/learn-decision` — capture an architectural decision (context, options, decision, consequences)
  - `/learn-search` — search approved learnings via MCP `search_learnings` (and `find_similar_issues`)

## Privacy, Evidence & Governance Guarantees

1. **Secret & PII scrubbing**: `capture_context.py` redacts tokens/keys/passwords locally, and `POST /learnings/*` runs secret redaction + `get_pii_provider()` before persistence.
2. **Evidence verification**: Verbatim transcript quotes are verified against `source_excerpts`; git/code/test evidence is structurally checked. LLM summaries without backing evidence are tagged `unverified_claims` / `hypothesis=True`.
3. **Developer confirmation gate**: `POST /learnings/submissions` returns `422` unless `developer_confirmed=true`.
4. **Steward approval**: New learnings enter `pending_review` and stay hidden from `search_learnings` (`include_unapproved=False`) until a distinct human steward approves them in Knowledge Studio (`Learnings` tab). Self-approval and AI/bot reviewers are blocked (`governance.py`).

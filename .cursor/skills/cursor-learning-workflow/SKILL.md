---
name: cursor-learning-workflow
description: Capture, verify, deduplicate, and submit developer-confirmed engineering learnings from Cursor sessions to LoanOps.
---

# Cursor Learning Workflow

Use this skill when the developer invokes `/learn`, `/learn-fix`, `/learn-decision`, or `/learn-search`.

## Modes
- `general` (`/learn`): General engineering insight, workflow lesson, or debugging takeaway.
- `fix` (`/learn-fix`): Incident or bug fix focusing on symptom, investigation trail, failed approaches, root cause, fix diff/commits, and test evidence.
- `decision` (`/learn-decision`): Architectural/design choice focusing on context, options considered, chosen decision, consequences, and ADR/code links.

## Procedure

1. **Collect local context**:
   Run:
   ```powershell
   python .cursor/skills/cursor-learning-workflow/scripts/capture_context.py collect
   ```
   If `context.transcript_available` is `false`, do **not** fail; explicitly inform the developer that the Cursor transcript was unavailable (`transcript_note`) and rely on git diffs, commits, test outputs, and what the developer shares.

2. **Extract without fabricating evidence**:
   - Draft `title`, `problem`, `investigation`, `root_cause`, `solution`, `decisions`, `failed_approaches`, `reusable_learnings`, and `prevention_rule`.
   - Attach `evidence` items (`git_diff`, `git_commit`, `test_run`, `transcript_quote`, `jira`, `gitlab`) and `context.references` (Jira/MR/commit/doc links).
   - **Never** invent verbatim quotes or treat LLM prose as verified evidence. Any claim lacking a real file/commit/test/quote goes into `unverified_claims`.

3. **Check duplicates before asking to submit**:
   - Query LoanOps MCP `search_learnings` (and `search_capabilities` if relevant).
   - Check `GET http://127.0.0.1:8000/learnings?status=pending_review` if the API is reachable.

4. **Developer confirmation gate**:
   - Present the full draft, a table of **Verified vs Unverified** evidence, any potential duplicates, and any missing-transcript notice.
   - Ask the developer for explicit confirmation. **Never** submit with `developer_confirmed: true` without explicit consent.

5. **Submit**:
   Write the confirmed JSON payload (with `developer_confirmed: true`) to a temp file and run:
   ```powershell
   python .cursor/skills/cursor-learning-workflow/scripts/capture_context.py submit --payload <path>
   ```
   Remind the developer that a **different** human steward must approve the submission in Knowledge Studio (`Learnings` tab) before it becomes searchable via MCP.

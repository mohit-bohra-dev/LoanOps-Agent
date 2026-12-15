---
description: Capture a general engineering learning from the current Cursor session and submit it for steward review.
---

Follow the `cursor-learning-workflow` skill in `mode: general`:

1. Run `python .cursor/skills/cursor-learning-workflow/scripts/capture_context.py collect` to gather git, reference (Jira/MR), and transcript context.
2. Extract structured learning fields (`title`, `problem`, `investigation`, `root_cause`, `solution`, `decisions`, `failed_approaches`, `reusable_learnings`, `prevention_rule`) without fabricating quotes or treating LLM summary as verified evidence.
3. Run MCP duplicate search (`search_learnings` + `search_capabilities`) and check `GET http://127.0.0.1:8000/learnings?status=pending_review` if reachable.
4. Present the full draft, verified vs. unverified evidence table, potential duplicates, and any missing-transcript notice to the developer for explicit confirmation.
5. Only after explicit developer consent (`developer_confirmed=true`), submit via `capture_context.py submit`.

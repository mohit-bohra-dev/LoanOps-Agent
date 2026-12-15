---
description: Capture an architectural or design decision learning (context, options, chosen decision, consequences) for steward review.
---

Follow the `cursor-learning-workflow` skill in `mode: decision` (`kind: "decision"`):

1. Run `python .cursor/skills/cursor-learning-workflow/scripts/capture_context.py collect`.
2. Focus extraction on: architectural context (`problem`), options/alternatives (`failed_approaches` / `investigation`), chosen `decisions`, `solution`, consequences (`reusable_learnings`), and ADR/code/MR links.
3. Check duplicates via MCP `search_learnings` (`kind="decision"`).
4. Present the draft + verified/unverified evidence table + duplicates to the developer and wait for explicit confirmation (`developer_confirmed=true`) before submitting.

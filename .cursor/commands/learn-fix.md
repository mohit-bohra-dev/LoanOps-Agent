---
description: Capture a bug-fix learning (symptom, investigation, failed approaches, root cause, fix, tests) for steward review.
---

Follow the `cursor-learning-workflow` skill in `mode: fix` (`kind: "fix"`):

1. Run `python .cursor/skills/cursor-learning-workflow/scripts/capture_context.py collect` (pass `--jira` / `--mr` / `--test-command` / `--test-output` if known).
2. Focus extraction on: symptom/problem, investigation trail, `failed_approaches`, `root_cause`, `solution` (fix diff/commits), `prevention_rule`, and test evidence.
3. Check duplicates via MCP `search_learnings` and `find_similar_issues`.
4. Present the draft + verified/unverified evidence table + duplicates to the developer and wait for explicit confirmation (`developer_confirmed=true`) before submitting.

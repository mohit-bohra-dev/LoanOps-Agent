---
description: Search approved organizational learnings in LoanOps (and past-experience issues when relevant).
---

Query the LoanOps MCP `search_learnings` tool (and `find_similar_issues` if the query is about a bug, error, or incident).

Display each ranked match with:
- Title, kind (`general | fix | decision`), and `review_state`
- Confidence score and `what_differs`
- Root cause, solution, and `prevention_rule`
- Verified evidence and clickable citations (`learning:`, `git:`, `jira:`, `gitlab:`, `eakg:`)

If `abstained` is `true`, state clearly that no approved learning matched and do not fabricate precedents.

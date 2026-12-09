"""Zero-credential end-to-end demo for past-experience issue analysis on synthetic fixtures."""

from __future__ import annotations

import asyncio
import json

from packages.common.providers.factory import get_issue_tracker_provider, get_scm_provider
from packages.common.providers.testing import FakeGraphStore
from packages.eakg.past_experience import find_similar_issues, ingest_past_experience


async def main() -> None:
    issue_tracker = get_issue_tracker_provider()
    scm = get_scm_provider()
    graph_store = FakeGraphStore()

    counts = await ingest_past_experience(
        issue_tracker, scm, graph_store, include_open=True, include_unlinked_mrs=True
    )
    print("Ingested (all tickets & MRs):", json.dumps(counts))

    queries = [
        "Escrow annual analysis shortage off by 1 cent rounding",
        "Late fee balance stale after BulkClearFeesAndAdvances",
        "Disaster-relief escrow deferral webhook timeout on partner gateway",
    ]
    for q in queries:
        res = await find_similar_issues(
            q,
            graph_store=graph_store,
            include_open=True,
            include_standalone_mrs=True,
        )
        print(f"\nQuery: {q}")
        print(json.dumps(res.to_dict(), indent=2))


if __name__ == "__main__":
    asyncio.run(main())

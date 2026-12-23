"""Live SEF/SSCSP past-experience ingest + SEF-12073 similarity query."""

from __future__ import annotations

import asyncio
import json

from packages.common.providers.factory import (
    get_graph_store,
    get_issue_tracker_provider,
    get_scm_provider,
)
from packages.eakg.past_experience import (
    EAKG_CAP_NS,
    CapabilityRef,
    find_similar_issues,
    ingest_past_experience,
)
from provider_contracts.issue_tracker._base import AbstractIssueTrackerProvider, IssueRecord

SSCSP_CAPS: tuple[CapabilityRef, ...] = (
    CapabilityRef(
        iri=f"{EAKG_CAP_NS}sscsp/primary-contact",
        label="sscsp/primary-contact",
        app="sscsp",
        keywords=(
            "primary",
            "contact",
            "business",
            "owner",
            "pmo",
            "organizationcontact",
            "servicer",
            "subservicer",
        ),
    ),
    CapabilityRef(
        iri=f"{EAKG_CAP_NS}sscsp/client-setup",
        label="sscsp/client-setup",
        app="sscsp",
        keywords=("sscsp", "subservicing", "client", "setup", "segment", "portal"),
    ),
)


class ScopedTracker(AbstractIssueTrackerProvider):
    """Force a default text query (e.g. SSCSP) on resolved-issue search."""

    def __init__(self, inner: AbstractIssueTrackerProvider, query: str) -> None:
        self._inner = inner
        self._query = query

    async def search_issues(
        self,
        query: str | None = None,
        *,
        statuses: frozenset[str] | None = None,
        limit: int = 50,
    ) -> list[IssueRecord]:
        return await self._inner.search_issues(
            query or self._query,
            statuses=statuses,
            limit=limit,
        )

    async def search_resolved_issues(
        self,
        query: str | None = None,
        *,
        limit: int = 50,
    ) -> list[IssueRecord]:
        return await self._inner.search_resolved_issues(query or self._query, limit=limit)

    async def get_issue(self, key: str) -> IssueRecord | None:
        return await self._inner.get_issue(key)

    async def aclose(self) -> None:
        await self._inner.aclose()


async def main() -> None:
    get_issue_tracker_provider.cache_clear()
    get_scm_provider.cache_clear()
    if hasattr(get_graph_store, "cache_clear"):
        get_graph_store.cache_clear()

    raw_tracker = get_issue_tracker_provider()
    tracker = ScopedTracker(raw_tracker, "SSCSP")
    scm = get_scm_provider()
    store = get_graph_store()
    print("graph_store=", type(store).__name__)

    try:
        sample = await tracker.search_resolved_issues(limit=15)
        print("sscsp_resolved_candidates=", len(sample))
        for issue in sample[:8]:
            print(" ", issue.key, issue.status, "|", (issue.summary or "")[:65])

        print("ingesting...")
        counts = await ingest_past_experience(
            tracker,
            scm,
            store,
            capabilities=SSCSP_CAPS,
            chat_provider=None,
        )
        print("counts=", json.dumps(counts))

        target = await raw_tracker.get_issue("SEF-12073")
        if target is None:
            print("SEF-12073 not found")
            return
        query = f"{target.summary or ''} {target.description or ''}"[:800]
        print("querying find_similar_issues for SEF-12073...")
        result = await find_similar_issues(
            query,
            top_k=5,
            graph_store=store,
            capabilities=SSCSP_CAPS,
        )
        print(json.dumps(result.to_dict(), indent=2))
    finally:
        await tracker.aclose()
        await scm.aclose()


if __name__ == "__main__":
    asyncio.run(main())

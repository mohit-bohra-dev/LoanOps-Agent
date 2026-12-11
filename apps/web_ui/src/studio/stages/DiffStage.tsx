import { useCallback, useEffect, useMemo, useState } from "react";
import {
  approveIngestProcess,
  decideEakgProposal,
  formatApiError,
  getIngestBatchDiff,
  getIngestBatchReview,
  listIngestBatches,
  publishDomain,
  publishEakgCatalog,
} from "../api";
import type {
  IngestionBatch,
  KnowledgeDiff,
  ReviewItem,
  StudioContext,
  StudioStage,
} from "../types";

type Props = StudioContext & {
  selectedBatchId: string;
  onSelectBatchId: (batchId: string) => void;
  onNavigateStage: (stage: StudioStage) => void;
};

type BucketFilter = "all" | "new" | "updated" | "matched" | "rejected";

function bucketBadgeClass(bucket?: string): string {
  if (bucket === "new") return "bg-emerald-500/20 text-emerald-300";
  if (bucket === "updated") return "bg-amber-500/20 text-amber-200";
  if (bucket === "rejected") return "bg-rose-500/20 text-rose-300";
  return "bg-surface-2 text-text-secondary";
}

export function DiffStage({
  domain,
  reviewer,
  apiKey,
  setNote,
  selectedBatchId,
  onSelectBatchId,
  onNavigateStage,
}: Props) {
  const [batches, setBatches] = useState<IngestionBatch[]>([]);
  const [diff, setDiff] = useState<KnowledgeDiff | null>(null);
  const [reviewItems, setReviewItems] = useState<ReviewItem[]>([]);
  const [tab, setTab] = useState<"entities" | "relationships">("entities");
  const [bucketFilter, setBucketFilter] = useState<BucketFilter>("all");
  const [familyFilter, setFamilyFilter] = useState<string>("all");
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const allBatches = await listIngestBatches({ domain });
      setBatches(allBatches);
      const targetId = selectedBatchId || allBatches[0]?.batch_id || "";
      if (!targetId) {
        setDiff(null);
        setReviewItems([]);
        return;
      }
      if (!selectedBatchId) onSelectBatchId(targetId);
      const [d, rev] = await Promise.all([
        getIngestBatchDiff(targetId),
        getIngestBatchReview(targetId),
      ]);
      setDiff(d);
      setReviewItems(rev);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, onSelectBatchId, selectedBatchId, setNote]);

  useEffect(() => {
    void load();
  }, [load]);

  const rows = useMemo(() => {
    if (!diff) return reviewItems;
    const allDiffRows: ReviewItem[] = [
      ...diff.buckets.new,
      ...diff.buckets.updated,
      ...diff.buckets.matched,
      ...diff.buckets.rejected,
    ];
    const targetType = tab === "entities" ? "entity" : "relationship";
    return allDiffRows.filter((r) => {
      if (r.item_type !== targetType) return false;
      if (bucketFilter !== "all" && r.bucket !== bucketFilter) return false;
      if (familyFilter !== "all" && r.family !== familyFilter) return false;
      return true;
    });
  }, [bucketFilter, diff, familyFilter, reviewItems, tab]);

  const families = useMemo(
    () => (diff ? Object.keys(diff.by_family).sort() : []),
    [diff],
  );

  const processIds = useMemo(
    () =>
      Array.from(
        new Set(
          reviewItems
            .map((r) => r.process_id)
            .filter((p): p is string => Boolean(p)),
        ),
      ),
    [reviewItems],
  );

  async function onDecideProposal(
    proposalId: string,
    decision: "approved" | "rejected",
  ) {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope.");
      return;
    }
    setBusy(true);
    try {
      await decideEakgProposal(apiKey, proposalId, { decision, reviewer });
      setNote(`Proposal ${proposalId} marked ${decision}`);
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onApproveProcess(processId: string) {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.publish scope.");
      return;
    }
    setBusy(true);
    try {
      await approveIngestProcess(apiKey, processId, reviewer);
      setNote(`Process ${processId} approved`);
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onPublishCatalog() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.publish scope.");
      return;
    }
    setBusy(true);
    try {
      const out = await publishEakgCatalog(apiKey, reviewer);
      setNote(`Published EAKG catalog (${String(out.triples ?? 0)} triples)`);
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onPublishSemantic() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.publish scope.");
      return;
    }
    setBusy(true);
    try {
      const out = await publishDomain(apiKey, domain, reviewer);
      setNote(`Published semantic domain ${domain}: ${String(out.version ?? out.status ?? "ok")}`);
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex-1 min-h-0 overflow-auto flex flex-col gap-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border border-surface-3 rounded p-2.5 bg-surface-1 shrink-0">
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Select diff batch"
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary font-mono"
            value={selectedBatchId}
            onChange={(e) => onSelectBatchId(e.target.value)}
          >
            {batches.length === 0 ? (
              <option value="">No batches for {domain}</option>
            ) : (
              batches.map((b) => (
                <option key={b.batch_id} value={b.batch_id}>
                  {b.batch_id} · {b.status}
                </option>
              ))
            )}
          </select>
          {diff?.active_semantic_version ? (
            <span className="text-[11px] font-mono text-text-secondary">
              anchor release: v{diff.active_semantic_version}
            </span>
          ) : null}
          <button
            type="button"
            className="underline text-text-secondary"
            onClick={() => void load()}
          >
            Refresh
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busy || !apiKey}
            className="px-2.5 py-1 rounded border border-brand-500 text-brand-300 disabled:opacity-40"
            onClick={() => void onPublishCatalog()}
          >
            Publish EAKG Catalog
          </button>
          <button
            type="button"
            disabled={busy || !apiKey}
            className="px-2.5 py-1 rounded border border-brand-500 text-brand-300 disabled:opacity-40"
            onClick={() => void onPublishSemantic()}
          >
            Publish Semantic ({domain})
          </button>
          {processIds.map((pid) => (
            <button
              key={pid}
              type="button"
              disabled={busy || !apiKey}
              className="px-2.5 py-1 rounded border border-emerald-500/60 text-emerald-300 disabled:opacity-40"
              onClick={() => void onApproveProcess(pid)}
            >
              Approve Process: {pid}
            </button>
          ))}
        </div>
      </div>

      {diff ? (
        <div className="grid grid-cols-2 md:grid-cols-6 gap-2 shrink-0">
          <div className="border border-surface-3 rounded p-2 bg-surface-1">
            <div className="text-text-muted">Total</div>
            <div className="font-mono text-sm text-text-primary">{diff.totals.total}</div>
          </div>
          <div className="border border-surface-3 rounded p-2 bg-surface-1">
            <div className="text-emerald-300">New</div>
            <div className="font-mono text-sm text-text-primary">{diff.totals.new}</div>
          </div>
          <div className="border border-surface-3 rounded p-2 bg-surface-1">
            <div className="text-amber-200">Updated</div>
            <div className="font-mono text-sm text-text-primary">{diff.totals.updated}</div>
          </div>
          <div className="border border-surface-3 rounded p-2 bg-surface-1">
            <div className="text-text-secondary">Matched</div>
            <div className="font-mono text-sm text-text-primary">{diff.totals.matched}</div>
          </div>
          <div className="border border-surface-3 rounded p-2 bg-surface-1">
            <div className="text-rose-300">Rejected</div>
            <div className="font-mono text-sm text-text-primary">{diff.totals.rejected}</div>
          </div>
          <div className="border border-surface-3 rounded p-2 bg-surface-1">
            <div className="text-text-muted">Entities / Rels</div>
            <div className="font-mono text-sm text-text-primary">
              {diff.totals.entities} / {diff.totals.relationships}
            </div>
          </div>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-1">
          <button
            type="button"
            className={`px-2.5 py-1 rounded border ${
              tab === "entities"
                ? "border-brand-500 text-brand-300 bg-brand-500/10"
                : "border-surface-3 text-text-secondary"
            }`}
            onClick={() => setTab("entities")}
          >
            Entities ({diff?.totals.entities ?? 0})
          </button>
          <button
            type="button"
            className={`px-2.5 py-1 rounded border ${
              tab === "relationships"
                ? "border-brand-500 text-brand-300 bg-brand-500/10"
                : "border-surface-3 text-text-secondary"
            }`}
            onClick={() => setTab("relationships")}
          >
            Relationships ({diff?.totals.relationships ?? 0})
          </button>
        </div>

        <div className="flex items-center gap-2">
          <select
            aria-label="Filter by bucket"
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
            value={bucketFilter}
            onChange={(e) => setBucketFilter(e.target.value as BucketFilter)}
          >
            <option value="all">All buckets</option>
            <option value="new">new</option>
            <option value="updated">updated</option>
            <option value="matched">matched</option>
            <option value="rejected">rejected</option>
          </select>
          <select
            aria-label="Filter by family"
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
            value={familyFilter}
            onChange={(e) => setFamilyFilter(e.target.value)}
          >
            <option value="all">All families</option>
            {families.map((f) => (
              <option key={f} value={f}>
                {f} ({diff?.by_family[f]?.total ?? 0})
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="flex flex-col gap-2">
        {rows.length === 0 ? (
          <div className="border border-surface-3 rounded p-3 bg-surface-1 text-text-muted">
            No {tab} items matching the current filters.
          </div>
        ) : (
          rows.map((item) => {
            const expanded = Boolean(expandedIds[item.item_id]);
            return (
              <div
                key={item.item_id}
                className="border border-surface-3 rounded p-2.5 bg-surface-1 flex flex-col gap-1.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                    <span className={`text-[10px] px-1.5 py-0.5 rounded ${bucketBadgeClass(item.bucket)}`}>
                      {item.bucket ?? "new"}
                    </span>
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-surface-2 text-text-secondary font-mono">
                      {item.family}
                    </span>
                    <span className="text-[10px] text-text-muted font-mono">{item.kind}</span>
                    <span className="font-medium text-text-primary">{item.label}</span>
                    <span className="text-[10px] px-1.5 py-0.5 rounded border border-surface-3 text-text-secondary">
                      {item.status}
                    </span>
                    {item.run_id ? (
                      <span className="text-[10px] font-mono text-text-muted">
                        run:{item.run_id}
                      </span>
                    ) : null}
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      className="underline text-text-secondary"
                      onClick={() =>
                        setExpandedIds((prev) => ({
                          ...prev,
                          [item.item_id]: !expanded,
                        }))
                      }
                    >
                      {expanded ? "Hide evidence" : "Evidence"}
                    </button>
                    {item.decide_target === "eakg_proposal" ? (
                      <>
                        <button
                          type="button"
                          disabled={busy || !apiKey}
                          className="px-2 py-0.5 rounded bg-emerald-600/80 text-white disabled:opacity-40"
                          onClick={() => void onDecideProposal(item.item_id, "approved")}
                        >
                          Approve
                        </button>
                        <button
                          type="button"
                          disabled={busy || !apiKey}
                          className="px-2 py-0.5 rounded bg-rose-600/80 text-white disabled:opacity-40"
                          onClick={() => void onDecideProposal(item.item_id, "rejected")}
                        >
                          Reject
                        </button>
                      </>
                    ) : null}
                    {item.decide_target === "process" && item.process_id ? (
                      <button
                        type="button"
                        disabled={busy || !apiKey}
                        className="px-2 py-0.5 rounded bg-emerald-600/80 text-white disabled:opacity-40"
                        onClick={() => void onApproveProcess(item.process_id!)}
                      >
                        Approve Process
                      </button>
                    ) : null}
                    {item.decide_target === "semantic_candidate" ? (
                      <button
                        type="button"
                        className="px-2 py-0.5 rounded border border-brand-500 text-brand-300"
                        onClick={() =>
                          onNavigateStage(
                            (item.layer as StudioStage | undefined) ?? "vocabulary",
                          )
                        }
                      >
                        Decide in {item.layer ?? "vocabulary"} →
                      </button>
                    ) : null}
                  </div>
                </div>

                {expanded ? (
                  <div className="border border-surface-3 rounded p-2 bg-surface-0 flex flex-col gap-1 text-[11px]">
                    {item.source_span ? (
                      <div className="text-emerald-200 italic">
                        “{item.source_span}”
                      </div>
                    ) : null}
                    {item.evidence_pointers && item.evidence_pointers.length > 0 ? (
                      <div className="font-mono text-text-secondary">
                        Pointers: {item.evidence_pointers.join(" · ")}
                      </div>
                    ) : null}
                    {item.provenance ? (
                      <div className="font-mono text-text-muted">
                        Provenance: {JSON.stringify(item.provenance)}
                      </div>
                    ) : null}
                    <pre className="font-mono text-[10px] text-text-secondary overflow-auto max-h-36">
                      {JSON.stringify(item.evidence, null, 2)}
                    </pre>
                  </div>
                ) : null}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

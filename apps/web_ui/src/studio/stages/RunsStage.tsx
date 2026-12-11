import { useCallback, useEffect, useState } from "react";
import {
  formatApiError,
  getIngestBatch,
  getPipelineRunDetail,
  listIngestBatches,
  pipelineRuns,
} from "../api";
import type { IngestionBatch, PipelineRunRow, StudioContext } from "../types";

type Props = StudioContext & {
  selectedBatchId: string;
  onSelectBatchId: (batchId: string) => void;
  onOpenDiff?: (batchId: string) => void;
};

function isActiveRun(status: string): boolean {
  return status === "queued" || status === "running";
}

function statusBadgeClass(status: string): string {
  if (status === "succeeded") return "bg-emerald-500/20 text-emerald-300";
  if (status === "partial") return "bg-amber-500/20 text-amber-200";
  if (status === "failed") return "bg-rose-500/20 text-rose-300";
  if (status === "running" || status === "queued") return "bg-brand-500/20 text-brand-300";
  return "bg-surface-2 text-text-secondary";
}

export function RunsStage({
  domain,
  setNote,
  selectedBatchId,
  onSelectBatchId,
  onOpenDiff,
}: Props) {
  const [batches, setBatches] = useState<IngestionBatch[]>([]);
  const [batch, setBatch] = useState<IngestionBatch | null>(null);
  const [recentRuns, setRecentRuns] = useState<PipelineRunRow[]>([]);
  const [expandedLogRunId, setExpandedLogRunId] = useState<string | null>(null);
  const [inspectRun, setInspectRun] = useState<PipelineRunRow | null>(null);

  const loadListAndDetail = useCallback(async () => {
    try {
      const [allBatches, recent] = await Promise.all([
        listIngestBatches({ domain }),
        pipelineRuns(20),
      ]);
      setBatches(allBatches);
      const recentList = (
        Array.isArray(recent) ? recent : recent.runs ?? []
      ) as PipelineRunRow[];
      setRecentRuns(recentList);

      const targetId = selectedBatchId || allBatches[0]?.batch_id || "";
      if (targetId) {
        if (!selectedBatchId) onSelectBatchId(targetId);
        const detail = await getIngestBatch(targetId);
        setBatch(detail);
      } else {
        setBatch(null);
      }
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, onSelectBatchId, selectedBatchId, setNote]);

  useEffect(() => {
    void loadListAndDetail();
  }, [loadListAndDetail]);

  const linkedRuns = batch?.runs ?? [];
  const hasActiveLinkedRun = linkedRuns.some((r) => isActiveRun(r.status));

  useEffect(() => {
    if (!hasActiveLinkedRun) return;
    const id = window.setInterval(() => {
      void loadListAndDetail();
    }, 3000);
    return () => window.clearInterval(id);
  }, [hasActiveLinkedRun, loadListAndDetail]);

  async function onInspectRecentRun(runId: string) {
    try {
      setInspectRun(await getPipelineRunDetail(runId));
    } catch (err) {
      setNote(formatApiError(err));
    }
  }

  return (
    <div className="flex-1 min-h-0 overflow-auto flex flex-col gap-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border border-surface-3 rounded p-2.5 bg-surface-1 shrink-0">
        <div className="flex items-center gap-2">
          <label className="text-text-secondary flex items-center gap-1.5">
            Batch
            <select
              aria-label="Select ingestion batch"
              className="bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary font-mono"
              value={selectedBatchId}
              onChange={(e) => onSelectBatchId(e.target.value)}
            >
              {batches.length === 0 ? (
                <option value="">No batches for {domain}</option>
              ) : (
                batches.map((b) => (
                  <option key={b.batch_id} value={b.batch_id}>
                    {b.batch_id} · {b.status} · ({b.pipeline_ids.length} pipelines)
                  </option>
                ))
              )}
            </select>
          </label>
          {batch ? (
            <span className={`text-[10px] px-2 py-0.5 rounded ${statusBadgeClass(batch.status)}`}>
              {batch.status}
            </span>
          ) : null}
          {hasActiveLinkedRun ? (
            <span className="text-[11px] text-brand-300">Polling every 3s…</span>
          ) : null}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className="underline text-text-secondary"
            onClick={() => void loadListAndDetail()}
          >
            Refresh
          </button>
          {batch && !hasActiveLinkedRun && batch.run_ids.length > 0 && onOpenDiff ? (
            <button
              type="button"
              className="px-2.5 py-1 rounded bg-brand-600 text-white"
              onClick={() => onOpenDiff(batch.batch_id)}
            >
              Review & Diff →
            </button>
          ) : null}
        </div>
      </div>

      <div className="border border-surface-3 rounded p-3 bg-surface-1 flex flex-col gap-2">
        <h3 className="font-semibold text-text-primary">Batch-linked Pipeline Runs</h3>
        {linkedRuns.length === 0 ? (
          <p className="text-text-muted">
            No runs linked to the selected batch yet. Validate and start runs from the Ingest stage.
          </p>
        ) : (
          <div className="flex flex-col gap-2">
            {linkedRuns.map((r) => {
              const showLogs = expandedLogRunId === r.run_id;
              return (
                <div
                  key={r.run_id}
                  className="border border-surface-3 rounded p-2.5 bg-surface-0 flex flex-col gap-1.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-text-primary">{r.pipeline_id}</span>
                      <span className="font-mono text-[10px] text-text-muted">{r.run_id}</span>
                      <span className={`text-[10px] px-1.5 py-0.5 rounded ${statusBadgeClass(r.status)}`}>
                        {r.status}
                      </span>
                    </div>
                    <div className="flex items-center gap-3 text-[11px] text-text-secondary">
                      {r.heartbeat_at ? <span>heartbeat: {r.heartbeat_at}</span> : null}
                      {r.duration_ms != null ? <span>{r.duration_ms} ms</span> : null}
                      <button
                        type="button"
                        className="underline text-text-secondary"
                        onClick={() =>
                          setExpandedLogRunId(showLogs ? null : r.run_id)
                        }
                      >
                        {showLogs ? "Hide log & report" : "Log tail & report"}
                      </button>
                    </div>
                  </div>
                  {r.error ? (
                    <div className="text-[11px] text-rose-300 bg-rose-500/10 border border-rose-500/30 rounded p-2 font-mono">
                      Error: {r.error}
                    </div>
                  ) : null}
                  {showLogs ? (
                    <div className="flex flex-col gap-2 mt-1">
                      {r.report ? (
                        <pre className="text-[10px] font-mono bg-surface-1 border border-surface-3 rounded p-2 overflow-auto max-h-40 text-text-secondary">
                          {JSON.stringify(r.report, null, 2)}
                        </pre>
                      ) : null}
                      <pre className="text-[10px] font-mono bg-surface-1 border border-surface-3 rounded p-2 overflow-auto max-h-48 text-text-primary">
                        {r.logs && r.logs.length > 0
                          ? r.logs.join("\n")
                          : "(no log lines yet)"}
                      </pre>
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="border border-surface-3 rounded p-3 bg-surface-1 flex flex-col gap-2">
        <h3 className="font-semibold text-text-primary">Recent Pipeline Runs</h3>
        <div className="flex flex-col gap-1 max-h-56 overflow-auto">
          {recentRuns.map((r) => (
            <div
              key={r.run_id}
              className="flex items-center justify-between gap-2 border border-surface-3 rounded px-2 py-1 bg-surface-0"
            >
              <div className="flex items-center gap-2 min-w-0">
                <span className="font-mono text-text-primary">{r.pipeline_id}</span>
                <span className="font-mono text-[10px] text-text-muted">{r.run_id}</span>
                <span className={`text-[10px] px-1.5 py-0.5 rounded ${statusBadgeClass(r.status)}`}>
                  {r.status}
                </span>
              </div>
              <button
                type="button"
                className="underline text-text-secondary shrink-0"
                onClick={() => void onInspectRecentRun(r.run_id)}
              >
                Inspect
              </button>
            </div>
          ))}
        </div>
        {inspectRun ? (
          <div className="border border-surface-3 rounded p-2 bg-surface-0 flex flex-col gap-1">
            <div className="flex justify-between">
              <span className="font-mono font-semibold">
                {inspectRun.pipeline_id} · {inspectRun.run_id}
              </span>
              <button
                type="button"
                className="underline text-text-secondary"
                onClick={() => setInspectRun(null)}
              >
                Close
              </button>
            </div>
            {inspectRun.error ? (
              <div className="text-rose-300 font-mono text-[11px]">Error: {inspectRun.error}</div>
            ) : null}
            <pre className="text-[10px] font-mono overflow-auto max-h-40 text-text-secondary">
              {(inspectRun.logs ?? []).join("\n") || JSON.stringify(inspectRun.report, null, 2)}
            </pre>
          </div>
        ) : null}
      </div>
    </div>
  );
}

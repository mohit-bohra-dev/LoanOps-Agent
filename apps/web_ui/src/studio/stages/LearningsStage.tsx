import { useCallback, useEffect, useState } from "react";
import { decideLearning, formatApiError, listLearnings } from "../api";
import type {
  LearningKind,
  LearningRecord,
  LearningReviewState,
  StudioContext,
} from "../types";

function evidenceBadgeClass(status: LearningRecord["evidence_status"]): string {
  if (status === "verified") {
    return "border-emerald-500/40 bg-emerald-500/10 text-emerald-300";
  }
  if (status === "partial") {
    return "border-amber-500/40 bg-amber-500/10 text-amber-200";
  }
  return "border-rose-500/40 bg-rose-500/10 text-rose-200";
}

export function LearningsStage(ctx: StudioContext) {
  const [statusFilter, setStatusFilter] = useState<LearningReviewState | "all">(
    "pending_review",
  );
  const [kindFilter, setKindFilter] = useState<LearningKind | "all">("all");
  const [items, setItems] = useState<LearningRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await listLearnings({
        status: statusFilter === "all" ? undefined : statusFilter,
        kind: kindFilter === "all" ? undefined : kindFilter,
      });
      setItems(rows);
      setSelectedId((prev) =>
        rows.some((r) => r.learning_id === prev) ? prev : rows[0]?.learning_id ?? "",
      );
    } catch (e) {
      setError(formatApiError(e));
    } finally {
      setLoading(false);
    }
  }, [statusFilter, kindFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  const selected = items.find((i) => i.learning_id === selectedId) ?? items[0] ?? null;

  async function handleDecide(decision: "approved" | "rejected") {
    if (!selected) return;
    setBusyId(selected.learning_id);
    setError(null);
    try {
      await decideLearning(ctx.apiKey, selected.learning_id, {
        decision,
        reviewer: ctx.reviewer,
        note,
      });
      setNote("");
      await load();
    } catch (e) {
      setError(formatApiError(e));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="flex flex-col gap-3 min-h-0 flex-1 overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 shrink-0">
        <select
          aria-label="Filter by review status"
          className="text-xs bg-surface-2 border border-surface-3 rounded px-2 py-1 text-text-primary"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value as LearningReviewState | "all")}
        >
          <option value="pending_review">Pending review</option>
          <option value="approved">Approved</option>
          <option value="rejected">Rejected</option>
          <option value="all">All statuses</option>
        </select>

        <select
          aria-label="Filter by learning kind"
          className="text-xs bg-surface-2 border border-surface-3 rounded px-2 py-1 text-text-primary"
          value={kindFilter}
          onChange={(e) => setKindFilter(e.target.value as LearningKind | "all")}
        >
          <option value="all">All kinds</option>
          <option value="general">General</option>
          <option value="fix">Fix</option>
          <option value="decision">Decision</option>
        </select>

        <button
          type="button"
          className="text-xs px-2 py-1 rounded border border-surface-3 text-text-secondary hover:text-text-primary"
          onClick={() => void load()}
          disabled={loading}
        >
          {loading ? "Loading..." : "Refresh"}
        </button>

        <span className="text-[11px] text-text-muted ml-auto">
          {items.length} learning{items.length === 1 ? "" : "s"}
        </span>
      </div>

      {error ? (
        <div className="text-xs text-rose-300 border border-rose-500/40 bg-rose-500/10 rounded px-2.5 py-1.5 shrink-0">
          {error}
        </div>
      ) : null}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 min-h-0 flex-1 overflow-hidden">
        <div className="lg:col-span-5 border border-surface-3 rounded p-2 overflow-y-auto flex flex-col gap-1.5">
          {items.length === 0 ? (
            <p className="text-xs text-text-muted p-2">
              No learnings match the current filters.
            </p>
          ) : (
            items.map((item) => (
              <button
                key={item.learning_id}
                type="button"
                onClick={() => setSelectedId(item.learning_id)}
                className={`text-left p-2 rounded border transition ${
                  selected?.learning_id === item.learning_id
                    ? "border-brand-500 bg-brand-500/10"
                    : "border-surface-3 hover:border-surface-2"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-text-primary truncate">
                    {item.title}
                  </span>
                  <span
                    className={`text-[10px] px-1.5 py-0.5 rounded border shrink-0 ${evidenceBadgeClass(item.evidence_status)}`}
                  >
                    {item.evidence_status}
                  </span>
                </div>
                <div className="flex items-center gap-2 mt-1 text-[10px] text-text-muted">
                  <span className="uppercase">{item.kind}</span>
                  <span>·</span>
                  <span>{item.context.repository_id || "no-repo"}</span>
                  <span>·</span>
                  <span>by {item.context.submitted_by || "unknown"}</span>
                </div>
              </button>
            ))
          )}
        </div>

        <div className="lg:col-span-7 border border-surface-3 rounded p-3 overflow-y-auto flex flex-col gap-3">
          {!selected ? (
            <p className="text-xs text-text-muted">Select a learning to inspect.</p>
          ) : (
            <>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-text-primary">
                    {selected.title}
                  </h3>
                  <p className="text-[11px] text-text-muted">
                    {selected.learning_id} · {selected.kind} · state:{" "}
                    <span className="font-mono">{selected.review_state}</span> ·
                    submitted by {selected.context.submitted_by || "unknown"}
                  </p>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <span
                    className={`text-[10px] px-2 py-0.5 rounded border ${evidenceBadgeClass(selected.evidence_status)}`}
                  >
                    evidence: {selected.evidence_status}
                  </span>
                  {!selected.context.transcript_available ? (
                    <span className="text-[10px] px-2 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-200">
                      transcript unavailable
                    </span>
                  ) : null}
                </div>
              </div>

              {selected.potential_duplicates.length > 0 ? (
                <div className="border border-amber-500/40 bg-amber-500/10 rounded p-2 text-xs text-amber-200">
                  <div className="font-medium mb-1">Potential duplicates</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {selected.potential_duplicates.map((d) => (
                      <li key={d.id}>
                        <span className="font-mono">{d.id}</span> ({d.entry_type},{" "}
                        {d.review_state}, sim {d.similarity}): {d.title}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              <div className="grid grid-cols-1 gap-2 text-xs">
                {selected.problem ? (
                  <div>
                    <div className="text-text-muted font-medium">Problem</div>
                    <p className="text-text-primary whitespace-pre-wrap">
                      {selected.problem}
                    </p>
                  </div>
                ) : null}
                {selected.root_cause ? (
                  <div>
                    <div className="text-text-muted font-medium">Root Cause</div>
                    <p className="text-text-primary whitespace-pre-wrap">
                      {selected.root_cause}
                    </p>
                  </div>
                ) : null}
                {selected.solution ? (
                  <div>
                    <div className="text-text-muted font-medium">Solution</div>
                    <p className="text-text-primary whitespace-pre-wrap">
                      {selected.solution}
                    </p>
                  </div>
                ) : null}
                {selected.prevention_rule ? (
                  <div>
                    <div className="text-text-muted font-medium">Prevention Rule</div>
                    <p className="text-text-primary whitespace-pre-wrap">
                      {selected.prevention_rule}
                    </p>
                  </div>
                ) : null}
              </div>

              {selected.context.references.length > 0 ? (
                <div className="text-xs">
                  <div className="text-text-muted font-medium mb-1">
                    Session Links (Jira / MR / Commits / Docs)
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {selected.context.references.map((ref, idx) => (
                      <span
                        key={`${ref.kind}-${ref.key}-${idx}`}
                        className="px-2 py-0.5 rounded border border-surface-3 bg-surface-2 text-[11px]"
                      >
                        {ref.url ? (
                          <a
                            href={ref.url}
                            target="_blank"
                            rel="noreferrer"
                            className="text-brand-300 underline"
                          >
                            {ref.kind}: {ref.key}
                          </a>
                        ) : (
                          <span>
                            {ref.kind}: {ref.key}
                          </span>
                        )}
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}

              <div className="text-xs">
                <div className="text-text-muted font-medium mb-1">
                  Evidence ({selected.evidence.length})
                </div>
                {selected.evidence.length === 0 ? (
                  <p className="text-text-muted">No structured evidence attached.</p>
                ) : (
                  <div className="space-y-1.5">
                    {selected.evidence.map((ev, idx) => (
                      <div
                        key={idx}
                        className="border border-surface-3 rounded p-2 text-[11px]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-text-primary">
                            {ev.kind} · {ev.file_path ?? ev.ref ?? "ref"}
                            {ev.line_start ? `:${ev.line_start}` : ""}
                          </span>
                          <span
                            className={`px-1.5 py-0.5 rounded border text-[10px] ${
                              ev.verified
                                ? "border-emerald-500/40 text-emerald-300"
                                : "border-amber-500/40 text-amber-200"
                            }`}
                          >
                            {ev.verified ? "verified" : "unverified"}
                          </span>
                        </div>
                        {ev.quote ? (
                          <blockquote className="mt-1 pl-2 border-l border-surface-3 text-text-secondary italic">
                            {ev.quote}
                          </blockquote>
                        ) : null}
                        {ev.verification_note ? (
                          <div className="mt-1 text-text-muted">
                            {ev.verification_note}
                          </div>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {selected.unverified_claims.length > 0 ? (
                <div className="text-xs border border-rose-500/30 bg-rose-500/5 rounded p-2">
                  <div className="font-medium text-rose-200 mb-1">
                    Unverified Claims / Hypotheses
                  </div>
                  <ul className="list-disc pl-4 text-rose-100/90 space-y-0.5">
                    {selected.unverified_claims.map((c, idx) => (
                      <li key={idx}>{c}</li>
                    ))}
                  </ul>
                </div>
              ) : null}

              {selected.review_state === "pending_review" ? (
                <div className="border-t border-surface-3 pt-2 flex flex-col gap-2">
                  <input
                    type="text"
                    placeholder="Steward review note (optional)"
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    className="text-xs bg-surface-2 border border-surface-3 rounded px-2 py-1.5 text-text-primary"
                  />
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={busyId === selected.learning_id || !ctx.apiKey}
                      onClick={() => void handleDecide("approved")}
                      className="text-xs px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      disabled={busyId === selected.learning_id || !ctx.apiKey}
                      onClick={() => void handleDecide("rejected")}
                      className="text-xs px-3 py-1.5 rounded bg-rose-600 hover:bg-rose-500 text-white disabled:opacity-50"
                    >
                      Reject
                    </button>
                    {!ctx.apiKey ? (
                      <span className="text-[11px] text-amber-200">
                        Set X-API-Key in Studio header to decide.
                      </span>
                    ) : null}
                  </div>
                </div>
              ) : (
                <div className="border-t border-surface-3 pt-2 text-[11px] text-text-muted">
                  Decided by {selected.reviewed_by || "steward"} at{" "}
                  {selected.reviewed_at || "unknown"}
                  {selected.review_note ? ` — "${selected.review_note}"` : ""}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

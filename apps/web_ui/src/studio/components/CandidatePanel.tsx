import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  candidateHistory,
  decideCandidate,
  formatApiError,
  getSenseSuggestions,
  listCandidates,
} from "../api";
import type { Candidate, HistoryEvent, SemanticLayer, SenseSuggestion } from "../types";
import { EvidenceDrawer } from "./EvidenceDrawer";

const SENSE_ACTIONS = [
  "same_concept",
  "contextual_definition",
  "different_concept",
  "related_concept",
  "insufficient_evidence",
  "needs_clarification",
] as const;

const STATUS_COLORS: Record<string, string> = {
  pending_review: "bg-amber-500/20 text-amber-200 border-amber-500/40",
  proposed: "bg-amber-500/20 text-amber-200 border-amber-500/40",
  under_review: "bg-sky-500/20 text-sky-200 border-sky-500/40",
  approved: "bg-emerald-500/20 text-emerald-200 border-emerald-500/40",
  rejected: "bg-red-500/20 text-red-200 border-red-500/40",
  deferred: "bg-violet-500/20 text-violet-200 border-violet-500/40",
  deprecated: "bg-surface-3 text-text-muted border-surface-3",
  merged: "bg-sky-500/20 text-sky-200 border-sky-500/40",
  modified: "bg-violet-500/20 text-violet-200 border-violet-500/40",
};

type Props = {
  domain: string;
  layer: SemanticLayer | string;
  reviewer: string;
  apiKey: string;
  setNote: (n: string) => void;
};

export function CandidatePanel({ domain, layer, reviewer, apiKey, setNote }: Props) {
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [statusFilter, setStatusFilter] = useState("all");
  const [kindFilter, setKindFilter] = useState("all");
  const [proposerFilter, setProposerFilter] = useState("all");
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<Candidate | null>(null);
  const [history, setHistory] = useState<HistoryEvent[]>([]);
  const [evidence, setEvidence] = useState<Candidate["evidence"] | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const [senseRationale, setSenseRationale] = useState("");
  const [senseSuggestionsMap, setSenseSuggestionsMap] = useState<Record<string, SenseSuggestion[]>>({});
  const [splitDefIds, setSplitDefIds] = useState<string[]>([]);
  const [modifyLabel, setModifyLabel] = useState("");
  const [altTargetId, setAltTargetId] = useState("");
  const [splitLabelB, setSplitLabelB] = useState("");

  const load = useCallback(async () => {
    try {
      const rows = await listCandidates(domain, layer);
      setCandidates(rows);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, layer, setNote]);

  useEffect(() => {
    void load();
  }, [load]);

  const kinds = useMemo(
    () => Array.from(new Set(candidates.map((c) => c.kind))).sort(),
    [candidates],
  );

  const filtered = useMemo(() => {
    return candidates.filter((c) => {
      if (statusFilter !== "all" && c.status !== statusFilter) {
        if (!(statusFilter === "pending_review" && c.status === "proposed")) return false;
      }
      if (kindFilter !== "all" && c.kind !== kindFilter) return false;
      const by = (c.proposed_by || "").toLowerCase();
      if (proposerFilter === "ai" && !(by.includes("ai") || by.includes("assist") || by.includes("llm")))
        return false;
      if (proposerFilter === "human" && (by.includes("ai") || by.includes("assist") || by.includes("llm")))
        return false;
      return true;
    });
  }, [candidates, statusFilter, kindFilter, proposerFilter]);

  async function decide(
    c: Candidate,
    action: string,
    opts?: { reason?: string; rationale?: string; merge_into?: string; patch?: Record<string, unknown> },
  ) {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope.");
      return;
    }
    if (action === "reject" && !(opts?.reason || rejectReason).trim()) {
      setNote("Reject requires a reason.");
      return;
    }
    const isSenseAction = (SENSE_ACTIONS as readonly string[]).includes(action);
    if (isSenseAction && !(opts?.rationale || senseRationale).trim()) {
      setNote(`${action} requires a rationale.`);
      return;
    }
    let patch = opts?.patch;
    if (action === "different_concept") {
      const ids = (patch?.definition_ids as string[] | undefined) ?? splitDefIds;
      if (!ids.length) {
        setNote("different_concept requires selecting definition(s) to move to the new concept.");
        return;
      }
      patch = { ...(patch || {}), definition_ids: ids };
    }
    setBusy(true);
    try {
      const updated = await decideCandidate(apiKey, c, action, reviewer, {
        reason: opts?.reason || rejectReason || undefined,
        rationale: opts?.rationale || (isSenseAction ? senseRationale.trim() : undefined),
        merge_into: opts?.merge_into,
        patch,
      });
      setNote(`${action} ok: ${updated.label || c.label}`);
      setRejectReason("");
      if (isSenseAction) {
        setSenseRationale("");
        setSplitDefIds([]);
      }
      await load();
      setSelected(updated);
      setHistory(await candidateHistory(updated.candidate_id, domain));
      if (layer === "vocabulary") {
        try {
          const sugg = await getSenseSuggestions(domain, updated.candidate_id);
          setSenseSuggestionsMap((prev) => ({
            ...prev,
            ...(sugg as Record<string, SenseSuggestion[]>),
          }));
        } catch {
          /* ignore */
        }
      }
    } catch (err) {
      setNote(formatApiError(err));
      if (err instanceof ApiError && err.status === 409) await load();
    } finally {
      setBusy(false);
    }
  }

  async function openDetail(c: Candidate) {
    setSelected(c);
    setModifyLabel(c.label);
    setSplitDefIds([]);
    try {
      setHistory(await candidateHistory(c.candidate_id, domain));
    } catch {
      setHistory([]);
    }
    if (layer === "vocabulary") {
      try {
        const sugg = await getSenseSuggestions(domain, c.candidate_id);
        setSenseSuggestionsMap((prev) => ({
          ...prev,
          ...(sugg as Record<string, SenseSuggestion[]>),
        }));
      } catch {
        /* ignore */
      }
    }
  }

  async function setDefinitionStatus(c: Candidate, definitionId: string, status: string) {
    await decide(c, "modify", {
      patch: { definition_status: { definition_id: definitionId, status } },
    });
  }

  return (
    <div className="flex-1 min-h-0 flex gap-3 overflow-hidden">
      <div className="flex-1 min-w-0 flex flex-col gap-2 overflow-hidden">
        <div className="flex flex-wrap gap-2 text-xs shrink-0">
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="all">All statuses</option>
            <option value="pending_review">Pending</option>
            <option value="approved">Approved</option>
            <option value="rejected">Rejected</option>
            <option value="deferred">Deferred</option>
            <option value="merged">Merged</option>
            <option value="split">Split</option>
          </select>
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
            value={kindFilter}
            onChange={(e) => setKindFilter(e.target.value)}
          >
            <option value="all">All kinds</option>
            {kinds.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
            value={proposerFilter}
            onChange={(e) => setProposerFilter(e.target.value)}
          >
            <option value="all">All proposers</option>
            <option value="ai">AI / assist</option>
            <option value="human">Human</option>
          </select>
          <button type="button" className="underline text-text-secondary" onClick={() => void load()}>
            Refresh
          </button>
        </div>

        <div className="flex-1 min-h-0 overflow-auto rounded border border-surface-3 bg-surface-1">
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-surface-1 text-left text-text-muted">
              <tr>
                <th className="px-3 py-2">Label</th>
                <th>Kind</th>
                <th>Status</th>
                <th>By</th>
                <th>Conf</th>
                <th>Evidence</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((c) => (
                <tr
                  key={c.candidate_id}
                  className={`border-t border-surface-3 hover:bg-surface-2 cursor-pointer ${
                    selected?.candidate_id === c.candidate_id ? "bg-brand-500/10" : ""
                  }`}
                  onClick={() => void openDetail(c)}
                >
                  <td className="px-3 py-1.5 max-w-[18rem] truncate" title={c.definition || c.label}>
                    <span>{c.label}</span>
                    {((c.definitions?.length ?? 0) >= 2 ||
                      c.definitions?.some((d) => d.status === "conflicting")) && (
                      <span
                        className="ml-1.5 text-[10px] px-1.5 py-0.5 rounded border border-amber-500/40 bg-amber-500/15 text-amber-200"
                        title="Multiple contextual definitions or sense conflict"
                      >
                        {c.definitions?.length ?? 0} definitions
                      </span>
                    )}
                  </td>
                  <td className="font-mono">{c.kind}</td>
                  <td>
                    <span
                      className={`text-[10px] px-2 py-0.5 rounded-full border ${
                        STATUS_COLORS[c.status] ?? "border-surface-3"
                      }`}
                    >
                      {c.status}
                    </span>
                  </td>
                  <td className="font-mono text-text-muted">{c.proposed_by || "—"}</td>
                  <td className="font-mono">
                    {c.confidence != null ? c.confidence.toFixed(2) : "—"}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="underline text-text-secondary"
                      onClick={(e) => {
                        e.stopPropagation();
                        setEvidence(c.evidence ?? []);
                      }}
                    >
                      {c.evidence_page_count ?? c.evidence?.length ?? 0}
                    </button>
                  </td>
                </tr>
              ))}
              {filtered.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-3 py-4 text-text-muted">
                    No candidates for this layer.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {selected && (
        <aside className="w-[22rem] shrink-0 border border-surface-3 rounded bg-surface-1 flex flex-col overflow-hidden text-xs">
          <div className="px-3 py-2 border-b border-surface-3 flex justify-between gap-2">
            <h3 className="font-semibold text-sm truncate">{selected.label}</h3>
            <button type="button" className="underline text-text-muted" onClick={() => setSelected(null)}>
              Close
            </button>
          </div>
          <div className="flex-1 overflow-auto p-3 space-y-3">
            <p className="text-text-secondary whitespace-pre-wrap">
              {selected.definition || "No definition."}
            </p>
            {(selected.label_generated || selected.composite_score != null) && (
              <div className="text-text-muted space-y-0.5">
                {selected.label_generated ? (
                  <p className="text-amber-200">AI label not attested in quote (down-ranked)</p>
                ) : null}
                {selected.composite_score != null ? (
                  <p className="font-mono">score {selected.composite_score.toFixed(3)}</p>
                ) : null}
              </div>
            )}
            {(selected.alt_labels?.length ||
              selected.hidden_labels?.length ||
              selected.source_forms?.length) ? (
              <div className="space-y-1">
                <div className="text-text-muted uppercase tracking-wider text-[10px] mb-1">Labels</div>
                <p>alt: {(selected.alt_labels || []).join(", ") || "—"}</p>
                <div className="flex flex-wrap gap-1">
                  <span className="text-text-muted">hidden:</span>
                  {(selected.hidden_labels || []).length === 0 ? (
                    <span>—</span>
                  ) : (
                    (selected.hidden_labels || []).map((h) => (
                      <span
                        key={h}
                        className="text-[10px] px-1.5 py-0.5 rounded border border-sky-500/40 text-sky-200 bg-sky-500/10 font-mono"
                      >
                        {h}
                      </span>
                    ))
                  )}
                </div>
                {(selected.source_forms || []).length > 0 ? (
                  <div className="flex flex-wrap gap-1">
                    <span className="text-text-muted">forms:</span>
                    {(selected.source_forms || []).map((f) => (
                      <span
                        key={f}
                        className="text-[10px] px-1.5 py-0.5 rounded border border-surface-3 text-text-secondary font-mono"
                      >
                        {f}
                      </span>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
            <button
              type="button"
              className="underline text-text-secondary"
              onClick={() => setEvidence(selected.evidence ?? [])}
            >
              Open evidence ({selected.evidence_page_count ?? selected.evidence?.length ?? 0})
            </button>

            {(selected.duplicate_of_suggestions?.length ?? 0) > 0 && (
              <div>
                <div className="text-text-muted uppercase tracking-wider text-[10px] mb-1">
                  Duplicate suggestions
                </div>
                <ul className="space-y-1">
                  {(selected.duplicate_of_suggestions || []).map((d, i) => (
                    <li key={i} className="flex justify-between gap-2 items-center">
                      <span className="truncate flex items-center gap-1 min-w-0">
                        <span className="truncate">{d.label || d.candidate_id}</span>
                        {d.relation_type ? (
                          <span className="shrink-0 text-[10px] px-1.5 py-0.5 rounded border border-violet-500/40 text-violet-200 bg-violet-500/10 font-mono">
                            {d.relation_type}
                          </span>
                        ) : null}
                      </span>
                      {d.candidate_id ? (
                        <span className="flex gap-1 shrink-0">
                          <button
                            type="button"
                            disabled={busy}
                            className="text-[11px] px-2 py-0.5 rounded border border-sky-500/40 text-sky-200"
                            onClick={() =>
                              void decide(selected, "merge", { merge_into: d.candidate_id })
                            }
                          >
                            Merge
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            className="text-[11px] px-2 py-0.5 rounded border border-emerald-500/40 text-emerald-200"
                            onClick={() =>
                              void decide(selected, "alt_label", {
                                merge_into: d.candidate_id,
                                patch: { alt_label: selected.label },
                              })
                            }
                          >
                            Alt label
                          </button>
                        </span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="space-y-1">
              <label className="text-text-muted block">Reject reason</label>
              <input
                className="w-full bg-surface-0 border border-surface-3 rounded px-2 py-1"
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value)}
                placeholder="required for reject"
              />
            </div>
            <div className="space-y-1">
              <label className="text-text-muted block">Modify label</label>
              <div className="flex gap-1">
                <input
                  className="flex-1 bg-surface-0 border border-surface-3 rounded px-2 py-1"
                  value={modifyLabel}
                  onChange={(e) => setModifyLabel(e.target.value)}
                />
                <button
                  type="button"
                  disabled={busy || !modifyLabel.trim()}
                  className="px-2 py-1 rounded border border-violet-500/40 text-violet-200 disabled:opacity-50"
                  onClick={() =>
                    void decide(selected, "modify", { patch: { label: modifyLabel.trim() } })
                  }
                >
                  Save
                </button>
              </div>
            </div>

            <div className="space-y-1">
              <label className="text-text-muted block">Add as alt-label of candidate id</label>
              <div className="flex gap-1">
                <input
                  className="flex-1 bg-surface-0 border border-surface-3 rounded px-2 py-1 font-mono"
                  value={altTargetId}
                  onChange={(e) => setAltTargetId(e.target.value)}
                  placeholder="target candidate_id"
                />
                <button
                  type="button"
                  disabled={busy || !altTargetId.trim()}
                  className="px-2 py-1 rounded border border-emerald-500/40 text-emerald-200 disabled:opacity-50"
                  onClick={() =>
                    void decide(selected, "alt_label", {
                      merge_into: altTargetId.trim(),
                      patch: { alt_label: selected.label },
                    })
                  }
                >
                  Attach
                </button>
              </div>
            </div>
            <div className="space-y-1">
              <label className="text-text-muted block">Split — second meaning label</label>
              <div className="flex gap-1">
                <input
                  className="flex-1 bg-surface-0 border border-surface-3 rounded px-2 py-1"
                  value={splitLabelB}
                  onChange={(e) => setSplitLabelB(e.target.value)}
                  placeholder="other sense label"
                />
                <button
                  type="button"
                  disabled={busy || !splitLabelB.trim()}
                  className="px-2 py-1 rounded border border-amber-500/40 text-amber-200 disabled:opacity-50"
                  onClick={() =>
                    void decide(selected, "split", {
                      patch: {
                        children: [
                          { label: selected.label },
                          { label: splitLabelB.trim() },
                        ],
                      },
                    })
                  }
                >
                  Split
                </button>
              </div>
            </div>

            <div className="flex flex-wrap gap-1">
              <button
                type="button"
                disabled={busy}
                className="px-2 py-1 rounded border border-emerald-500/40 text-emerald-200"
                onClick={() => void decide(selected, "approve")}
              >
                Approve
              </button>
              <button
                type="button"
                disabled={busy}
                className="px-2 py-1 rounded border border-red-500/40 text-red-200"
                onClick={() => void decide(selected, "reject", { reason: rejectReason })}
              >
                Reject
              </button>
              <button
                type="button"
                disabled={busy}
                className="px-2 py-1 rounded border border-violet-500/40 text-violet-200"
                onClick={() => void decide(selected, "defer")}
              >
                Defer
              </button>
            </div>

            <div>
              <div className="text-text-muted uppercase tracking-wider text-[10px] mb-1">
                Definitions ({selected.definitions?.length ?? 0})
              </div>
              {(() => {
                const defs = selected.definitions ?? [];
                const suggs =
                  selected.sense_suggestions && selected.sense_suggestions.length > 0
                    ? selected.sense_suggestions
                    : (senseSuggestionsMap[selected.candidate_id] ?? []);
                const hasConflict =
                  defs.length >= 2 ||
                  defs.some((d) => d.status === "conflicting") ||
                  suggs.length > 0;
                const grouped = new Map<string, typeof defs>();
                for (const d of defs) {
                  const ctxKey =
                    [d.context?.department, d.context?.application, d.context?.process]
                      .filter(Boolean)
                      .join(" / ") || "Unscoped";
                  grouped.set(ctxKey, [...(grouped.get(ctxKey) ?? []), d]);
                }
                return (
                  <div className="space-y-2">
                    {hasConflict && (
                      <div className="inline-block text-[10px] px-2 py-0.5 rounded border border-amber-500/40 bg-amber-500/15 text-amber-200">
                        Sense review needed ({defs.length} definitions)
                      </div>
                    )}
                    {defs.length > 0 ? (
                      <div
                        className={
                          defs.length >= 2
                            ? "grid grid-cols-1 md:grid-cols-2 gap-1.5"
                            : "space-y-1.5"
                        }
                      >
                        {Array.from(grouped.entries()).map(([ctxKey, items]) => (
                          <div key={ctxKey} className="border border-surface-3 rounded p-2 space-y-1">
                            <div className="font-mono text-[10px] text-sky-300">{ctxKey}</div>
                            {items.map((d) => (
                              <div key={d.definition_id} className="space-y-0.5">
                                <label className="flex items-start gap-1.5 cursor-pointer">
                                  <input
                                    type="checkbox"
                                    className="mt-1"
                                    checked={splitDefIds.includes(d.definition_id)}
                                    onChange={(e) => {
                                      setSplitDefIds((prev) =>
                                        e.target.checked
                                          ? [...prev, d.definition_id]
                                          : prev.filter((id) => id !== d.definition_id),
                                      );
                                    }}
                                    title="Select to move with different_concept"
                                  />
                                  <span className="text-text-primary">{d.text}</span>
                                </label>
                                <div className="font-mono text-[10px] text-text-muted">
                                  {d.status || "unverified"} · {d.context_source || "curated_map"}
                                </div>
                                <div className="flex gap-1">
                                  <button
                                    type="button"
                                    disabled={busy || d.status === "approved"}
                                    className="px-1.5 py-0.5 rounded border border-emerald-500/40 text-emerald-200 text-[10px] disabled:opacity-50"
                                    onClick={() =>
                                      void setDefinitionStatus(selected, d.definition_id, "approved")
                                    }
                                  >
                                    Approve def
                                  </button>
                                  <button
                                    type="button"
                                    disabled={busy || d.status === "rejected"}
                                    className="px-1.5 py-0.5 rounded border border-red-500/40 text-red-200 text-[10px] disabled:opacity-50"
                                    onClick={() =>
                                      void setDefinitionStatus(selected, d.definition_id, "rejected")
                                    }
                                  >
                                    Reject def
                                  </button>
                                </div>
                              </div>
                            ))}
                          </div>
                        ))}
                      </div>
                    ) : (
                      <div className="text-text-muted">No contextual definitions recorded.</div>
                    )}
                    {suggs.length > 0 && (
                      <div className="space-y-1">
                        {suggs.map((s, idx) => (
                          <div
                            key={idx}
                            className="border border-sky-500/30 bg-sky-500/10 rounded p-1.5 text-[11px]"
                          >
                            <span className="font-mono text-sky-200">{s.suggested_action}</span>:{" "}
                            {s.reason}
                          </div>
                        ))}
                      </div>
                    )}
                    <div className="space-y-1 pt-1">
                      <label className="text-text-muted block">Sense decision rationale</label>
                      <input
                        className="w-full bg-surface-0 border border-surface-3 rounded px-2 py-1"
                        value={senseRationale}
                        onChange={(e) => setSenseRationale(e.target.value)}
                        placeholder="required for sense actions"
                      />
                      <div className="text-[10px] text-text-muted">
                        Check definitions above, then use different_concept to move them to a new concept.
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {SENSE_ACTIONS.map((act) => (
                          <button
                            key={act}
                            type="button"
                            disabled={
                              busy ||
                              !senseRationale.trim() ||
                              (act === "different_concept" &&
                                (splitDefIds.length === 0 ||
                                  splitDefIds.length >= (selected.definitions?.length ?? 0)))
                            }
                            className="px-1.5 py-0.5 rounded border border-sky-500/40 text-sky-200 text-[10px] disabled:opacity-50"
                            onClick={() =>
                              void decide(selected, act, { rationale: senseRationale.trim() })
                            }
                          >
                            {act}
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                );
              })()}
            </div>

            <div>
              <div className="text-text-muted uppercase tracking-wider text-[10px] mb-1">History</div>
              <ol className="space-y-1">
                {history.map((e, i) => (
                  <li key={i} className="border border-surface-3 rounded p-2">
                    <div className="font-mono">
                      {e.action} · {e.reviewer || "?"}
                    </div>
                    <div className="text-text-muted">{e.decided_at}</div>
                    {(e.reason || e.comment) && (
                      <div className="mt-1 text-text-secondary">{e.reason || e.comment}</div>
                    )}
                  </li>
                ))}
                {history.length === 0 && <li className="text-text-muted">No events yet.</li>}
              </ol>
            </div>
          </div>
        </aside>
      )}

      {evidence && <EvidenceDrawer evidence={evidence} onClose={() => setEvidence(null)} />}
    </div>
  );
}

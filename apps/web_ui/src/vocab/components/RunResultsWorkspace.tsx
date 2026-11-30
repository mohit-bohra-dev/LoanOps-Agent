import { useMemo, useState } from "react";
import { exportRunUrl } from "../api";
import type { SuggestedLayer, VocabCandidateRecord, VocabRunRecord } from "../types";

const LAYER_BADGE_STYLES: Record<SuggestedLayer, string> = {
  vocabulary: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  metadata: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  process_rule: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  noise: "bg-zinc-500/15 text-zinc-400 border-zinc-500/30",
};

const LAYER_LABELS: Record<SuggestedLayer, string> = {
  vocabulary: "Vocabulary",
  metadata: "Metadata",
  process_rule: "Process Rule",
  noise: "Noise",
};

interface Props {
  run: VocabRunRecord | null;
  candidates: VocabCandidateRecord[];
  apiKey: string;
  busy: boolean;
  onCancel: () => void;
  onPromote: (candidateIds?: string[]) => void;
}

export function RunResultsWorkspace({
  run,
  candidates,
  apiKey,
  busy,
  onCancel,
  onPromote,
}: Props) {
  const [search, setSearch] = useState("");
  const [extractorFilter, setExtractorFilter] = useState<string>("all");
  const [layerFilter, setLayerFilter] = useState<string>("all");
  const [selectedCand, setSelectedCand] = useState<VocabCandidateRecord | null>(null);
  const [checkedIds, setCheckedIds] = useState<Record<string, boolean>>({});

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return candidates.filter((c) => {
      if (extractorFilter !== "all" && !c.extractors.includes(extractorFilter)) return false;
      const suggested = c.triage?.suggested_layer ?? "vocabulary";
      if (layerFilter !== "all" && suggested !== layerFilter) return false;
      if (q && !c.pref_label.toLowerCase().includes(q) && !c.normalized_label.includes(q)) {
        return false;
      }
      return true;
    });
  }, [candidates, extractorFilter, layerFilter, search]);

  if (!run) {
    return (
      <div className="rounded-lg border border-dashed border-border-subtle p-8 text-center text-xs text-text-secondary">
        No run selected. Configure and start a deterministic extraction run, or pick one from History.
      </div>
    );
  }

  const chosenIds = Object.entries(checkedIds)
    .filter(([, v]) => v)
    .map(([k]) => k);

  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs text-text-primary">{run.run_id}</span>
              <span className="rounded bg-surface-2 px-2 py-0.5 text-[11px] font-medium uppercase text-emerald-300">
                {run.status}
              </span>
            </div>
            <div className="text-xs text-text-secondary mt-0.5">
              Domain: {run.domain} · Docs: {run.document_count} · Segments: {run.segment_count} ·
              Unified Candidates: {run.candidate_count}
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            {busy && (
              <button
                type="button"
                onClick={onCancel}
                className="rounded border border-rose-500/40 px-3 py-1 text-xs text-rose-300"
              >
                Cancel Run
              </button>
            )}
            <a
              href={exportRunUrl(run.run_id, "json")}
              download={`${run.run_id}.json`}
              className="rounded border border-border-subtle px-2.5 py-1 text-xs text-text-secondary hover:text-text-primary"
            >
              Export JSON
            </a>
            <a
              href={exportRunUrl(run.run_id, "csv")}
              download={`${run.run_id}.csv`}
              className="rounded border border-border-subtle px-2.5 py-1 text-xs text-text-secondary hover:text-text-primary"
            >
              Export CSV
            </a>
            <a
              href={exportRunUrl(run.run_id, "skos_ttl")}
              download={`${run.run_id}.ttl`}
              className="rounded border border-border-subtle px-2.5 py-1 text-xs text-text-secondary hover:text-text-primary"
            >
              Export SKOS
            </a>
            <button
              type="button"
              disabled={!apiKey || candidates.length === 0}
              onClick={() => onPromote(chosenIds.length > 0 ? chosenIds : undefined)}
              title={apiKey ? "Push as proposed to Knowledge Studio" : "Enter API Key in header to promote"}
              className="rounded bg-emerald-600 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-40"
            >
              Promote {chosenIds.length > 0 ? `(${chosenIds.length})` : "All"} to Studio
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {run.extractor_summaries.map((s) => (
            <div
              key={s.extractor_id}
              className="rounded border border-border-subtle bg-surface-0 px-3 py-2 text-xs"
            >
              <div className="flex items-center justify-between">
                <span className="font-mono font-medium text-text-primary">{s.extractor_id}</span>
                <span
                  className={
                    s.status === "completed" ? "text-emerald-400" : "text-rose-400"
                  }
                >
                  {s.status}
                </span>
              </div>
              <div className="mt-1 text-[11px] text-text-secondary">
                {s.mention_count} mentions · {s.unique_terms} unique · {s.duration_ms} ms
              </div>
              {s.error && <div className="mt-1 text-[11px] text-rose-400">{s.error}</div>}
            </div>
          ))}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <input
          type="text"
          placeholder="Search candidates..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="w-64 rounded border border-border-subtle bg-surface-1 px-2.5 py-1.5 text-xs text-text-primary"
        />
        <select
          value={extractorFilter}
          onChange={(e) => setExtractorFilter(e.target.value)}
          className="rounded border border-border-subtle bg-surface-1 px-2.5 py-1.5 text-xs text-text-primary"
        >
          <option value="all">All Extractors</option>
          {run.selected_extractors.map((ext) => (
            <option key={ext} value={ext}>
              {ext}
            </option>
          ))}
        </select>
        <select
          value={layerFilter}
          onChange={(e) => setLayerFilter(e.target.value)}
          className="rounded border border-border-subtle bg-surface-1 px-2.5 py-1.5 text-xs text-text-primary"
        >
          <option value="all">All Layers</option>
          <option value="vocabulary">Vocabulary</option>
          <option value="metadata">Metadata</option>
          <option value="process_rule">Process Rule</option>
          <option value="noise">Noise</option>
        </select>
        <span className="text-xs text-text-secondary">
          Showing {filtered.length} of {candidates.length}
        </span>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2 overflow-auto rounded-lg border border-border-subtle bg-surface-1 max-h-[520px]">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-surface-2 text-text-secondary">
              <tr>
                <th className="p-2 w-8">Sel</th>
                <th className="p-2">Preferred Label</th>
                <th className="p-2">Kind</th>
                <th className="p-2">Suggested</th>
                <th className="p-2">Score</th>
                <th className="p-2">Extractors</th>
                <th className="p-2">Ev.</th>
                <th className="p-2">Hints</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-subtle">
              {filtered.map((c) => (
                <tr
                  key={c.candidate_id}
                  onClick={() => setSelectedCand(c)}
                  className={`cursor-pointer hover:bg-surface-2 ${selectedCand?.candidate_id === c.candidate_id ? "bg-surface-2" : ""
                    }`}
                >
                  <td className="p-2" onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      checked={Boolean(checkedIds[c.candidate_id])}
                      onChange={(e) =>
                        setCheckedIds((prev) => ({
                          ...prev,
                          [c.candidate_id]: e.target.checked,
                        }))
                      }
                    />
                  </td>
                  <td className="p-2 font-medium text-text-primary">{c.pref_label}</td>
                  <td className="p-2 text-text-secondary">{c.kind}</td>
                  <td className="p-2">
                    {(() => {
                      const layer = c.triage?.suggested_layer ?? "vocabulary";
                      return (
                        <span
                          title={c.triage?.triage_reason || "Advisory layer suggestion"}
                          className={`inline-block rounded border px-1.5 py-0.5 text-[10px] font-medium ${LAYER_BADGE_STYLES[layer]}`}
                        >
                          {LAYER_LABELS[layer]}
                        </span>
                      );
                    })()}
                  </td>
                  <td className="p-2 font-mono text-emerald-300">{c.composite_score.toFixed(3)}</td>
                  <td className="p-2">
                    <div className="flex flex-wrap gap-1">
                      {c.extractors.map((ex) => (
                        <span
                          key={ex}
                          className="rounded bg-surface-0 px-1.5 py-0.5 font-mono text-[10px] text-text-secondary"
                        >
                          {ex}
                        </span>
                      ))}
                    </div>
                  </td>
                  <td className="p-2 text-text-secondary">{c.evidence.length}</td>
                  <td className="p-2 text-text-secondary">
                    {c.duplicate_of_suggestions.length}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 text-xs space-y-3 max-h-[520px] overflow-auto">
          {!selectedCand ? (
            <div className="text-text-secondary">
              Click a candidate row to inspect verbatim evidence provenance, scoring breakdown, and
              RapidFuzz relation hints.
            </div>
          ) : (
            <>
              <div>
                <div className="text-sm font-semibold text-text-primary">
                  {selectedCand.pref_label}
                </div>
                <div className="font-mono text-[11px] text-text-secondary">
                  norm: {selectedCand.normalized_label} · lemma: {selectedCand.lemma_form}
                </div>
                {selectedCand.definition && (
                  <p className="mt-1.5 text-text-primary">{selectedCand.definition}</p>
                )}
              </div>

              {selectedCand.definitions && selectedCand.definitions.length > 0 && (
                <div className="border-t border-border-subtle pt-2 space-y-1.5">
                  <div className="font-semibold text-text-primary">
                    Definitions ({selectedCand.definitions.length})
                  </div>
                  <div className="space-y-1.5 max-h-48 overflow-y-auto pr-1">
                    {selectedCand.definitions.map((d) => {
                      const ctxParts = [
                        d.context.department,
                        d.context.application,
                        d.context.process,
                      ].filter(Boolean);
                      return (
                        <div
                          key={d.definition_id}
                          className="rounded border border-border-subtle bg-surface-base/40 p-2 space-y-1"
                        >
                          <div className="text-text-primary">{d.text}</div>
                          <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-text-secondary">
                            {ctxParts.length > 0 && (
                              <span className="rounded bg-surface-elevated px-1.5 py-0.5 text-text-primary">
                                {ctxParts.join(" / ")}
                              </span>
                            )}
                            <span>src: {d.context_source}</span>
                            <span>method: {d.extraction_method || "unknown"}</span>
                            <span>status: {d.status}</span>
                            <span>{d.quote_grounded ? "grounded" : "ungrounded"}</span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {selectedCand.triage && (
                <div className="border-t border-border-subtle pt-2 space-y-1">
                  <div className="font-semibold text-text-primary">Triage Advisory</div>
                  <div className="flex items-center gap-2">
                    <span
                      className={`inline-block rounded border px-1.5 py-0.5 text-[10px] font-medium ${LAYER_BADGE_STYLES[selectedCand.triage.suggested_layer]
                        }`}
                    >
                      {LAYER_LABELS[selectedCand.triage.suggested_layer]}
                    </span>
                    {selectedCand.triage.metadata_role && (
                      <span className="font-mono text-[11px] text-text-secondary">
                        role: {selectedCand.triage.metadata_role}
                      </span>
                    )}
                    <span className="font-mono text-[11px] text-text-secondary">
                      conf: {selectedCand.triage.rule_confidence.toFixed(2)}
                    </span>
                  </div>
                  {selectedCand.triage.triage_reason && (
                    <div className="text-[11px] text-text-secondary">
                      {selectedCand.triage.triage_reason}
                    </div>
                  )}
                  <div className="text-[10px] italic text-text-secondary">
                    This is an advisory suggestion. You make the final decision.
                  </div>
                </div>
              )}

              <div className="border-t border-border-subtle pt-2">
                <div className="font-semibold text-text-primary mb-1">Scoring Breakdown</div>
                <div className="grid grid-cols-2 gap-1 font-mono text-[11px] text-text-secondary">
                  {Object.entries(selectedCand.signals).map(([k, v]) => (
                    <div key={k}>
                      {k}: <span className="text-text-primary">{String(v)}</span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="border-t border-border-subtle pt-2 space-y-1.5">
                <div className="font-semibold text-text-primary">
                  Verbatim Evidence ({selectedCand.evidence.length})
                </div>
                {selectedCand.evidence.map((ev, i) => (
                  <div key={i} className="rounded bg-surface-0 p-2 space-y-1">
                    <div className="flex justify-between font-mono text-[10px] text-text-secondary">
                      <span>{ev.extractor_id}</span>
                      <span>
                        {ev.doc_id} [{ev.start_char}:{ev.end_char}]
                      </span>
                    </div>
                    <blockquote className="border-l-2 border-accent-primary pl-2 text-text-primary">
                      {ev.quote}
                    </blockquote>
                  </div>
                ))}
              </div>

              {selectedCand.duplicate_of_suggestions.length > 0 && (
                <div className="border-t border-border-subtle pt-2 space-y-1">
                  <div className="font-semibold text-text-primary">
                    Relation Hints (Review Required)
                  </div>
                  {selectedCand.duplicate_of_suggestions.map((h, i) => (
                    <div key={i} className="rounded bg-surface-0 p-1.5 text-[11px]">
                      <span className="font-mono text-amber-300">{h.relation_type}</span> →{" "}
                      <span className="text-text-primary">{h.target_label}</span> (
                      {h.score.toFixed(2)}, {h.reason})
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

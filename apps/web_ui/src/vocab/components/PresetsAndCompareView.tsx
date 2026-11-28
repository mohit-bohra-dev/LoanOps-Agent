import { useState } from "react";
import type { RunComparison, VocabPresetRecord, VocabRunRecord } from "../types";

interface Props {
  runs: VocabRunRecord[];
  presets: VocabPresetRecord[];
  onLoadPreset: (p: VocabPresetRecord) => void;
  onSavePreset: (name: string, description: string) => void;
  onSelectRun: (run: VocabRunRecord) => void;
  onCompare: (baseId: string, targetId: string) => Promise<RunComparison>;
}

export function PresetsAndCompareView({
  runs,
  presets,
  onLoadPreset,
  onSavePreset,
  onSelectRun,
  onCompare,
}: Props) {
  const [presetName, setPresetName] = useState("");
  const [presetDesc, setPresetDesc] = useState("");
  const [baseId, setBaseId] = useState(runs[1]?.run_id ?? "");
  const [targetId, setTargetId] = useState(runs[0]?.run_id ?? "");
  const [diff, setDiff] = useState<RunComparison | null>(null);

  async function runDiff() {
    if (!baseId || !targetId) return;
    setDiff(await onCompare(baseId, targetId));
  }

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-3">
        <h3 className="text-sm font-semibold text-text-primary">Saved Presets</h3>
        <div className="flex gap-2 text-xs">
          <input
            type="text"
            placeholder="Preset name"
            value={presetName}
            onChange={(e) => setPresetName(e.target.value)}
            className="flex-1 rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
          />
          <input
            type="text"
            placeholder="Description"
            value={presetDesc}
            onChange={(e) => setPresetDesc(e.target.value)}
            className="flex-1 rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
          />
          <button
            type="button"
            disabled={!presetName.trim()}
            onClick={() => {
              onSavePreset(presetName.trim(), presetDesc.trim());
              setPresetName("");
              setPresetDesc("");
            }}
            className="rounded bg-accent-primary px-3 py-1 text-white disabled:opacity-40"
          >
            Save Current
          </button>
        </div>

        <div className="space-y-2 max-h-72 overflow-auto">
          {presets.map((p) => (
            <div
              key={p.preset_id}
              className="flex items-center justify-between rounded border border-border-subtle bg-surface-0 p-2 text-xs"
            >
              <div>
                <div className="font-medium text-text-primary">{p.name}</div>
                <div className="text-[11px] text-text-secondary">
                  {p.selected_extractors.join(", ")}
                </div>
              </div>
              <button
                type="button"
                onClick={() => onLoadPreset(p)}
                className="rounded border border-border-subtle px-2.5 py-1 text-xs text-text-primary hover:bg-surface-2"
              >
                Load
              </button>
            </div>
          ))}
        </div>
      </div>

      <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-3">
        <h3 className="text-sm font-semibold text-text-primary">Cross-Run Comparison</h3>
        <div className="flex flex-wrap gap-2 text-xs">
          <select
            value={baseId}
            onChange={(e) => setBaseId(e.target.value)}
            className="flex-1 rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
          >
            <option value="">Select base run...</option>
            {runs.map((r) => (
              <option key={r.run_id} value={r.run_id}>
                {r.run_id} ({r.candidate_count})
              </option>
            ))}
          </select>
          <select
            value={targetId}
            onChange={(e) => setTargetId(e.target.value)}
            className="flex-1 rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
          >
            <option value="">Select target run...</option>
            {runs.map((r) => (
              <option key={r.run_id} value={r.run_id}>
                {r.run_id} ({r.candidate_count})
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={!baseId || !targetId}
            onClick={() => void runDiff()}
            className="rounded bg-accent-primary px-3 py-1 text-white disabled:opacity-40"
          >
            Compare
          </button>
        </div>

        {diff && (
          <div className="rounded border border-border-subtle bg-surface-0 p-3 text-xs space-y-2">
            <div className="flex gap-4">
              <span>Jaccard Overlap: <strong>{(diff.jaccard_overlap * 100).toFixed(1)}%</strong></span>
              <span>Overlap: <strong>{diff.overlap_count}</strong></span>
              <span className="text-emerald-400">+{diff.added_terms.length} added</span>
              <span className="text-rose-400">-{diff.removed_terms.length} removed</span>
            </div>
          </div>
        )}

        <div className="border-t border-border-subtle pt-2">
          <div className="text-xs font-medium text-text-secondary mb-1">Recent Runs</div>
          <div className="space-y-1 max-h-40 overflow-auto">
            {runs.map((r) => (
              <button
                key={r.run_id}
                type="button"
                onClick={() => onSelectRun(r)}
                className="flex w-full items-center justify-between rounded px-2 py-1 text-left text-xs hover:bg-surface-2"
              >
                <span className="font-mono text-text-primary">{r.run_id}</span>
                <span className="text-text-secondary">
                  {r.status} · {r.candidate_count} terms
                </span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

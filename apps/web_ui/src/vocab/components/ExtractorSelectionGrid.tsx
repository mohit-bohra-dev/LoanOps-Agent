import { useState } from "react";
import type { ExtractorId, ExtractorMetadata } from "../types";

interface Props {
  extractors: ExtractorMetadata[];
  selected: ExtractorId[];
  onChange: (next: ExtractorId[]) => void;
}

const BADGE_STYLE: Record<string, string> = {
  recommended: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
  baseline: "bg-sky-500/20 text-sky-300 border-sky-500/40",
  experimental: "bg-amber-500/20 text-amber-300 border-amber-500/40",
};

export function ExtractorSelectionGrid({ extractors, selected, onChange }: Props) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  function toggle(id: ExtractorId) {
    if (selected.includes(id)) {
      onChange(selected.filter((x) => x !== id));
    } else {
      onChange([...selected, id]);
    }
  }

  function selectAll() {
    onChange(extractors.map((e) => e.extractor_id));
  }

  function clearAll() {
    onChange([]);
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-sm font-semibold text-text-primary">
            Deterministic Extractors ({selected.length} selected)
          </h3>
          <p className="text-xs text-text-secondary">
            Zero LLMs, zero embeddings. Select one or more extractors to run in this job.
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={selectAll}
            className="rounded border border-border-subtle px-2.5 py-1 text-xs text-text-secondary hover:text-text-primary"
          >
            Select All
          </button>
          <button
            type="button"
            onClick={clearAll}
            className="rounded border border-border-subtle px-2.5 py-1 text-xs text-text-secondary hover:text-text-primary"
          >
            Clear All
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
        {extractors.map((ext) => {
          const isSelected = selected.includes(ext.extractor_id);
          const isExpanded = Boolean(expanded[ext.extractor_id]);
          return (
            <div
              key={ext.extractor_id}
              className={`rounded-lg border p-3 transition-colors ${
                isSelected
                  ? "border-accent-primary bg-surface-2"
                  : "border-border-subtle bg-surface-1"
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <label className="flex cursor-pointer items-start gap-2">
                  <input
                    type="checkbox"
                    checked={isSelected}
                    onChange={() => toggle(ext.extractor_id)}
                    className="mt-1 h-4 w-4 accent-accent-primary"
                  />
                  <div>
                    <div className="text-sm font-medium text-text-primary">
                      {ext.display_name}
                    </div>
                    <div className="text-[11px] text-text-secondary">{ext.technique}</div>
                  </div>
                </label>
                <span
                  className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-medium uppercase ${
                    BADGE_STYLE[ext.badge] ?? BADGE_STYLE.baseline
                  }`}
                >
                  {ext.badge}
                </span>
              </div>

              <div className="mt-2 flex items-center justify-between text-[11px]">
                <span
                  className={
                    ext.health.available ? "text-emerald-400" : "text-amber-400"
                  }
                >
                  {ext.health.available ? "● Ready" : "○ Missing dep"} ({ext.health.version})
                </span>
                <button
                  type="button"
                  onClick={() =>
                    setExpanded((prev) => ({
                      ...prev,
                      [ext.extractor_id]: !prev[ext.extractor_id],
                    }))
                  }
                  className="text-text-secondary underline hover:text-text-primary"
                >
                  {isExpanded ? "Hide details" : "Details"}
                </button>
              </div>

              {isExpanded && (
                <div className="mt-2 space-y-1.5 border-t border-border-subtle pt-2 text-[11px] text-text-secondary">
                  <p>{ext.description}</p>
                  <div>
                    <span className="font-medium text-emerald-300">Strengths:</span>{" "}
                    {ext.strengths.join("; ")}
                  </div>
                  <div>
                    <span className="font-medium text-amber-300">Tradeoffs:</span>{" "}
                    {ext.tradeoffs.join("; ")}
                  </div>
                  {!ext.health.available && ext.health.install_hint && (
                    <div className="rounded bg-surface-0 p-1.5 font-mono text-[10px] text-amber-300">
                      {ext.health.install_hint}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

import type { ExtractorId, ValidationReport } from "../types";

interface Props {
  selected: ExtractorId[];
  domain: string;
  validation: ValidationReport | null;
  busy: boolean;
  onValidate: () => void;
  onStart: () => void;
}

export function RunPreviewPanel({
  selected,
  domain,
  validation,
  busy,
  onValidate,
  onStart,
}: Props) {
  return (
    <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-text-primary">Run Preview & Validation</h3>
          <p className="text-xs text-text-secondary">
            Domain: <span className="font-mono text-text-primary">{domain}</span> · Extractors:{" "}
            <span className="font-mono text-text-primary">
              {selected.length > 0 ? selected.join(", ") : "none"}
            </span>
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={busy || selected.length === 0}
            onClick={onValidate}
            className="rounded border border-border-subtle px-3 py-1.5 text-xs text-text-primary hover:bg-surface-2 disabled:opacity-40"
          >
            Validate & Estimate
          </button>
          <button
            type="button"
            disabled={busy || selected.length === 0}
            onClick={onStart}
            className="rounded bg-accent-primary px-4 py-1.5 text-xs font-medium text-white hover:opacity-90 disabled:opacity-40"
          >
            {busy ? "Running..." : "Start Extraction Run"}
          </button>
        </div>
      </div>

      {validation && (
        <div className="rounded border border-border-subtle bg-surface-0 p-3 text-xs space-y-1.5">
          <div className="flex items-center gap-4">
            <span className={validation.valid ? "text-emerald-400" : "text-rose-400"}>
              {validation.valid ? "✓ Config valid" : "✗ Validation errors"}
            </span>
            <span className="text-text-secondary">
              Segments: <strong className="text-text-primary">{validation.estimated_segments}</strong>
            </span>
            <span className="text-text-secondary">
              Chars: <strong className="text-text-primary">{validation.estimated_chars}</strong>
            </span>
            <span className="text-text-secondary">
              Est. CPU: <strong className="text-text-primary">{validation.estimated_duration_ms} ms</strong>
            </span>
          </div>
          {validation.errors.map((err, i) => (
            <div key={i} className="text-rose-400">
              • {err}
            </div>
          ))}
          {validation.warnings.map((w, i) => (
            <div key={i} className="text-amber-400">
              ⚠ {w}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

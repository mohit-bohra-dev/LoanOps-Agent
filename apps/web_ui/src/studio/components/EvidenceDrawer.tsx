import type { Evidence } from "../types";

type Props = {
  evidence: Evidence[];
  onClose: () => void;
};

function formatLocator(loc: Record<string, unknown> | undefined): string {
  if (!loc) return "";
  const file = loc.file != null ? String(loc.file) : "";
  const line = loc.line != null ? String(loc.line) : "";
  if (file) return line ? `${file}:${line}` : file;
  if (loc.pointer != null) return String(loc.pointer);
  if (loc.symbol_fqn != null) return String(loc.symbol_fqn);
  try {
    return JSON.stringify(loc);
  } catch {
    return "";
  }
}

function sourceBadge(sourceType: string | undefined): string {
  const t = (sourceType || "sop_section").toLowerCase();
  if (t.includes("roslyn") || t.includes("code")) return "bg-sky-500/20 text-sky-200 border-sky-500/40";
  if (t.includes("openapi") || t.includes("schema"))
    return "bg-violet-500/20 text-violet-200 border-violet-500/40";
  return "bg-emerald-500/20 text-emerald-200 border-emerald-500/40";
}

export function EvidenceDrawer({ evidence, onClose }: Props) {
  return (
    <div className="fixed inset-y-0 right-0 w-full max-w-md z-[70] border-l border-surface-3 bg-surface-0 shadow-xl flex flex-col">
      <header className="flex items-center justify-between gap-2 px-4 py-3 border-b border-surface-3">
        <h2 className="text-sm font-semibold">Evidence</h2>
        <button type="button" className="text-sm text-text-secondary underline" onClick={onClose}>
          Close
        </button>
      </header>
      <div className="flex-1 overflow-auto p-4 space-y-3 text-xs">
        {evidence.length === 0 && <p className="text-text-muted">No evidence attached.</p>}
        {evidence.map((e, i) => {
          const sourceType = e.source_type || (e.page_id ? "sop_section" : "unknown");
          const locator = formatLocator(e.locator);
          return (
            <div key={i} className="rounded border border-surface-3 bg-surface-1 p-3 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`text-[10px] px-2 py-0.5 rounded border font-mono ${sourceBadge(sourceType)}`}
                >
                  {sourceType}
                </span>
                {e.stale ? (
                  <span className="text-[10px] px-2 py-0.5 rounded border border-amber-500/40 text-amber-200 bg-amber-500/10">
                    stale
                  </span>
                ) : null}
              </div>
              <p className="font-mono text-text-muted">
                {e.source_id || e.page_id || "—"}
                {e.section_key ? ` · ${e.section_key}` : ""}
              </p>
              {e.source_version ? (
                <p className="font-mono text-[10px] text-text-muted">ver {e.source_version}</p>
              ) : null}
              {locator ? (
                <p className="font-mono text-[10px] text-text-secondary truncate" title={locator}>
                  {locator}
                </p>
              ) : null}
              <p className="text-text-primary whitespace-pre-wrap">{e.quote || ""}</p>
              {e.quote_hash ? (
                <p className="font-mono text-text-muted text-[10px]">hash {e.quote_hash}</p>
              ) : null}
              {e.source_url ? (
                <a
                  href={e.source_url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-brand-300 underline"
                >
                  Open source
                </a>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}

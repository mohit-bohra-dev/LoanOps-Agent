type Evidence = {
  page_id?: string;
  section_key?: string;
  quote?: string;
  source_url?: string;
};

type Props = {
  evidence: Evidence[];
  onClose: () => void;
};

export function EvidenceDrawer({ evidence, onClose }: Props) {
  return (
    <div className="fixed inset-y-0 right-0 w-full max-w-md z-[70] border-l border-surface-3 bg-surface-0 shadow-xl flex flex-col">
      <header className="flex items-center justify-between gap-2 px-4 py-3 border-b border-surface-3">
        <h2 className="text-sm font-semibold">SOP evidence</h2>
        <button type="button" className="text-sm text-text-secondary underline" onClick={onClose}>
          Close
        </button>
      </header>
      <div className="flex-1 overflow-auto p-4 space-y-3 text-xs">
        {evidence.length === 0 && (
          <p className="text-text-muted">No evidence attached.</p>
        )}
        {evidence.map((e, i) => (
          <div key={i} className="rounded border border-surface-3 bg-surface-1 p-3 space-y-1">
            <p className="font-mono text-text-muted">
              {e.page_id || "—"} {e.section_key ? `· ${e.section_key}` : ""}
            </p>
            <p className="text-text-primary whitespace-pre-wrap">{e.quote || ""}</p>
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
        ))}
      </div>
    </div>
  );
}

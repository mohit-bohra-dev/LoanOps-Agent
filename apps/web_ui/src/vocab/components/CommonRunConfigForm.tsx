import type { CommonRunConfig } from "../types";

interface Props {
  config: CommonRunConfig;
  inlineText: string;
  onChange: (next: CommonRunConfig) => void;
  onInlineTextChange: (next: string) => void;
}

const SOURCE_OPTIONS = [
  { id: "sop_page", label: "SOP Markdown" },
  { id: "confluence_page", label: "Confluence Cache" },
  { id: "sql_ddl", label: "SQL / DDL Schemas" },
  { id: "inline_text", label: "Ad-hoc Inline Text" },
];

export function CommonRunConfigForm({
  config,
  inlineText,
  onChange,
  onInlineTextChange,
}: Props) {
  function toggleSource(id: string) {
    const has = config.source_types.includes(id);
    onChange({
      ...config,
      source_types: has
        ? config.source_types.filter((s) => s !== id)
        : [...config.source_types, id],
    });
  }

  return (
    <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-4">
      <h3 className="text-sm font-semibold text-text-primary">
        Common Run & Shared Processing Settings
      </h3>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-4 text-xs">
        <label className="text-text-secondary">
          Domain
          <input
            type="text"
            value={config.domain}
            onChange={(e) => onChange({ ...config, domain: e.target.value })}
            className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1.5 text-text-primary"
          />
        </label>
        <label className="text-text-secondary">
          Max Segments
          <input
            type="number"
            min={1}
            max={2000}
            value={config.max_sections}
            onChange={(e) => onChange({ ...config, max_sections: Number(e.target.value) })}
            className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1.5 text-text-primary"
          />
        </label>
        <label className="text-text-secondary">
          RapidFuzz Threshold
          <input
            type="number"
            step={0.02}
            min={0.5}
            max={1}
            value={config.rapidfuzz_threshold}
            onChange={(e) =>
              onChange({ ...config, rapidfuzz_threshold: Number(e.target.value) })
            }
            className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1.5 text-text-primary"
          />
        </label>
        <label className="text-text-secondary">
          Queue Cap
          <input
            type="number"
            min={10}
            max={5000}
            value={config.queue_cap}
            onChange={(e) => onChange({ ...config, queue_cap: Number(e.target.value) })}
            className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1.5 text-text-primary"
          />
        </label>
      </div>

      <div className="flex flex-wrap gap-4 text-xs text-text-secondary">
        <span className="font-medium text-text-primary">Sources:</span>
        {SOURCE_OPTIONS.map((opt) => (
          <label key={opt.id} className="flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={config.source_types.includes(opt.id)}
              onChange={() => toggleSource(opt.id)}
            />
            {opt.label}
          </label>
        ))}
      </div>

      <div className="flex flex-wrap gap-4 text-xs text-text-secondary">
        <label className="flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={config.split_identifiers}
            onChange={(e) => onChange({ ...config, split_identifiers: e.target.checked })}
          />
          Split camelCase / snake_case
        </label>
        <label className="flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={config.numeric_code_guard}
            onChange={(e) => onChange({ ...config, numeric_code_guard: e.target.checked })}
          />
          Numeric Code Guard (Form 1098 ≠ 1099)
        </label>
        <label className="flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={config.classify_relations}
            onChange={(e) => onChange({ ...config, classify_relations: e.target.checked })}
          />
          RapidFuzz Relation & Synonym Hints
        </label>
      </div>

      <label className="block text-xs text-text-secondary">
        Ad-hoc Inline Document Text (optional — Markdown, OpenAPI, or SQL DDL)
        <textarea
          rows={3}
          placeholder="Paste SOP markdown, policy text, or schema snippet to test extractors immediately..."
          value={inlineText}
          onChange={(e) => onInlineTextChange(e.target.value)}
          className="mt-1 w-full rounded border border-border-subtle bg-surface-0 p-2 font-mono text-xs text-text-primary"
        />
      </label>
    </div>
  );
}

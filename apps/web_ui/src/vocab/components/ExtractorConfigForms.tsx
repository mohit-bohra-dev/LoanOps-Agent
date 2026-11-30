import type { ExtractorId } from "../types";

interface Props {
  selected: ExtractorId[];
  configs: Record<string, Record<string, unknown>>;
  onChange: (extractorId: ExtractorId, next: Record<string, unknown>) => void;
}

const PATTERN_GROUPS = [
  "headings",
  "definitions",
  "acronyms",
  "bold_terms",
  "codes",
  "identifiers",
] as const;

export function ExtractorConfigForms({ selected, configs, onChange }: Props) {
  if (selected.length === 0) {
    return (
      <div className="rounded border border-dashed border-border-subtle p-4 text-xs text-text-secondary">
        Select at least one extractor above to configure its parameters.
      </div>
    );
  }

  const updateField = (id: ExtractorId, key: string, val: unknown) => {
    onChange(id, { ...(configs[id] ?? {}), [key]: val });
  };

  return (
    <div className="space-y-3">
      <h3 className="text-sm font-semibold text-text-primary">
        Extractor Parameters (Conditional)
      </h3>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {selected.includes("regex_rules") && (
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 space-y-2">
            <div className="text-xs font-semibold text-text-primary">Regex & Structural Rules</div>
            <div className="flex flex-wrap gap-2">
              {PATTERN_GROUPS.map((grp) => {
                const cur = (configs.regex_rules?.enabled_pattern_groups as string[]) ?? [
                  ...PATTERN_GROUPS,
                ];
                const on = cur.includes(grp);
                return (
                  <label key={grp} className="flex items-center gap-1 text-xs text-text-secondary">
                    <input
                      type="checkbox"
                      checked={on}
                      onChange={() =>
                        updateField(
                          "regex_rules",
                          "enabled_pattern_groups",
                          on ? cur.filter((x) => x !== grp) : [...cur, grp],
                        )
                      }
                    />
                    {grp}
                  </label>
                );
              })}
            </div>
            <label className="block text-xs text-text-secondary">
              Custom Regexes (one per line)
              <textarea
                rows={2}
                value={((configs.regex_rules?.custom_patterns as string[]) ?? []).join("\n")}
                onChange={(e) =>
                  updateField(
                    "regex_rules",
                    "custom_patterns",
                    e.target.value
                      .split("\n")
                      .map((s) => s.trim())
                      .filter(Boolean),
                  )
                }
                className="mt-1 w-full rounded border border-border-subtle bg-surface-0 p-1.5 font-mono text-xs text-text-primary"
              />
            </label>
          </div>
        )}

        {selected.includes("spacy_np") && (
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 space-y-2">
            <div className="text-xs font-semibold text-text-primary">spaCy Linguistic</div>
            <div className="grid grid-cols-2 gap-2 text-xs">
              <label className="text-text-secondary">
                Min Tokens
                <input
                  type="number"
                  min={1}
                  max={6}
                  value={Number(configs.spacy_np?.min_tokens ?? 1)}
                  onChange={(e) => updateField("spacy_np", "min_tokens", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                Max Tokens
                <input
                  type="number"
                  min={1}
                  max={10}
                  value={Number(configs.spacy_np?.max_tokens ?? 5)}
                  onChange={(e) => updateField("spacy_np", "max_tokens", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
            </div>
          </div>
        )}

        {selected.includes("cvalue") && (
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 space-y-2">
            <div className="text-xs font-semibold text-text-primary">C-value / NC-value</div>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <label className="text-text-secondary">
                Min Freq
                <input
                  type="number"
                  min={1}
                  value={Number(configs.cvalue?.min_freq ?? 2)}
                  onChange={(e) => updateField("cvalue", "min_freq", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                Max N-gram
                <input
                  type="number"
                  min={2}
                  max={8}
                  value={Number(configs.cvalue?.max_ngram ?? 4)}
                  onChange={(e) => updateField("cvalue", "max_ngram", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                NC Weight
                <input
                  type="number"
                  step={0.05}
                  min={0}
                  max={1}
                  value={Number(configs.cvalue?.nc_weight ?? 0.2)}
                  onChange={(e) => updateField("cvalue", "nc_weight", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
            </div>
          </div>
        )}

        {selected.includes("yake_ext") && (
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 space-y-2">
            <div className="text-xs font-semibold text-text-primary">YAKE Statistical</div>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <label className="text-text-secondary">
                Max N-gram
                <input
                  type="number"
                  min={1}
                  max={6}
                  value={Number(configs.yake_ext?.max_ngram_size ?? 3)}
                  onChange={(e) => updateField("yake_ext", "max_ngram_size", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                Dedup Lim
                <input
                  type="number"
                  step={0.05}
                  min={0.1}
                  max={1}
                  value={Number(configs.yake_ext?.dedup_threshold ?? 0.85)}
                  onChange={(e) => updateField("yake_ext", "dedup_threshold", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                Top N
                <input
                  type="number"
                  min={5}
                  max={500}
                  value={Number(configs.yake_ext?.top_n ?? 40)}
                  onChange={(e) => updateField("yake_ext", "top_n", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
            </div>
          </div>
        )}

        {selected.includes("rake_ext") && (
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 space-y-2">
            <div className="text-xs font-semibold text-text-primary">RAKE Phrase</div>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <label className="text-text-secondary">
                Min Words
                <input
                  type="number"
                  min={1}
                  max={5}
                  value={Number(configs.rake_ext?.min_words ?? 1)}
                  onChange={(e) => updateField("rake_ext", "min_words", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                Max Words
                <input
                  type="number"
                  min={1}
                  max={8}
                  value={Number(configs.rake_ext?.max_words ?? 4)}
                  onChange={(e) => updateField("rake_ext", "max_words", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                Top N
                <input
                  type="number"
                  min={5}
                  max={500}
                  value={Number(configs.rake_ext?.top_n ?? 40)}
                  onChange={(e) => updateField("rake_ext", "top_n", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
            </div>
          </div>
        )}

        {selected.includes("textrank_ext") && (
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 space-y-2">
            <div className="text-xs font-semibold text-text-primary">TextRank Graph</div>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <label className="text-text-secondary">
                Window
                <input
                  type="number"
                  min={2}
                  max={12}
                  value={Number(configs.textrank_ext?.window_size ?? 4)}
                  onChange={(e) => updateField("textrank_ext", "window_size", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                Top K Words
                <input
                  type="number"
                  min={5}
                  max={300}
                  value={Number(configs.textrank_ext?.top_k_words ?? 35)}
                  onChange={(e) => updateField("textrank_ext", "top_k_words", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                Top N
                <input
                  type="number"
                  min={5}
                  max={500}
                  value={Number(configs.textrank_ext?.top_n ?? 40)}
                  onChange={(e) => updateField("textrank_ext", "top_n", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
            </div>
          </div>
        )}

        {selected.includes("llm_pass") && (
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 space-y-2">
            <div className="text-xs font-semibold text-text-primary">
              LLM Pass (Optional, Quote-Grounded)
            </div>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <label className="text-text-secondary">
                Max Segments
                <input
                  type="number"
                  min={1}
                  max={500}
                  value={Number(configs.llm_pass?.max_segments ?? 25)}
                  onChange={(e) => updateField("llm_pass", "max_segments", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                Max Tokens
                <input
                  type="number"
                  min={128}
                  max={4096}
                  value={Number(configs.llm_pass?.max_tokens ?? 1024)}
                  onChange={(e) => updateField("llm_pass", "max_tokens", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
              <label className="text-text-secondary">
                Temperature
                <input
                  type="number"
                  step={0.05}
                  min={0}
                  max={1}
                  value={Number(configs.llm_pass?.temperature ?? 0.1)}
                  onChange={(e) => updateField("llm_pass", "temperature", Number(e.target.value))}
                  className="mt-1 w-full rounded border border-border-subtle bg-surface-0 px-2 py-1 text-text-primary"
                />
              </label>
            </div>
            <div className="flex flex-wrap gap-4 text-xs text-text-secondary">
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={Boolean(configs.llm_pass?.require_quote_grounding ?? true)}
                  onChange={(e) =>
                    updateField("llm_pass", "require_quote_grounding", e.target.checked)
                  }
                />
                Require verbatim quote grounding
              </label>
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={Boolean(configs.llm_pass?.extract_definitions ?? true)}
                  onChange={(e) =>
                    updateField("llm_pass", "extract_definitions", e.target.checked)
                  }
                />
                Extract definitions
              </label>
            </div>
            <label className="block text-xs text-text-secondary">
              System Prompt Override (optional)
              <textarea
                rows={2}
                placeholder="Leave blank to use default quote-grounded domain extractor prompt"
                value={String(configs.llm_pass?.system_prompt_override ?? "")}
                onChange={(e) =>
                  updateField("llm_pass", "system_prompt_override", e.target.value)
                }
                className="mt-1 w-full rounded border border-border-subtle bg-surface-0 p-1.5 text-xs text-text-primary"
              />
            </label>
          </div>
        )}
      </div>
    </div>
  );
}

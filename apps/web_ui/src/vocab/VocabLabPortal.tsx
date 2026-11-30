import { useCallback, useEffect, useState } from "react";
import {
  cancelVocabRun,
  compareVocabRuns,
  fetchExtractors,
  fetchPresets,
  fetchRunCandidates,
  listVocabRuns,
  promoteRunToStudio,
  runGoldenBenchmark,
  savePreset,
  startVocabRun,
  validateRunConfig,
} from "./api";
import { CommonRunConfigForm } from "./components/CommonRunConfigForm";
import { ExtractorConfigForms } from "./components/ExtractorConfigForms";
import { ExtractorSelectionGrid } from "./components/ExtractorSelectionGrid";
import { PresetsAndCompareView } from "./components/PresetsAndCompareView";
import { RunPreviewPanel } from "./components/RunPreviewPanel";
import { RunResultsWorkspace } from "./components/RunResultsWorkspace";
import type {
  CommonRunConfig,
  ExtractorId,
  ExtractorMetadata,
  RunRequestConfig,
  ValidationReport,
  VocabCandidateRecord,
  VocabPresetRecord,
  VocabRunRecord,
} from "./types";

type Tab = "configure" | "results" | "compare" | "benchmark";

const DEFAULT_COMMON: CommonRunConfig = {
  domain: "escrow",
  source_types: ["sop_page", "confluence_page"],
  space_keys: null,
  max_sections: 50,
  language: "en",
  lowercase_normalize: true,
  split_identifiers: true,
  strip_stopwords: false,
  rapidfuzz_threshold: 0.84,
  numeric_code_guard: true,
  classify_relations: true,
  classify_max_pairs: 30,
  queue_cap: 200,
  scoring_version: "termhood-v2",
  weight_cvalue: 0.3,
  weight_df: 0.2,
  weight_weirdness: 0.15,
  weight_source_family: 0.15,
  weight_extractor_agreement: 0.15,
  weight_freq: 0.05,
  emit_nesting_hints: true,
  enable_structured: false,
  rebuild_structured_index: false,
  save_extraction_run: true,
};

export function VocabLabPortal({
  initialDomain = "escrow",
  apiKey = "",
  onClose,
}: {
  initialDomain?: string;
  apiKey?: string;
  onClose?: () => void;
}) {
  const [tab, setTab] = useState<Tab>("configure");
  const [extractors, setExtractors] = useState<ExtractorMetadata[]>([]);
  const [selected, setSelected] = useState<ExtractorId[]>([
    "regex_rules",
    "cvalue",
    "yake_ext",
    "rake_ext",
  ]);
  const [extractorConfigs, setExtractorConfigs] = useState<
    Record<string, Record<string, unknown>>
  >({});
  const [common, setCommon] = useState<CommonRunConfig>({
    ...DEFAULT_COMMON,
    domain: initialDomain,
  });
  const [inlineText, setInlineText] = useState("");
  const [validation, setValidation] = useState<ValidationReport | null>(null);
  const [activeRun, setActiveRun] = useState<VocabRunRecord | null>(null);
  const [candidates, setCandidates] = useState<VocabCandidateRecord[]>([]);
  const [runs, setRuns] = useState<VocabRunRecord[]>([]);
  const [presets, setPresets] = useState<VocabPresetRecord[]>([]);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [keyInput, setKeyInput] = useState(apiKey);
  const [benchResult, setBenchResult] = useState<Awaited<
    ReturnType<typeof runGoldenBenchmark>
  > | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [exts, rList, pList] = await Promise.all([
        fetchExtractors(),
        listVocabRuns(),
        fetchPresets(),
      ]);
      setExtractors(exts);
      setRuns(rList);
      setPresets(pList);
    } catch (err) {
      setNote(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  function buildRequest(): RunRequestConfig {
    return {
      selected_extractors: selected,
      common_config: common,
      extractor_configs: extractorConfigs,
      inline_texts: inlineText.trim()
        ? [{ doc_id: "inline-ui", title: "Inline Input", text: inlineText }]
        : [],
    };
  }

  async function handleValidate() {
    setBusy(true);
    setNote("");
    try {
      const rep = await validateRunConfig(buildRequest());
      setValidation(rep);
    } catch (err) {
      setNote(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleStart() {
    setBusy(true);
    setNote("");
    try {
      const res = await startVocabRun(buildRequest());
      setActiveRun(res.run);
      const cands = await fetchRunCandidates(res.run.run_id);
      setCandidates(cands);
      setTab("results");
      await loadAll();
    } catch (err) {
      setNote(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleSelectRun(run: VocabRunRecord) {
    setActiveRun(run);
    const cands = await fetchRunCandidates(run.run_id);
    setCandidates(cands);
    setTab("results");
  }

  async function handlePromote(candidateIds?: string[]) {
    if (!activeRun) return;
    try {
      const res = await promoteRunToStudio(activeRun.run_id, common.domain, keyInput, candidateIds);
      setNote(`Promoted ${res.promoted_count} proposed candidates to ${res.domain} Knowledge Studio.`);
    } catch (err) {
      setNote(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleBenchmark() {
    setBusy(true);
    setNote("");
    try {
      const res = await runGoldenBenchmark({
        domain: common.domain,
        gold_grades: {
          "escrow shortage": "term",
          "escrow analysis": "term",
          "forbearance plan": "term",
        },
        inline_texts: inlineText.trim()
          ? [{ doc_id: "bench-inline", title: "Inline Benchmark", text: inlineText }]
          : [],
      });
      setBenchResult(res);
    } catch (err) {
      setNote(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex h-full flex-col bg-surface-0 text-text-primary p-4 overflow-auto space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border-subtle pb-3">
        <div>
          <h2 className="text-base font-semibold">Vocabulary Lab</h2>
          <p className="text-xs text-text-secondary">
            Deterministic-first multi-extractor vocabulary workbench with optional LLM pass, verbatim provenance & RapidFuzz hints
          </p>
        </div>
        <div className="flex items-center gap-2">
          <input
            type="password"
            placeholder="X-API-Key (for Promote)"
            value={keyInput}
            onChange={(e) => setKeyInput(e.target.value)}
            className="w-44 rounded border border-border-subtle bg-surface-1 px-2 py-1 text-xs"
          />
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              className="rounded border border-border-subtle px-2.5 py-1 text-xs text-text-secondary hover:text-text-primary"
            >
              Close
            </button>
          )}
        </div>
      </div>

      <div className="flex gap-2 border-b border-border-subtle pb-2 text-xs">
        {(
          [
            ["configure", "Configure Run"],
            ["results", "Active Run & Results"],
            ["compare", "Compare & Presets"],
            ["benchmark", "Golden Evaluation"],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={`rounded px-3 py-1.5 font-medium ${
              tab === id
                ? "bg-accent-primary text-white"
                : "text-text-secondary hover:bg-surface-1"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {note && (
        <div className="rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-300">
          {note}
        </div>
      )}

      {tab === "configure" && (
        <div className="space-y-4">
          <ExtractorSelectionGrid
            extractors={extractors}
            selected={selected}
            onChange={setSelected}
          />
          <ExtractorConfigForms
            selected={selected}
            configs={extractorConfigs}
            onChange={(id, next) =>
              setExtractorConfigs((prev) => ({ ...prev, [id]: next }))
            }
          />
          <CommonRunConfigForm
            config={common}
            inlineText={inlineText}
            onChange={setCommon}
            onInlineTextChange={setInlineText}
          />
          <RunPreviewPanel
            selected={selected}
            domain={common.domain}
            validation={validation}
            busy={busy}
            onValidate={() => void handleValidate()}
            onStart={() => void handleStart()}
          />
        </div>
      )}

      {tab === "results" && (
        <RunResultsWorkspace
          run={activeRun}
          candidates={candidates}
          apiKey={keyInput}
          busy={busy}
          onCancel={() => activeRun && void cancelVocabRun(activeRun.run_id)}
          onPromote={(ids) => void handlePromote(ids)}
        />
      )}

      {tab === "compare" && (
        <PresetsAndCompareView
          runs={runs}
          presets={presets}
          onLoadPreset={(p) => {
            setSelected(p.selected_extractors as ExtractorId[]);
            setExtractorConfigs(p.extractor_configs);
            setTab("configure");
          }}
          onSavePreset={(name, desc) => {
            void savePreset({
              name,
              description: desc,
              selected_extractors: selected,
              common_config: common as unknown as Record<string, unknown>,
              extractor_configs: extractorConfigs,
            }).then(() => loadAll());
          }}
          onSelectRun={(r) => void handleSelectRun(r)}
          onCompare={compareVocabRuns}
        />
      )}

      {tab === "benchmark" && (
        <div className="space-y-3">
          <div className="flex items-center justify-between rounded-lg border border-border-subtle bg-surface-1 p-4">
            <div className="text-xs text-text-secondary">
              Run 5-way deterministic benchmark (Regex, spaCy, C-value, YAKE/RAKE, Hybrid)
            </div>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleBenchmark()}
              className="rounded bg-accent-primary px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40"
            >
              {busy ? "Benchmarking..." : "Run 5-Way Benchmark"}
            </button>
          </div>
          {benchResult && (
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 text-xs space-y-2">
              <div>
                Best Benchmark: <strong className="text-emerald-400">{benchResult.best_benchmark}</strong>
              </div>
              <table className="w-full text-left">
                <thead className="text-text-secondary">
                  <tr>
                    <th className="p-1.5">Benchmark</th>
                    <th className="p-1.5">Candidates</th>
                    <th className="p-1.5">Wall Time</th>
                    <th className="p-1.5">Exact F1</th>
                    <th className="p-1.5">Partial F1</th>
                    <th className="p-1.5">Ev. Validity</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border-subtle">
                  {benchResult.results.map((r) => (
                    <tr key={r.benchmark}>
                      <td className="p-1.5 font-mono">{r.benchmark}</td>
                      <td className="p-1.5">{r.candidate_count}</td>
                      <td className="p-1.5">{r.wall_time_ms} ms</td>
                      <td className="p-1.5">{String(r.metrics.exact_f1 ?? 0)}</td>
                      <td className="p-1.5">{String(r.metrics.partial_f1 ?? 0)}</td>
                      <td className="p-1.5">{String(r.metrics.evidence_validity ?? 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

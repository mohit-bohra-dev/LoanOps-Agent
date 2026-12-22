import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { BarChart3, CheckCircle2, ChevronDown, ChevronRight, Play, RefreshCw, XCircle } from "lucide-react";

const API = import.meta.env.VITE_AGENT_API_URL ?? "http://127.0.0.1:8000";

export type BenchmarkQueryResult = {
  id: string;
  query: string;
  kind: string;
  application_id: string | null;
  expected_public_ids: string[];
  baseline_tokens: number;
  graph_tokens: number;
  tokens_saved: number;
  savings_pct: number;
  reduction_ratio: number;
  baseline_hit: boolean;
  graph_hit: boolean;
  baseline_ops_returned: number;
  graph_ops_returned: number;
  baseline_payload_chars: number;
  graph_payload_chars: number;
};

export type KindBreakdown = {
  kind: string;
  queries: number;
  avg_baseline_tokens: number;
  avg_graph_tokens: number;
  savings_pct: number;
  reduction_ratio: number;
  baseline_hit_rate: number;
  graph_hit_rate: number;
};

export type BenchmarkSummary = {
  total_queries: number;
  avg_baseline_tokens: number;
  avg_graph_tokens: number;
  p95_baseline_tokens: number;
  p95_graph_tokens: number;
  total_baseline_tokens: number;
  total_graph_tokens: number;
  total_tokens_saved: number;
  savings_pct: number;
  reduction_ratio: number;
  baseline_hit_rate: number;
  graph_hit_rate: number;
  cost_saved_per_1k_usd: number;
};

export type GraphBenchmarkReport = {
  report_id: string;
  name: string;
  created_at: string;
  fixture: string;
  tokenizer: string;
  mode: string;
  input_price_per_1m_usd: number;
  corpus_apps: number;
  corpus_operations: number;
  summary: BenchmarkSummary;
  by_kind: KindBreakdown[];
  items: BenchmarkQueryResult[];
  demo?: boolean;
};

type BenchmarksListResponse = {
  reports: GraphBenchmarkReport[];
  fixtures: string[];
};

const DEMO_REPORT: GraphBenchmarkReport = {
  report_id: "demo-scale-small",
  name: "Demo — EAKG Graph vs Flat Catalog (scale-small)",
  created_at: "2026-12-22T09:00:00Z",
  fixture: "scale-small",
  tokenizer: "cl100k_base",
  mode: "deterministic_context_tokens",
  input_price_per_1m_usd: 2.5,
  corpus_apps: 5,
  corpus_operations: 100,
  demo: true,
  summary: {
    total_queries: 3,
    avg_baseline_tokens: 4820,
    avg_graph_tokens: 165,
    p95_baseline_tokens: 4820,
    p95_graph_tokens: 184,
    total_baseline_tokens: 14460,
    total_graph_tokens: 495,
    total_tokens_saved: 13965,
    savings_pct: 96.58,
    reduction_ratio: 29.21,
    baseline_hit_rate: 1.0,
    graph_hit_rate: 1.0,
    cost_saved_per_1k_usd: 11.64,
  },
  by_kind: [
    {
      kind: "cross_app_same_name",
      queries: 2,
      avg_baseline_tokens: 4820,
      avg_graph_tokens: 168,
      savings_pct: 96.51,
      reduction_ratio: 28.69,
      baseline_hit_rate: 1.0,
      graph_hit_rate: 1.0,
    },
    {
      kind: "single_app_lookup",
      queries: 1,
      avg_baseline_tokens: 4820,
      avg_graph_tokens: 159,
      savings_pct: 96.7,
      reduction_ratio: 30.31,
      baseline_hit_rate: 1.0,
      graph_hit_rate: 1.0,
    },
  ],
  items: [
    {
      id: "demo-1",
      query: "call getSharedResource0 on Scale Fees App 00",
      kind: "cross_app_same_name",
      application_id: "scaleapp00",
      expected_public_ids: ["scaleapp00:getSharedResource0"],
      baseline_tokens: 4820,
      graph_tokens: 172,
      tokens_saved: 4648,
      savings_pct: 96.43,
      reduction_ratio: 28.02,
      baseline_hit: true,
      graph_hit: true,
      baseline_ops_returned: 100,
      graph_ops_returned: 3,
      baseline_payload_chars: 19280,
      graph_payload_chars: 642,
    },
    {
      id: "demo-2",
      query: "call getSharedResource0 on Scale Escrow App 01",
      kind: "cross_app_same_name",
      application_id: "scaleapp01",
      expected_public_ids: ["scaleapp01:getSharedResource0"],
      baseline_tokens: 4820,
      graph_tokens: 164,
      tokens_saved: 4656,
      savings_pct: 96.6,
      reduction_ratio: 29.39,
      baseline_hit: true,
      graph_hit: true,
      baseline_ops_returned: 100,
      graph_ops_returned: 3,
      baseline_payload_chars: 19280,
      graph_payload_chars: 618,
    },
    {
      id: "demo-3",
      query: "lookup escrow balance summary on Scale Payment App 02",
      kind: "single_app_lookup",
      application_id: "scaleapp02",
      expected_public_ids: ["scaleapp02:getEscrowSummary"],
      baseline_tokens: 4820,
      graph_tokens: 159,
      tokens_saved: 4661,
      savings_pct: 96.7,
      reduction_ratio: 30.31,
      baseline_hit: true,
      graph_hit: true,
      baseline_ops_returned: 100,
      graph_ops_returned: 3,
      baseline_payload_chars: 19280,
      graph_payload_chars: 598,
    },
  ],
};

function fmtNum(n: number): string {
  return n.toLocaleString(undefined, { maximumFractionDigits: 1 });
}

function fmtPct(rate: number): string {
  return `${(rate * 100).toFixed(1)}%`;
}

export function BenchmarksView() {
  const [reports, setReports] = useState<GraphBenchmarkReport[]>([]);
  const [fixtures, setFixtures] = useState<string[]>(["scale-small"]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [selectedFixture, setSelectedFixture] = useState<string>("scale-small");
  const [kindFilter, setKindFilter] = useState<string>("all");
  const [search, setSearch] = useState<string>("");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [statusNote, setStatusNote] = useState<string>("Loading saved benchmark reports...");

  const loadReports = useCallback(async () => {
    try {
      const res = await fetch(`${API}/eval/benchmarks`);
      if (!res.ok) {
        setStatusNote(`Benchmarks API HTTP ${res.status} — showing demo report`);
        setReports([]);
        return;
      }
      const data = (await res.json()) as BenchmarksListResponse;
      setReports(data.reports ?? []);
      if (data.fixtures?.length) {
        setFixtures(data.fixtures);
        setSelectedFixture((prev) => (data.fixtures.includes(prev) ? prev : data.fixtures[0]));
      }
      if (data.reports?.length) {
        setSelectedId((prev) =>
          prev && data.reports.some((r) => r.report_id === prev) ? prev : data.reports[0].report_id,
        );
        setStatusNote(`Loaded ${data.reports.length} saved benchmark report(s)`);
      } else {
        setStatusNote("No saved reports yet — showing demo data. Click Run Benchmark to generate one.");
      }
    } catch {
      setReports([]);
      setStatusNote("Agent API unreachable — showing demo benchmark report");
    }
  }, []);

  useEffect(() => {
    void loadReports();
  }, [loadReports]);

  async function handleRunBenchmark() {
    setRunning(true);
    setStatusNote(`Running deterministic EAKG benchmark on ${selectedFixture}...`);
    try {
      const res = await fetch(`${API}/eval/benchmarks/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fixture: selectedFixture }),
      });
      if (!res.ok) {
        const text = await res.text();
        setStatusNote(`Run failed (HTTP ${res.status}): ${text}`);
        return;
      }
      const report = (await res.json()) as GraphBenchmarkReport;
      setReports((prev) => [report, ...prev.filter((r) => r.report_id !== report.report_id)]);
      setSelectedId(report.report_id);
      setStatusNote(
        `Completed ${report.report_id}: saved ${report.summary.savings_pct.toFixed(1)}% tokens (${report.summary.reduction_ratio.toFixed(1)}x)`,
      );
    } catch {
      setStatusNote("Could not reach Agent API to run benchmark.");
    } finally {
      setRunning(false);
    }
  }

  const activeReport: GraphBenchmarkReport = useMemo(() => {
    if (!reports.length) return DEMO_REPORT;
    return reports.find((r) => r.report_id === selectedId) ?? reports[0];
  }, [reports, selectedId]);

  const kinds = useMemo(() => {
    const set = new Set(activeReport.items.map((i) => i.kind));
    return Array.from(set).sort();
  }, [activeReport]);

  const filteredItems = useMemo(() => {
    const q = search.trim().toLowerCase();
    return activeReport.items.filter((item) => {
      if (kindFilter !== "all" && item.kind !== kindFilter) return false;
      if (q && !item.query.toLowerCase().includes(q) && !item.id.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [activeReport, kindFilter, search]);

  const maxKindAvg = useMemo(() => {
    return Math.max(
      1,
      ...activeReport.by_kind.map((k) => Math.max(k.avg_baseline_tokens, k.avg_graph_tokens)),
    );
  }, [activeReport]);

  const s = activeReport.summary;
  const hitDelta = s.graph_hit_rate - s.baseline_hit_rate;

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-auto pr-1 text-xs">
      {/* Control bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-surface-3 bg-surface-2/60 p-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <BarChart3 className="h-4 w-4 text-brand-400" />
            <h2 className="text-sm font-semibold text-text-primary">
              Graph vs Flat Token Savings Benchmarks
            </h2>
            {activeReport.demo && (
              <span className="rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                DEMO DATA
              </span>
            )}
          </div>
          <p className="text-[11px] text-text-muted mt-0.5">{statusNote}</p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {reports.length > 0 && (
            <select
              className="bg-surface-0 border border-surface-3 rounded px-2 py-1.5 text-xs text-text-primary"
              value={activeReport.report_id}
              onChange={(e) => setSelectedId(e.target.value)}
            >
              {reports.map((r) => (
                <option key={r.report_id} value={r.report_id}>
                  {r.fixture} · {r.summary.savings_pct.toFixed(1)}% saved · {r.report_id}
                </option>
              ))}
            </select>
          )}
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1.5 text-xs text-text-primary"
            value={selectedFixture}
            onChange={(e) => setSelectedFixture(e.target.value)}
            title="EAKG fixture to benchmark"
          >
            {fixtures.map((f) => (
              <option key={f} value={f}>
                fixture: {f}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={running}
            onClick={() => void handleRunBenchmark()}
            className="inline-flex items-center gap-1.5 rounded border border-brand-500 bg-brand-500/20 px-3 py-1.5 text-xs font-medium text-brand-200 hover:bg-brand-500/30 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {running ? "Running..." : "Run Benchmark"}
          </button>
          <button
            type="button"
            onClick={() => void loadReports()}
            className="inline-flex items-center gap-1 rounded border border-surface-3 px-2.5 py-1.5 text-xs text-text-secondary hover:text-text-primary"
            title="Refresh saved reports"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* KPI cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
        <div className="rounded-lg border border-surface-3 bg-surface-2/60 p-3">
          <p className="text-[10px] uppercase tracking-wider text-text-muted">Token savings</p>
          <div className="mt-1 flex items-baseline gap-2">
            <span className="text-2xl font-bold tabular-nums text-emerald-400">
              {s.savings_pct.toFixed(1)}%
            </span>
            <span className="text-xs font-mono text-emerald-300">
              {s.reduction_ratio.toFixed(1)}x smaller
            </span>
          </div>
          <p className="mt-1 text-[11px] text-text-muted tabular-nums">
            {fmtNum(s.total_tokens_saved)} tokens saved across {s.total_queries} queries
          </p>
        </div>

        <div className="rounded-lg border border-surface-3 bg-surface-2/60 p-3">
          <p className="text-[10px] uppercase tracking-wider text-text-muted">Avg tokens / query</p>
          <div className="mt-1 flex items-baseline gap-2 tabular-nums">
            <span className="text-2xl font-bold text-text-primary">{fmtNum(s.avg_graph_tokens)}</span>
            <span className="text-xs text-text-muted">vs {fmtNum(s.avg_baseline_tokens)} flat</span>
          </div>
          <p className="mt-1 text-[11px] text-text-muted tabular-nums">
            p95: {fmtNum(s.p95_graph_tokens)} graph · {fmtNum(s.p95_baseline_tokens)} flat
          </p>
        </div>

        <div className="rounded-lg border border-surface-3 bg-surface-2/60 p-3">
          <p className="text-[10px] uppercase tracking-wider text-text-muted">Hit-rate parity</p>
          <div className="mt-1 flex items-baseline gap-2 tabular-nums">
            <span className="text-2xl font-bold text-text-primary">{fmtPct(s.graph_hit_rate)}</span>
            <span className={`text-xs font-mono ${hitDelta >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
              {hitDelta >= 0 ? "+" : ""}
              {(hitDelta * 100).toFixed(1)}pp vs flat
            </span>
          </div>
          <p className="mt-1 text-[11px] text-text-muted">
            Baseline: {fmtPct(s.baseline_hit_rate)} · Corpus: {activeReport.corpus_apps} apps /{" "}
            {activeReport.corpus_operations} ops
          </p>
        </div>

        <div className="rounded-lg border border-surface-3 bg-surface-2/60 p-3">
          <p className="text-[10px] uppercase tracking-wider text-text-muted">Est. cost saved / 1k queries</p>
          <div className="mt-1 flex items-baseline gap-2 tabular-nums">
            <span className="text-2xl font-bold text-brand-300">
              ${s.cost_saved_per_1k_usd.toFixed(2)}
            </span>
            <span className="text-[11px] text-text-muted">
              @ ${activeReport.input_price_per_1m_usd.toFixed(2)}/1M in
            </span>
          </div>
          <p className="mt-1 text-[11px] text-text-muted">
            Tokenizer: <span className="font-mono">{activeReport.tokenizer}</span>
          </p>
        </div>
      </div>

      {/* Breakdown by query kind */}
      <div className="rounded-lg border border-surface-3 bg-surface-2/60 p-3 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-[11px] font-semibold uppercase tracking-wider text-text-secondary">
            Token comparison by query kind
          </h3>
          <div className="flex items-center gap-3 text-[11px] text-text-muted">
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-sm bg-slate-500" /> Flat catalog baseline
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-sm bg-emerald-500" /> EAKG graph subgraph
            </span>
          </div>
        </div>
        <div className="space-y-3">
          {activeReport.by_kind.map((k) => {
            const basePct = Math.max(2, (k.avg_baseline_tokens / maxKindAvg) * 100);
            const graphPct = Math.max(2, (k.avg_graph_tokens / maxKindAvg) * 100);
            return (
              <div key={k.kind} className="space-y-1">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="font-mono text-text-primary">
                    {k.kind}{" "}
                    <span className="text-text-muted">({k.queries} queries)</span>
                  </span>
                  <span className="tabular-nums text-emerald-400 font-medium">
                    -{k.savings_pct.toFixed(1)}% ({k.reduction_ratio.toFixed(1)}x) · hit{" "}
                    {fmtPct(k.graph_hit_rate)}
                  </span>
                </div>
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <div className="h-3 flex-1 rounded bg-surface-0 overflow-hidden">
                      <div
                        className="h-full bg-slate-500/80 rounded"
                        style={{ width: `${basePct}%` }}
                      />
                    </div>
                    <span className="w-24 text-right font-mono text-[11px] text-text-muted tabular-nums">
                      {fmtNum(k.avg_baseline_tokens)} tok
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <div className="h-3 flex-1 rounded bg-surface-0 overflow-hidden">
                      <div
                        className="h-full bg-emerald-500 rounded"
                        style={{ width: `${graphPct}%` }}
                      />
                    </div>
                    <span className="w-24 text-right font-mono text-[11px] text-emerald-300 tabular-nums">
                      {fmtNum(k.avg_graph_tokens)} tok
                    </span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Per-query table */}
      <div className="rounded-lg border border-surface-3 bg-surface-2/60 p-3 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-[11px] font-semibold uppercase tracking-wider text-text-secondary">
            Per-query results ({filteredItems.length})
          </h3>
          <div className="flex items-center gap-2">
            <select
              className="bg-surface-0 border border-surface-3 rounded px-2 py-1 text-xs"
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
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter queries..."
              className="w-48 bg-surface-0 border border-surface-3 rounded px-2 py-1 text-xs text-text-primary"
            />
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-surface-3 text-[10px] uppercase tracking-wider text-text-muted">
                <th className="py-2 pr-2 w-6" />
                <th className="py-2 pr-3">Query</th>
                <th className="py-2 pr-3">Kind</th>
                <th className="py-2 pr-3 text-right">Flat tok</th>
                <th className="py-2 pr-3 text-right">Graph tok</th>
                <th className="py-2 pr-3 text-right">Saved</th>
                <th className="py-2 pr-3 text-center">Flat hit</th>
                <th className="py-2 text-center">Graph hit</th>
              </tr>
            </thead>
            <tbody>
              {filteredItems.map((item) => {
                const isOpen = expandedId === item.id;
                return (
                  <Fragment key={item.id}>
                    <tr
                      onClick={() => setExpandedId(isOpen ? null : item.id)}
                      className="border-b border-surface-3/60 hover:bg-surface-3/30 cursor-pointer"
                    >
                      <td className="py-2 pr-2 text-text-muted">
                        {isOpen ? (
                          <ChevronDown className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5" />
                        )}
                      </td>
                      <td className="py-2 pr-3 text-text-primary max-w-md truncate" title={item.query}>
                        {item.query}
                      </td>
                      <td className="py-2 pr-3 font-mono text-[11px] text-text-muted">
                        {item.kind}
                      </td>
                      <td className="py-2 pr-3 text-right font-mono tabular-nums text-text-muted">
                        {fmtNum(item.baseline_tokens)}
                      </td>
                      <td className="py-2 pr-3 text-right font-mono tabular-nums text-emerald-300">
                        {fmtNum(item.graph_tokens)}
                      </td>
                      <td className="py-2 pr-3 text-right font-mono tabular-nums text-emerald-400">
                        {item.savings_pct.toFixed(1)}% ({item.reduction_ratio.toFixed(1)}x)
                      </td>
                      <td className="py-2 pr-3 text-center">
                        {item.baseline_hit ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400 inline" />
                        ) : (
                          <XCircle className="h-3.5 w-3.5 text-rose-400 inline" />
                        )}
                      </td>
                      <td className="py-2 text-center">
                        {item.graph_hit ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400 inline" />
                        ) : (
                          <XCircle className="h-3.5 w-3.5 text-rose-400 inline" />
                        )}
                      </td>
                    </tr>
                    {isOpen && (
                      <tr key={`${item.id}-detail`} className="bg-surface-0/50 border-b border-surface-3">
                        <td />
                        <td colSpan={7} className="py-2.5 pr-3 text-[11px] text-text-secondary space-y-1">
                          <div>
                            <span className="text-text-muted">ID:</span>{" "}
                            <span className="font-mono">{item.id}</span>
                            {item.application_id && (
                              <>
                                {" · "}
                                <span className="text-text-muted">App node:</span>{" "}
                                <span className="font-mono">{item.application_id}</span>
                              </>
                            )}
                          </div>
                          <div>
                            <span className="text-text-muted">Expected:</span>{" "}
                            <span className="font-mono">
                              {item.expected_public_ids.join(", ") || "—"}
                            </span>
                          </div>
                          <div className="tabular-nums">
                            <span className="text-text-muted">Context payload:</span>{" "}
                            {item.baseline_ops_returned} ops ({fmtNum(item.baseline_payload_chars)} chars)
                            {" → "}
                            <span className="text-emerald-300">
                              {item.graph_ops_returned} ops ({fmtNum(item.graph_payload_chars)} chars)
                            </span>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
              {filteredItems.length === 0 && (
                <tr>
                  <td colSpan={8} className="py-6 text-center text-text-muted">
                    No queries match the current filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

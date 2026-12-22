import { Loader2, AlertCircle } from "lucide-react";
import type { AgentTurnOutput, TurnMetrics } from "../types";

export interface CompareColumnState {
  status: "idle" | "loading" | "done" | "error";
  output?: AgentTurnOutput;
  error?: string;
}

interface CompareResultCardProps {
  prompt: string;
  graph: CompareColumnState;
  directMcp: CompareColumnState;
}

function formatUsd(m?: TurnMetrics | null): string {
  if (!m || m.cost_status !== "computed" || m.estimated_cost_usd === null) {
    return "unavailable";
  }
  return `$${m.estimated_cost_usd.toFixed(6)}`;
}

function formatTokens(m?: TurnMetrics | null): string {
  if (!m || m.usage_status !== "available" || m.total_tokens === null) {
    return "unavailable";
  }
  const p = m.prompt_tokens ?? 0;
  const c = m.completion_tokens ?? 0;
  return `${m.total_tokens} (${p} in / ${c} out)`;
}

function formatDelta(base: number | null | undefined, other: number | null | undefined, unit: string): string {
  if (base === null || base === undefined || other === null || other === undefined) {
    return "unavailable";
  }
  const diff = other - base;
  const sign = diff > 0 ? "+" : "";
  return `${sign}${unit === "$" ? diff.toFixed(6) : Math.round(diff)}${unit}`;
}

function ArmColumn({
  title,
  state,
  baseline,
}: {
  title: string;
  state: CompareColumnState;
  baseline?: TurnMetrics | null;
}) {
  const m = state.output?.metrics ?? null;

  return (
    <div className="flex flex-col rounded-lg border border-surface-3 bg-surface-1 p-4 min-w-0">
      <div className="mb-2 flex items-center justify-between border-b border-surface-3 pb-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-text-secondary">
          {title}
        </span>
        {state.status === "loading" && (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-brand-400" />
        )}
      </div>

      {state.status === "loading" && (
        <div className="py-6 text-xs text-text-muted italic">Running isolated turn...</div>
      )}

      {state.status === "error" && (
        <div className="flex items-start gap-2 rounded bg-red-500/10 p-3 text-xs text-red-400">
          <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
          <span className="break-words">{state.error || "Request failed"}</span>
        </div>
      )}

      {state.status === "done" && state.output && (
        <div className="flex flex-col gap-3 text-xs">
          <div className="whitespace-pre-wrap text-text-primary leading-relaxed">
            {state.output.answer || state.output.refusal || "(empty response)"}
          </div>

          <div className="grid grid-cols-2 gap-2 rounded bg-surface-2 p-2.5 text-[11px]">
            <div>
              <div className="text-text-muted">Latency</div>
              <div className="font-mono text-text-primary">
                {m ? `${Math.round(m.elapsed_ms)} ms` : "unavailable"}
              </div>
              {baseline && m && (
                <div className="font-mono text-text-muted">
                  Δ {formatDelta(baseline.elapsed_ms, m.elapsed_ms, " ms")}
                </div>
              )}
            </div>
            <div>
              <div className="text-text-muted">Tokens</div>
              <div className="font-mono text-text-primary">{formatTokens(m)}</div>
              {baseline && m && (
                <div className="font-mono text-text-muted">
                  Δ {formatDelta(baseline.total_tokens, m.total_tokens, " tok")}
                </div>
              )}
            </div>
            <div>
              <div className="text-text-muted">Est. USD</div>
              <div className="font-mono text-text-primary">{formatUsd(m)}</div>
              {baseline && m && (
                <div className="font-mono text-text-muted">
                  Δ {formatDelta(baseline.estimated_cost_usd, m.estimated_cost_usd, "$")}
                </div>
              )}
            </div>
            <div>
              <div className="text-text-muted">Graph Queries</div>
              <div className="font-mono text-text-primary">
                {m ? m.graph_query_count : 0}
              </div>
            </div>
          </div>

          <div>
            <div className="mb-1 text-[11px] font-medium text-text-muted">
              Tools Used ({m?.tools_used.length ?? state.output.tool_calls.length})
            </div>
            <div className="flex flex-wrap gap-1">
              {(m?.tools_used ?? state.output.tool_calls.map((tc) => tc.name)).length > 0 ? (
                (m?.tools_used ?? state.output.tool_calls.map((tc) => tc.name)).map((name, i) => (
                  <span
                    key={`${name}-${i}`}
                    className="rounded bg-surface-3 px-1.5 py-0.5 font-mono text-[10px] text-text-secondary"
                  >
                    {name}
                  </span>
                ))
              ) : (
                <span className="text-[10px] text-text-muted italic">none</span>
              )}
            </div>
          </div>

          <div>
            <div className="mb-1 text-[11px] font-medium text-text-muted">
              Citations ({state.output.citations.length})
            </div>
            {state.output.citations.length > 0 ? (
              <ul className="space-y-1">
                {state.output.citations.map((c) => (
                  <li
                    key={`${c.id}-${c.source}`}
                    className="rounded bg-surface-2 px-2 py-1 font-mono text-[10px] text-text-secondary break-all"
                  >
                    [{c.id}] {c.source}
                  </li>
                ))}
              </ul>
            ) : (
              <span className="text-[10px] text-text-muted italic">none</span>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export function CompareResultCard({ prompt, graph, directMcp }: CompareResultCardProps) {
  return (
    <div className="my-4 px-4">
      <div className="mb-2 text-xs text-text-muted">
        Compare (isolated, no memory):{" "}
        <span className="text-text-primary font-medium">{prompt}</span>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <ArmColumn title="Arm: Graph (EAKG)" state={graph} />
        <ArmColumn
          title="Arm: DirectMCP (Jira/GitLab)"
          state={directMcp}
          baseline={graph.output?.metrics ?? null}
        />
      </div>
    </div>
  );
}

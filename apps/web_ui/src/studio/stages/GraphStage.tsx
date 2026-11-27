import { useCallback, useEffect, useState } from "react";
import { formatApiError, getReleases, kgGraph } from "../api";
import { GraphExplorer } from "../components/GraphExplorer";
import type { GraphEdge, GraphNode, GraphView, StudioContext } from "../types";

type Props = StudioContext & { initialFocus?: string };

export function GraphStage({ domain, setNote, initialFocus }: Props) {
  const [graph, setGraph] = useState<GraphView | null>(null);
  const [version, setVersion] = useState("");
  const [versions, setVersions] = useState<string[]>([]);
  const [focus, setFocus] = useState(initialFocus || "");
  const [depth, setDepth] = useState(2);
  const [node, setNode] = useState<GraphNode | null>(null);
  const [edge, setEdge] = useState<GraphEdge | null>(null);

  const loadMeta = useCallback(async () => {
    try {
      const rel = await getReleases(domain);
      setVersions(rel.releases.map((r) => r.version));
      if (!version && rel.active) setVersion(rel.active);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, setNote, version]);

  const loadGraph = useCallback(async () => {
    try {
      const g = await kgGraph(domain, {
        version: version || undefined,
        focus: focus.trim() || undefined,
        depth,
      });
      setGraph(g);
      setNode(null);
      setEdge(null);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, version, focus, depth, setNote]);

  useEffect(() => {
    if (initialFocus) setFocus(initialFocus);
  }, [initialFocus]);

  useEffect(() => {
    void loadMeta();
  }, [loadMeta]);

  useEffect(() => {
    void loadGraph();
  }, [loadGraph]);

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-2 overflow-hidden">
      <div className="flex flex-wrap gap-2 items-end text-xs shrink-0">
        <label className="flex flex-col gap-1">
          Version
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
            value={version}
            onChange={(e) => setVersion(e.target.value)}
          >
            <option value="">active</option>
            {versions.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          Focus
          <input
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1 w-40"
            value={focus}
            onChange={(e) => setFocus(e.target.value)}
            placeholder="label or id"
          />
        </label>
        <label className="flex flex-col gap-1">
          Depth
          <input
            type="number"
            min={0}
            max={8}
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1 w-16"
            value={depth}
            onChange={(e) => setDepth(Number(e.target.value) || 0)}
          />
        </label>
        <button
          type="button"
          className="px-3 py-1.5 rounded border border-brand-500/40 text-brand-300"
          onClick={() => void loadGraph()}
        >
          Reload
        </button>
      </div>

      <div className="flex-1 min-h-0 flex gap-2 overflow-hidden">
        <GraphExplorer graph={graph} onSelectNode={setNode} onSelectEdge={setEdge} />
        <aside className="w-72 shrink-0 border border-surface-3 rounded bg-surface-1 p-3 overflow-auto text-xs">
          <h3 className="font-semibold mb-2">Inspector</h3>
          {node && (
            <div className="space-y-1">
              <div className="text-[10px] uppercase text-text-muted">{node.type}</div>
              <div className="text-sm font-medium">{node.label}</div>
              <pre className="text-[10px] overflow-auto max-h-40">
                {JSON.stringify(node.meta ?? {}, null, 2)}
              </pre>
            </div>
          )}
          {edge && (
            <div className="space-y-1 mt-2">
              <div className="text-[10px] uppercase text-text-muted">edge · {edge.kind}</div>
              <div>
                {edge.src} → {edge.dst}
              </div>
              {edge.meta?.evidence && (
                <div className="mt-2 border border-surface-3 rounded p-2 space-y-1">
                  <div className="font-semibold">Provenance</div>
                  <div>page: {edge.meta.evidence.page_id || "—"}</div>
                  <div>section: {edge.meta.evidence.section_key || "—"}</div>
                  <div>hash: {edge.meta.evidence.quote_hash || "—"}</div>
                  <div>onto: {edge.meta.evidence.ontology_version || "—"}</div>
                  <p className="whitespace-pre-wrap text-text-secondary">
                    {edge.meta.evidence.quote || ""}
                  </p>
                </div>
              )}
            </div>
          )}
          {!node && !edge && <p className="text-text-muted">Click a node or edge.</p>}
          <p className="text-text-muted mt-3">
            nodes {graph ? Object.keys(graph.nodes).length : 0} · edges {graph?.edges.length ?? 0}
          </p>
        </aside>
      </div>
    </div>
  );
}

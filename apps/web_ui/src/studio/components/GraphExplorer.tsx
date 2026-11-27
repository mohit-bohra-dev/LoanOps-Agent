import { useEffect, useRef, useState } from "react";
import { DataSet } from "vis-data";
import { Network } from "vis-network";
import type { GraphEdge, GraphNode, GraphView } from "../types";

type Props = {
  graph: GraphView | null;
  onSelectNode?: (node: GraphNode | null) => void;
  onSelectEdge?: (edge: GraphEdge | null) => void;
};

function shapeFor(t: string): string {
  if (t === "class") return "diamond";
  if (t === "property") return "triangle";
  if (t === "page") return "box";
  return "dot";
}

function edgeDash(kind: string): number[] | undefined {
  if (kind === "fact") return [2, 4];
  if (kind === "related" || kind === "exactMatch" || kind === "closeMatch") return [8, 5];
  return undefined;
}

export function GraphExplorer({ graph, onSelectNode, onSelectEdge }: Props) {
  const hostRef = useRef<HTMLDivElement>(null);
  const netRef = useRef<Network | null>(null);
  const [tip, setTip] = useState<{ x: number; y: number; text: string } | null>(null);
  const [dimFocus, setDimFocus] = useState(true);

  useEffect(() => {
    if (!hostRef.current || !graph) return;
    const nodes = new DataSet(
      Object.values(graph.nodes).map((n) => ({
        id: n.id,
        label: n.label,
        shape: shapeFor(n.type),
        title: `${n.type}: ${n.label}`,
        color: {
          background: n.type === "page" ? "#1e293b" : "#0f172a",
          border: n.type === "concept" ? "#38bdf8" : n.type === "class" ? "#a78bfa" : "#94a3b8",
          highlight: { background: "#1e293b", border: "#f59e0b" },
        },
        font: { color: "#e2e8f0", size: 12 },
      })),
    );
    const edges = new DataSet(
      graph.edges.map((e, i) => ({
        id: `e${i}`,
        from: e.src,
        to: e.dst,
        label: e.kind === "fact" ? e.meta?.predicate || "fact" : e.kind,
        dashes: edgeDash(e.kind),
        arrows: { to: { enabled: true, scaleFactor: 0.5 } },
        color: { color: e.kind === "fact" ? "#64748b" : "#94a3b8" },
        font: { color: "#94a3b8", size: 9, strokeWidth: 0 },
        data: e,
      })),
    );

    const net = new Network(
      hostRef.current,
      { nodes, edges },
      {
        autoResize: true,
        interaction: { hover: true, tooltipDelay: 80, dragView: true, zoomView: true },
        physics: {
          enabled: true,
          solver: "barnesHut",
          barnesHut: {
            gravitationalConstant: -2000,
            springLength: 120,
            springConstant: 0.04,
            damping: 0.5,
            avoidOverlap: 0.6,
          },
          stabilization: { iterations: 60 },
        },
        edges: { smooth: { type: "cubicBezier", forceDirection: "none", roundness: 0.35, enabled: true } },
      },
    );
    netRef.current = net;

    net.on("click", (params) => {
      if (params.nodes.length) {
        const id = String(params.nodes[0]);
        onSelectNode?.(graph.nodes[id] ?? null);
        onSelectEdge?.(null);
        if (dimFocus) {
          const connected = new Set<string>(net.getConnectedNodes(id) as string[]);
          connected.add(id);
          const updates = Object.keys(graph.nodes).map((nid) => ({
            id: nid,
            opacity: connected.has(nid) ? 1 : 0.2,
          }));
          nodes.update(updates);
        }
      } else if (params.edges.length) {
        const eid = String(params.edges[0]);
        const edgeObj = edges.get(eid) as { data?: GraphEdge } | null;
        onSelectEdge?.(edgeObj?.data ?? null);
        onSelectNode?.(null);
      } else {
        onSelectNode?.(null);
        onSelectEdge?.(null);
        nodes.update(Object.keys(graph.nodes).map((nid) => ({ id: nid, opacity: 1 })));
      }
    });

    net.on("hoverNode", (params) => {
      const n = graph.nodes[String(params.node)];
      if (!n || !hostRef.current) return;
      const rect = hostRef.current.getBoundingClientRect();
      setTip({
        x: (params.event as { clientX?: number })?.clientX
          ? ((params.event as { clientX: number }).clientX - rect.left)
          : 40,
        y: (params.event as { clientY?: number })?.clientY
          ? ((params.event as { clientY: number }).clientY - rect.top)
          : 40,
        text: `${n.label}\n${n.type}`,
      });
    });
    net.on("blurNode", () => setTip(null));

    return () => {
      net.destroy();
      netRef.current = null;
    };
  }, [graph, dimFocus, onSelectNode, onSelectEdge]);

  function fit() {
    netRef.current?.fit({ animation: true });
  }

  return (
    <div className="relative flex-1 min-h-0 border border-surface-3 rounded bg-surface-0 overflow-hidden">
      <div className="absolute left-2 top-2 z-10 text-[10px] bg-surface-1/95 border border-surface-3 rounded p-2 space-y-1 max-w-[12rem]">
        <div className="uppercase tracking-wider text-text-muted">Legend</div>
        <div>● concept · ◆ class · ▲ property · ▢ page</div>
        <div>solid = hierarchy · dashed = associative · dotted = fact</div>
        <label className="flex items-center gap-1 mt-1">
          <input type="checkbox" checked={dimFocus} onChange={(e) => setDimFocus(e.target.checked)} />
          dim non-focus path
        </label>
        <button type="button" className="underline text-text-secondary" onClick={fit}>
          Fit
        </button>
      </div>
      <div ref={hostRef} className="w-full h-full min-h-[28rem]" />
      {tip && (
        <div
          className="pointer-events-none absolute z-20 bg-surface-1 border border-surface-3 rounded px-2 py-1 text-[11px] whitespace-pre-wrap"
          style={{ left: tip.x + 12, top: tip.y + 12 }}
        >
          {tip.text}
        </div>
      )}
      {!graph && (
        <div className="absolute inset-0 flex items-center justify-center text-text-muted text-sm">
          No graph loaded.
        </div>
      )}
    </div>
  );
}

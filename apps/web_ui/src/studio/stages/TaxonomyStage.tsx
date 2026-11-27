import { useCallback, useEffect, useMemo, useState } from "react";
import { formatApiError, getTaxonomy, listCandidates } from "../api";
import { CandidatePanel } from "../components/CandidatePanel";
import type { Candidate, StudioContext } from "../types";

type Props = StudioContext;

type TreeNode = { label: string; children: TreeNode[]; edge?: Candidate };

function buildTree(edges: Candidate[]): { roots: TreeNode[]; unplaced: string[] } {
  const parents = new Map<string, string>();
  const labels = new Set<string>();
  for (const e of edges) {
    const child = e.label;
    const rel = e.relation || {};
    const parent = String(rel.object_label || rel.object_id || "");
    if (child) labels.add(child);
    if (parent) {
      labels.add(parent);
      parents.set(child, parent);
    }
  }
  const nodes = new Map<string, TreeNode>();
  for (const lab of labels) nodes.set(lab, { label: lab, children: [] });
  const roots: TreeNode[] = [];
  for (const lab of labels) {
    const parent = parents.get(lab);
    const node = nodes.get(lab)!;
    const edge = edges.find((e) => e.label === lab);
    if (edge) node.edge = edge;
    if (parent && nodes.has(parent)) nodes.get(parent)!.children.push(node);
    else roots.push(node);
  }
  const placed = new Set(parents.keys());
  const unplaced = [...labels].filter((l) => !placed.has(l) && !roots.some((r) => r.label === l));
  return { roots, unplaced };
}

function Tree({ node, depth = 0 }: { node: TreeNode; depth?: number }) {
  const [open, setOpen] = useState(depth < 2);
  return (
    <li>
      <button
        type="button"
        className="flex items-center gap-1 text-left py-0.5"
        style={{ paddingLeft: depth * 12 }}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="text-text-muted w-3">{node.children.length ? (open ? "▾" : "▸") : "·"}</span>
        <span>{node.label}</span>
        {node.edge ? (
          <span className="text-[10px] text-text-muted ml-1">{node.edge.status}</span>
        ) : null}
      </button>
      {open && node.children.length > 0 && (
        <ul>
          {node.children.map((c) => (
            <Tree key={c.label} node={c} depth={depth + 1} />
          ))}
        </ul>
      )}
    </li>
  );
}

export function TaxonomyStage(props: Props) {
  const { domain, setNote } = props;
  const [edges, setEdges] = useState<Candidate[]>([]);
  const [vocabApproved, setVocabApproved] = useState<Candidate[]>([]);

  const load = useCallback(async () => {
    try {
      const [tax, vocab] = await Promise.all([
        getTaxonomy(domain),
        listCandidates(domain, "vocabulary", "approved"),
      ]);
      setEdges(tax.edges ?? []);
      setVocabApproved(vocab);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, setNote]);

  useEffect(() => {
    void load();
  }, [load]);

  const { roots, unplaced } = useMemo(() => buildTree(edges), [edges]);
  const placedLabels = useMemo(() => {
    const s = new Set<string>();
    for (const e of edges) {
      if (e.label) s.add(e.label);
      const p = String(e.relation?.object_label || "");
      if (p) s.add(p);
    }
    return s;
  }, [edges]);
  const unplacedTerms = vocabApproved.filter((v) => !placedLabels.has(v.label));

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <div className="grid md:grid-cols-2 gap-3 shrink-0 max-h-56 overflow-auto text-xs">
        <section className="rounded border border-surface-3 bg-surface-1 p-3">
          <h3 className="font-semibold mb-2">Hierarchy</h3>
          <ul>
            {roots.map((r) => (
              <Tree key={r.label} node={r} />
            ))}
            {roots.length === 0 && <li className="text-text-muted">No taxonomy edges yet.</li>}
          </ul>
          {unplaced.length > 0 && (
            <p className="mt-2 text-text-muted">Unlinked labels: {unplaced.join(", ")}</p>
          )}
        </section>
        <section className="rounded border border-surface-3 bg-surface-1 p-3">
          <h3 className="font-semibold mb-2">Unplaced approved vocabulary</h3>
          <ul className="space-y-1">
            {unplacedTerms.map((t) => (
              <li key={t.candidate_id}>{t.label}</li>
            ))}
            {unplacedTerms.length === 0 && (
              <li className="text-text-muted">All approved terms appear in taxonomy edges.</li>
            )}
          </ul>
        </section>
      </div>
      <section className="rounded border border-amber-500/30 bg-amber-500/5 p-2 text-xs shrink-0">
        <p className="font-semibold text-amber-100 mb-1">Is-a check</p>
        <p className="text-text-secondary mb-1">
          Before approving broader/narrower: does &quot;child is a type of parent&quot; hold?
        </p>
        <ul className="space-y-0.5 max-h-24 overflow-auto font-mono text-[11px]">
          {edges
            .filter((e) => e.status === "proposed" || e.status === "pending_review")
            .slice(0, 8)
            .map((e) => {
              const parent = String(e.relation?.object_label || e.relation?.object_id || "?");
              const child = e.label;
              const pred = String(e.relation?.predicate || e.kind || "");
              const a = pred === "narrower" ? parent : child;
              const b = pred === "narrower" ? child : parent;
              return (
                <li key={e.candidate_id}>
                  &quot;{a}&quot; is a type of &quot;{b}&quot;?
                </li>
              );
            })}
          {edges.filter((e) => e.status === "proposed" || e.status === "pending_review")
            .length === 0 && (
            <li className="text-text-muted">No pending taxonomy edges.</li>
          )}
        </ul>
      </section>
      <CandidatePanel
        domain={props.domain}
        layer="taxonomy"
        reviewer={props.reviewer}
        apiKey={props.apiKey}
        setNote={props.setNote}
      />
    </div>
  );
}

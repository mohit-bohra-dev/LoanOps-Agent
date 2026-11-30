import { useCallback, useEffect, useMemo, useState } from "react";
import { formatApiError, getTaxonomy, listCandidates } from "../api";
import { CandidatePanel } from "../components/CandidatePanel";
import type { Candidate, StudioContext } from "../types";

type Props = StudioContext;

type ParsedEdge = {
  child: string;
  parent: string;
  predicate: "broader" | "narrower";
  candidate: Candidate;
};

type TreeNode = {
  label: string;
  children: TreeNode[];
  edges: ParsedEdge[];
};

const STATUS_BADGE: Record<string, string> = {
  proposed: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  pending_review: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  approved: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  modified: "bg-violet-500/15 text-violet-300 border-violet-500/30",
  rejected: "bg-rose-500/15 text-rose-300 border-rose-500/30",
};

function parseEdge(e: Candidate): ParsedEdge {
  const rel = (e.relation || {}) as Record<string, unknown>;
  const rawPred = String(rel.predicate || e.kind || "broader").toLowerCase();
  const predicate: "broader" | "narrower" = rawPred === "narrower" ? "narrower" : "broader";

  let subj = String(rel.subject_label || rel.subject_id || rel.source || "").trim();
  let obj = String(rel.object_label || rel.object_id || rel.target || "").trim();

  if (!subj || !obj) {
    const parts = e.label.split(new RegExp(`\\s+${predicate}\\s+`, "i"));
    if (parts.length === 2) {
      subj = subj || parts[0].trim();
      obj = obj || parts[1].trim();
    }
  }

  // In SKOS: "A broader B" means A's parent is B; "A narrower B" means A's child is B.
  const child = predicate === "narrower" ? obj || e.label : subj || e.label;
  const parent = predicate === "narrower" ? subj || "?" : obj || "?";
  return { child, parent, predicate, candidate: e };
}

function buildTree(edges: Candidate[]): {
  roots: TreeNode[];
  parsed: ParsedEdge[];
  placedLabels: Set<string>;
} {
  const parsed = edges.map(parseEdge);
  const childToParents = new Map<string, Set<string>>();
  const parentToChildren = new Map<string, Map<string, ParsedEdge[]>>();
  const allLabels = new Set<string>();

  for (const pe of parsed) {
    if (!pe.child || !pe.parent || pe.parent === "?") continue;
    allLabels.add(pe.child);
    allLabels.add(pe.parent);
    if (!childToParents.has(pe.child)) childToParents.set(pe.child, new Set());
    childToParents.get(pe.child)!.add(pe.parent);

    if (!parentToChildren.has(pe.parent)) parentToChildren.set(pe.parent, new Map());
    const cmap = parentToChildren.get(pe.parent)!;
    if (!cmap.has(pe.child)) cmap.set(pe.child, []);
    cmap.get(pe.child)!.push(pe);
  }

  // Root nodes are parents that do not appear as a child of another node.
  const rootLabels = [...allLabels]
    .filter((l) => !childToParents.has(l) || childToParents.get(l)!.size === 0)
    .sort((a, b) => a.localeCompare(b));

  function buildNode(label: string, edgesForNode: ParsedEdge[], trail: Set<string>): TreeNode {
    const childMap = parentToChildren.get(label);
    const children: TreeNode[] = [];
    if (childMap && !trail.has(label)) {
      const nextTrail = new Set(trail);
      nextTrail.add(label);
      const sortedChildren = [...childMap.keys()].sort((a, b) => a.localeCompare(b));
      for (const childLabel of sortedChildren) {
        children.push(buildNode(childLabel, childMap.get(childLabel) || [], nextTrail));
      }
    }
    return { label, children, edges: edgesForNode };
  }

  const roots = rootLabels.map((r) => buildNode(r, [], new Set()));
  return { roots, parsed, placedLabels: allLabels };
}

function Tree({
  node,
  depth = 0,
  expandAll,
}: {
  node: TreeNode;
  depth?: number;
  expandAll: boolean | null;
}) {
  const [open, setOpen] = useState(depth < 2);
  const isOpen = expandAll === null ? open : expandAll;
  const primaryEdge = node.edges[0];
  const status = primaryEdge?.candidate.status || "";
  const source = primaryEdge?.candidate.proposed_by || "";

  return (
    <li className="select-none">
      <div
        className="flex items-center gap-1.5 py-0.5 rounded hover:bg-surface-2/60 px-1"
        style={{ paddingLeft: depth * 16 + 4 }}
      >
        <button
          type="button"
          className="flex items-center gap-1.5 text-left flex-1 min-w-0"
          onClick={() => setOpen((o) => !o)}
        >
          <span className="text-text-muted w-3 shrink-0 text-center">
            {node.children.length ? (isOpen ? "▾" : "▸") : depth === 0 ? "◆" : "└"}
          </span>
          <span className={depth === 0 ? "font-semibold text-text-primary" : "text-text-primary"}>
            {node.label}
          </span>
          {node.children.length > 0 && (
            <span className="text-[10px] text-text-muted">({node.children.length})</span>
          )}
        </button>
        {source && (
          <span className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[10px] text-text-muted shrink-0">
            {source}
          </span>
        )}
        {status && (
          <span
            className={`rounded border px-1.5 py-0.5 text-[10px] shrink-0 ${
              STATUS_BADGE[status] || "bg-surface-2 text-text-muted border-surface-3"
            }`}
          >
            {status}
          </span>
        )}
      </div>
      {isOpen && node.children.length > 0 && (
        <ul className="border-l border-surface-3/60 ml-2.5">
          {node.children.map((c) => (
            <Tree key={`${node.label}->${c.label}`} node={c} depth={depth + 1} expandAll={expandAll} />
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
  const [viewMode, setViewMode] = useState<"tree" | "cards">("tree");
  const [expandAll, setExpandAll] = useState<boolean | null>(null);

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

  const { roots, parsed, placedLabels } = useMemo(() => buildTree(edges), [edges]);
  const unplacedTerms = vocabApproved.filter((v) => !placedLabels.has(v.label.toLowerCase()));
  const pendingParsed = useMemo(
    () => parsed.filter((p) => p.candidate.status === "proposed" || p.candidate.status === "pending_review"),
    [parsed],
  );

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-y-auto pr-1">
      <div className="grid md:grid-cols-3 gap-3 shrink-0 text-xs">
        <section className="md:col-span-2 rounded border border-surface-3 bg-surface-1 p-3 flex flex-col max-h-72">
          <div className="flex items-center justify-between gap-2 mb-2 shrink-0">
            <div className="flex items-center gap-2">
              <h3 className="font-semibold">Hierarchy</h3>
              <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] text-text-secondary">
                {roots.length} roots · {edges.length} edges
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              {viewMode === "tree" && (
                <>
                  <button
                    type="button"
                    onClick={() => setExpandAll(true)}
                    className="rounded border border-surface-3 px-1.5 py-0.5 text-[10px] text-text-secondary hover:text-text-primary"
                  >
                    Expand all
                  </button>
                  <button
                    type="button"
                    onClick={() => setExpandAll(false)}
                    className="rounded border border-surface-3 px-1.5 py-0.5 text-[10px] text-text-secondary hover:text-text-primary"
                  >
                    Collapse
                  </button>
                </>
              )}
              <div className="inline-flex rounded border border-surface-3 overflow-hidden">
                <button
                  type="button"
                  onClick={() => setViewMode("tree")}
                  className={`px-2 py-0.5 text-[10px] ${
                    viewMode === "tree" ? "bg-surface-3 text-text-primary font-medium" : "text-text-muted"
                  }`}
                >
                  Tree
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode("cards")}
                  className={`px-2 py-0.5 text-[10px] ${
                    viewMode === "cards" ? "bg-surface-3 text-text-primary font-medium" : "text-text-muted"
                  }`}
                >
                  Pairs
                </button>
              </div>
            </div>
          </div>

          <div className="overflow-auto flex-1">
            {viewMode === "tree" ? (
              <ul className="space-y-0.5">
                {roots.map((r) => (
                  <Tree key={r.label} node={r} expandAll={expandAll} />
                ))}
                {roots.length === 0 && <li className="text-text-muted">No taxonomy edges yet.</li>}
              </ul>
            ) : (
              <div className="space-y-1.5">
                {parsed.map((pe) => (
                  <div
                    key={pe.candidate.candidate_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded border border-surface-3/70 bg-surface-0 px-2 py-1"
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded bg-surface-2 px-1.5 py-0.5 font-medium text-text-primary">
                        {pe.child}
                      </span>
                      <span className="text-[10px] text-text-muted">── is a type of ──▶</span>
                      <span className="rounded bg-sky-500/15 border border-sky-500/30 px-1.5 py-0.5 font-medium text-sky-200">
                        {pe.parent}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      {pe.candidate.proposed_by && (
                        <span className="font-mono text-[10px] text-text-muted">
                          {pe.candidate.proposed_by}
                        </span>
                      )}
                      <span
                        className={`rounded border px-1.5 py-0.5 text-[10px] ${
                          STATUS_BADGE[pe.candidate.status] || "bg-surface-2 text-text-muted"
                        }`}
                      >
                        {pe.candidate.status}
                      </span>
                    </div>
                  </div>
                ))}
                {parsed.length === 0 && <div className="text-text-muted">No taxonomy edges yet.</div>}
              </div>
            )}
          </div>
        </section>

        <section className="rounded border border-surface-3 bg-surface-1 p-3 flex flex-col max-h-72">
          <h3 className="font-semibold mb-2 shrink-0">
            Unplaced approved vocabulary ({unplacedTerms.length})
          </h3>
          <ul className="space-y-1 overflow-auto flex-1">
            {unplacedTerms.map((t) => (
              <li key={t.candidate_id} className="rounded bg-surface-0 px-2 py-1 text-text-primary">
                {t.label}
              </li>
            ))}
            {unplacedTerms.length === 0 && (
              <li className="text-text-muted">All approved terms appear in taxonomy edges.</li>
            )}
          </ul>
        </section>
      </div>

      <section className="rounded border border-amber-500/30 bg-amber-500/5 p-2.5 text-xs shrink-0">
        <div className="flex items-center justify-between mb-1">
          <p className="font-semibold text-amber-100">Is-a check ({pendingParsed.length} pending)</p>
          <p className="text-[11px] text-text-secondary">
            Before approving: does &quot;child is a type of parent&quot; hold?
          </p>
        </div>
        <div className="grid sm:grid-cols-2 gap-1.5 max-h-32 overflow-auto">
          {pendingParsed.slice(0, 12).map((pe) => (
            <div
              key={pe.candidate.candidate_id}
              className="flex items-center justify-between gap-2 rounded bg-surface-1/70 px-2 py-1 text-[11px]"
            >
              <span className="truncate">
                <span className="font-medium text-text-primary">&quot;{pe.child}&quot;</span>{" "}
                <span className="text-text-muted">is a type of</span>{" "}
                <span className="font-medium text-amber-200">&quot;{pe.parent}&quot;</span>?
              </span>
              {pe.candidate.proposed_by && (
                <span className="font-mono text-[10px] text-text-muted shrink-0">
                  {pe.candidate.proposed_by}
                </span>
              )}
            </div>
          ))}
          {pendingParsed.length === 0 && (
            <div className="text-text-muted">No pending taxonomy edges.</div>
          )}
        </div>
      </section>

      <div className="min-h-[260px] flex flex-col">
        <CandidatePanel
          domain={props.domain}
          layer="taxonomy"
          reviewer={props.reviewer}
          apiKey={props.apiKey}
          setNote={props.setNote}
        />
      </div>
    </div>
  );
}

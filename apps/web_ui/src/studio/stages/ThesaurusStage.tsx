import { useCallback, useEffect, useMemo, useState } from "react";
import { formatApiError, listCandidates } from "../api";
import { CandidatePanel } from "../components/CandidatePanel";
import type { Candidate, StudioContext } from "../types";

type Props = StudioContext;

type RelationKind = "exact_match" | "close_match" | "related";

type ParsedThesaurusEdge = {
  subject: string;
  object: string;
  predicate: RelationKind;
  score: number | null;
  evidenceQuote: string;
  mappingScope: string;
  candidate: Candidate;
};

const PREDICATE_META: Record<
  RelationKind,
  { label: string; symbol: string; hint: string; badge: string }
> = {
  exact_match: {
    label: "Exact match",
    symbol: "≡",
    hint: "Same meaning / interchangeable synonym",
    badge: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  },
  close_match: {
    label: "Close match",
    symbol: "≈",
    hint: "Similar meaning — check not opposite or subtype",
    badge: "bg-violet-500/15 text-violet-300 border-violet-500/30",
  },
  related: {
    label: "Related",
    symbol: "↔",
    hint: "Associative 'see also' link",
    badge: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  },
};

const STATUS_BADGE: Record<string, string> = {
  proposed: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  pending_review: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  approved: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  modified: "bg-violet-500/15 text-violet-300 border-violet-500/30",
  rejected: "bg-rose-500/15 text-rose-300 border-rose-500/30",
};

function normalizePredicate(raw: string): RelationKind {
  const s = raw.toLowerCase().replace(/[^a-z]/g, "");
  if (s === "closematch") return "close_match";
  if (s === "related") return "related";
  return "exact_match";
}

function parseThesaurusEdge(c: Candidate): ParsedThesaurusEdge {
  const rel = (c.relation || {}) as Record<string, unknown>;
  const predicate = normalizePredicate(String(rel.predicate || c.kind || "exact_match"));
  let subject = String(rel.subject_label || rel.subject_id || rel.source || "").trim();
  let object = String(rel.object_label || rel.object_id || rel.target || "").trim();

  if (!subject || !object) {
    const parts = c.label.split(/\s+(?:exact_match|close_match|related|exactMatch|closeMatch)\s+/i);
    if (parts.length === 2) {
      subject = subject || parts[0].trim();
      object = object || parts[1].trim();
    }
  }

  const rawScore = rel.score;
  const score = typeof rawScore === "number" ? rawScore : null;
  const mappingScope = String(rel.mapping_scope || "").trim();
  const evidenceQuote =
    Array.isArray(c.evidence) && c.evidence.length > 0 ? String(c.evidence[0]?.quote || "") : "";

  return {
    subject: subject || c.label,
    object: object || "?",
    predicate,
    score,
    evidenceQuote,
    mappingScope,
    candidate: c,
  };
}

export function ThesaurusStage(props: Props) {
  const { domain, setNote } = props;
  const [rows, setRows] = useState<Candidate[]>([]);
  const [kindFilter, setKindFilter] = useState<"all" | RelationKind>("all");
  const [viewMode, setViewMode] = useState<"grouped" | "pairs">("grouped");

  const load = useCallback(async () => {
    try {
      const data = await listCandidates(domain, "thesaurus");
      setRows(data);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, setNote]);

  useEffect(() => {
    void load();
  }, [load]);

  const parsed = useMemo(() => rows.map(parseThesaurusEdge), [rows]);

  const counts = useMemo(() => {
    const c: Record<RelationKind, number> = { exact_match: 0, close_match: 0, related: 0 };
    for (const p of parsed) c[p.predicate] += 1;
    return c;
  }, [parsed]);

  const visible = useMemo(
    () => (kindFilter === "all" ? parsed : parsed.filter((p) => p.predicate === kindFilter)),
    [parsed, kindFilter],
  );

  // Group by target/anchor concept (`object` for exact_match, `subject` for close_match/related)
  const groups = useMemo(() => {
    const map = new Map<string, ParsedThesaurusEdge[]>();
    for (const pe of visible) {
      const anchor = pe.predicate === "exact_match" ? pe.object : pe.subject;
      if (!map.has(anchor)) map.set(anchor, []);
      map.get(anchor)!.push(pe);
    }
    return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [visible]);

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-y-auto pr-1">
      <section className="rounded border border-surface-3 bg-surface-1 p-3 flex flex-col gap-2.5 shrink-0 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-semibold">Thesaurus Relationships</h3>
            <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] text-text-secondary">
              {parsed.length} total
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded border border-surface-3 overflow-hidden">
              {(
                [
                  ["all", `All (${parsed.length})`],
                  ["exact_match", `≡ Exact (${counts.exact_match})`],
                  ["close_match", `≈ Close (${counts.close_match})`],
                  ["related", `↔ Related (${counts.related})`],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setKindFilter(key)}
                  className={`px-2 py-0.5 text-[10px] ${
                    kindFilter === key
                      ? "bg-surface-3 text-text-primary font-medium"
                      : "text-text-muted hover:text-text-secondary"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            <div className="inline-flex rounded border border-surface-3 overflow-hidden">
              <button
                type="button"
                onClick={() => setViewMode("grouped")}
                className={`px-2 py-0.5 text-[10px] ${
                  viewMode === "grouped"
                    ? "bg-surface-3 text-text-primary font-medium"
                    : "text-text-muted"
                }`}
              >
                By Concept
              </button>
              <button
                type="button"
                onClick={() => setViewMode("pairs")}
                className={`px-2 py-0.5 text-[10px] ${
                  viewMode === "pairs"
                    ? "bg-surface-3 text-text-primary font-medium"
                    : "text-text-muted"
                }`}
              >
                Pairs
              </button>
            </div>
          </div>
        </div>

        <div className="flex flex-wrap gap-2 text-[11px] text-text-secondary">
          {(["exact_match", "close_match", "related"] as const).map((k) => {
            const m = PREDICATE_META[k];
            return (
              <span key={k} className="inline-flex items-center gap-1.5">
                <span className={`rounded border px-1.5 py-0.5 text-[10px] ${m.badge}`}>
                  {m.symbol} {m.label}
                </span>
                <span>{m.hint}</span>
              </span>
            );
          })}
        </div>

        <div className="max-h-64 overflow-auto">
          {visible.length === 0 ? (
            <div className="text-text-muted py-2">
              No thesaurus relationships yet. Approve vocabulary concepts first, then run thesaurus discovery.
            </div>
          ) : viewMode === "grouped" ? (
            <div className="grid sm:grid-cols-2 gap-2">
              {groups.map(([anchor, items]) => (
                <div
                  key={anchor}
                  className="rounded border border-surface-3/80 bg-surface-0 p-2 space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2 border-b border-surface-3/60 pb-1">
                    <span className="font-semibold text-text-primary">{anchor}</span>
                    <span className="text-[10px] text-text-muted">
                      {items.length} {items.length === 1 ? "link" : "links"}
                    </span>
                  </div>
                  <ul className="space-y-1">
                    {items.map((pe) => {
                      const meta = PREDICATE_META[pe.predicate];
                      const other = pe.predicate === "exact_match" ? pe.subject : pe.object;
                      return (
                        <li
                          key={pe.candidate.candidate_id}
                          className="flex flex-wrap items-center justify-between gap-1.5 text-[11px]"
                        >
                          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                            <span className={`rounded border px-1.5 py-0.5 text-[10px] ${meta.badge}`}>
                              {meta.symbol} {meta.label}
                              {pe.score !== null ? ` ${(pe.score * 100).toFixed(1)}%` : ""}
                            </span>
                            <span className="font-medium text-text-primary truncate">{other}</span>
                          </div>
                          <span
                            className={`rounded border px-1.5 py-0.5 text-[10px] ${
                              STATUS_BADGE[pe.candidate.status] || "bg-surface-2 text-text-muted"
                            }`}
                          >
                            {pe.candidate.status}
                          </span>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ))}
            </div>
          ) : (
            <div className="space-y-1.5">
              {visible.map((pe) => {
                const meta = PREDICATE_META[pe.predicate];
                return (
                  <div
                    key={pe.candidate.candidate_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded border border-surface-3/70 bg-surface-0 px-2.5 py-1.5"
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded bg-surface-2 px-1.5 py-0.5 font-medium text-text-primary">
                        {pe.subject}
                      </span>
                      <span className={`rounded border px-1.5 py-0.5 text-[10px] ${meta.badge}`}>
                        {meta.symbol} {meta.label}
                        {pe.score !== null ? ` (${(pe.score * 100).toFixed(1)}%)` : ""}
                      </span>
                      <span className="rounded bg-surface-2 px-1.5 py-0.5 font-medium text-text-primary">
                        {pe.object}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      {pe.evidenceQuote && (
                        <span className="text-[10px] text-text-muted truncate max-w-xs">
                          {pe.evidenceQuote}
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
                );
              })}
            </div>
          )}
        </div>
      </section>

      <section className="rounded border border-amber-500/30 bg-amber-500/5 p-2.5 text-xs shrink-0">
        <p className="font-semibold text-amber-100 mb-0.5">Steward review check</p>
        <p className="text-[11px] text-text-secondary">
          <span className="text-sky-300 font-medium">Exact match:</span> are both terms truly
          interchangeable synonyms (not subtype vs parent like FNMA → GSE, or different ranks like
          Vice President → AVP)?{" "}
          <span className="text-violet-300 font-medium">Close match:</span> high word similarity can
          pair opposites (e.g. impounded vs non-impounded) — reject if they are distinct concepts.
        </p>
      </section>

      <div className="min-h-[260px] flex flex-col">
        <CandidatePanel
          domain={props.domain}
          layer="thesaurus"
          reviewer={props.reviewer}
          apiKey={props.apiKey}
          setNote={props.setNote}
        />
      </div>
    </div>
  );
}

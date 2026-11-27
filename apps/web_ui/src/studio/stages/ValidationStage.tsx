import { useCallback, useEffect, useState } from "react";
import { addCq, evaluateCq, formatApiError, getValidation } from "../api";
import type { StudioContext } from "../types";

type Props = StudioContext & {
  onDrawInGraph?: (focus: string) => void;
};

type CheckRow = {
  name?: string;
  check?: string;
  status?: string;
  blocking?: boolean;
  detail?: string;
  layer?: string;
};

type CqRow = {
  candidate_id?: string;
  question?: string;
  status?: string;
  detail?: string;
  mode?: string;
  row_count?: number;
  matched_nodes?: string[];
  sparql?: string;
};

const SPARQL_TEMPLATES: { label: string; sparql: string }[] = [
  {
    label: "Concepts missing definition",
    sparql: `PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?c ?label WHERE {
  ?c a skos:Concept ; skos:prefLabel|rdfs:label ?label .
  FILTER NOT EXISTS { ?c skos:definition ?d }
} LIMIT 25`,
  },
  {
    label: "Broader hierarchy paths",
    sparql: `PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT ?child ?parent WHERE {
  ?child skos:broader+ ?parent .
} LIMIT 25`,
  },
  {
    label: "Concept labels",
    sparql: `PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?c ?label WHERE {
  ?c a skos:Concept ; skos:prefLabel|rdfs:label ?label .
} LIMIT 25`,
  },
];

export function ValidationStage({ domain, reviewer, apiKey, setNote, onDrawInGraph }: Props) {
  const [matrix, setMatrix] = useState<Record<string, unknown> | null>(null);
  const [cq, setCq] = useState<Record<string, unknown> | null>(null);
  const [question, setQuestion] = useState("");
  const [sparql, setSparql] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [v, e] = await Promise.all([getValidation(domain), evaluateCq(domain)]);
      setMatrix(v);
      setCq(e);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, setNote]);

  useEffect(() => {
    void load();
  }, [load]);

  async function addQuestion() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope.");
      return;
    }
    if (!question.trim()) {
      setNote("Question required.");
      return;
    }
    setBusy(true);
    try {
      await addCq(apiKey, domain, {
        question: question.trim(),
        sparql: sparql.trim() || undefined,
        author: reviewer || "anonymous",
      });
      setQuestion("");
      setSparql("");
      setNote("Competency question added (pending review).");
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  const checks: CheckRow[] = Array.isArray(matrix?.checks)
    ? (matrix!.checks as CheckRow[])
    : Array.isArray(matrix?.rows)
      ? (matrix!.rows as CheckRow[])
      : [];

  const shacl =
    (matrix?.shacl as { detail?: string; conforms?: boolean; ok?: boolean } | undefined) ?? null;

  const cqResults: CqRow[] = Array.isArray(cq?.results) ? (cq!.results as CqRow[]) : [];

  return (
    <div className="flex-1 min-h-0 overflow-auto space-y-3 text-xs">
      <div className="flex items-center justify-between">
        <p className="text-text-secondary">
          Validation matrix status:{" "}
          <span className="font-mono">{String(matrix?.status ?? "—")}</span>
          {matrix?.strict_definitions != null ? (
            <span className="ml-2 text-text-muted">
              strict_definitions={String(matrix.strict_definitions)}
            </span>
          ) : null}
        </p>
        <button type="button" className="underline" onClick={() => void load()}>
          Refresh
        </button>
      </div>

      <section className="rounded border border-surface-3 bg-surface-1 overflow-hidden">
        <table className="w-full text-xs">
          <thead className="bg-surface-1 text-left text-text-muted">
            <tr>
              <th className="px-3 py-2">Check</th>
              <th>Status</th>
              <th>Blocking</th>
              <th>Detail</th>
            </tr>
          </thead>
          <tbody>
            {checks.map((c, i) => (
              <tr key={i} className="border-t border-surface-3">
                <td className="px-3 py-1.5 font-mono">{c.name || c.check || "—"}</td>
                <td>{c.status || "—"}</td>
                <td>{c.blocking ? "yes" : "no"}</td>
                <td className="max-w-md truncate" title={c.detail}>
                  {c.detail || "—"}
                </td>
              </tr>
            ))}
            {checks.length === 0 && (
              <tr>
                <td colSpan={4} className="px-3 py-3 text-text-muted">
                  No checks returned — raw matrix below.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>

      <section className="rounded border border-surface-3 bg-surface-1 p-3">
        <h3 className="font-semibold mb-1">SHACL</h3>
        <p>
          conforms:{" "}
          {String(shacl?.conforms ?? shacl?.ok ?? matrix?.shacl ?? "—")}
        </p>
        <pre className="mt-2 overflow-auto max-h-40 text-[11px]">
          {shacl?.detail || JSON.stringify(matrix?.shacl ?? {}, null, 2)}
        </pre>
      </section>

      <section className="rounded border border-surface-3 bg-surface-1 p-3 space-y-2">
        <h3 className="font-semibold">Competency questions</h3>
        <p className="text-text-muted">
          passed {String(cq?.passed ?? "—")} /{" "}
          {String(cq?.total ?? cqResults.length)} · rate {String(cq?.pass_rate ?? "—")}
        </p>
        <div className="overflow-auto max-h-56 rounded border border-surface-3">
          <table className="w-full text-xs">
            <thead className="bg-surface-0 text-left text-text-muted">
              <tr>
                <th className="px-2 py-1">Question</th>
                <th>Mode</th>
                <th>Status</th>
                <th>Rows</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {cqResults.map((r, i) => {
                const focus = (r.matched_nodes || [])[0] || "";
                return (
                  <tr key={i} className="border-t border-surface-3">
                    <td className="px-2 py-1 max-w-xs truncate" title={r.question}>
                      {r.question || "—"}
                    </td>
                    <td className="font-mono">{r.mode || "—"}</td>
                    <td>{r.status || "—"}</td>
                    <td className="font-mono">{r.row_count ?? "—"}</td>
                    <td>
                      {focus && onDrawInGraph ? (
                        <button
                          type="button"
                          className="underline text-brand-300"
                          onClick={() => onDrawInGraph(focus)}
                        >
                          Draw in Graph
                        </button>
                      ) : (
                        <span className="text-text-muted">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
              {cqResults.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-2 py-3 text-text-muted">
                    No CQ evaluation results.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        <div className="flex flex-wrap gap-2">
          {SPARQL_TEMPLATES.map((t) => (
            <button
              key={t.label}
              type="button"
              className="px-2 py-1 rounded border border-surface-3 text-text-secondary"
              onClick={() => setSparql(t.sparql)}
            >
              {t.label}
            </button>
          ))}
        </div>

        <div className="flex flex-col gap-1">
          <input
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
            placeholder="Question"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
          />
          <textarea
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1 font-mono"
            placeholder="Optional SPARQL"
            rows={3}
            value={sparql}
            onChange={(e) => setSparql(e.target.value)}
          />
          <button
            type="button"
            disabled={busy}
            className="self-start px-3 py-1.5 rounded border border-brand-500/40 text-brand-300 disabled:opacity-50"
            onClick={() => void addQuestion()}
          >
            Add question
          </button>
        </div>
      </section>
    </div>
  );
}

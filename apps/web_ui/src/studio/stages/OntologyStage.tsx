import { useCallback, useEffect, useState } from "react";
import { evaluateCq, formatApiError, getValidation, listCandidates } from "../api";
import { CandidatePanel } from "../components/CandidatePanel";
import type { Candidate, StudioContext } from "../types";

type Props = StudioContext & { onGoValidation?: () => void };

type Tab = "cbox" | "tbox" | "shacl";

export function OntologyStage({
  domain,
  reviewer,
  apiKey,
  setNote,
  onGoValidation,
}: Props) {
  const [tab, setTab] = useState<Tab>("cbox");
  const [cqs, setCqs] = useState<Candidate[]>([]);
  const [cqEval, setCqEval] = useState<Record<string, unknown> | null>(null);
  const [shaclDetail, setShaclDetail] = useState<string>("");
  const [shaclOk, setShaclOk] = useState<boolean | null>(null);

  const load = useCallback(async () => {
    try {
      const [cqRows, evalOut, matrix] = await Promise.all([
        listCandidates(domain, "competency_question"),
        evaluateCq(domain),
        getValidation(domain),
      ]);
      setCqs(cqRows);
      setCqEval(evalOut);
      const shacl = matrix.shacl as
        | { conforms?: boolean; ok?: boolean; detail?: string }
        | undefined;
      setShaclOk(shacl?.conforms ?? shacl?.ok ?? null);
      setShaclDetail(String(shacl?.detail || JSON.stringify(matrix.shacl ?? {}, null, 2)));
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, setNote]);

  useEffect(() => {
    void load();
  }, [load]);

  const tabs: { id: Tab; label: string }[] = [
    { id: "cbox", label: "1 · CBox" },
    { id: "tbox", label: "2 · TBox" },
    { id: "shacl", label: "3 · SHACL & Check" },
  ];

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-2 overflow-hidden">
      <div className="flex flex-wrap gap-1 shrink-0">
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            className={`text-[11px] px-2 py-1 rounded border ${
              tab === t.id
                ? "border-brand-500 text-brand-300 bg-brand-500/10"
                : "border-surface-3 text-text-secondary"
            }`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === "cbox" && (
        <div className="flex-1 min-h-0 overflow-auto space-y-3 text-xs">
          <section className="rounded border border-surface-3 bg-surface-1 p-3 space-y-2">
            <h3 className="font-semibold">Ontology record (CBox)</h3>
            <p className="text-text-secondary">
              Competency questions and namespaces come first — classes and properties follow in TBox.
            </p>
            <dl className="grid grid-cols-[8rem_1fr] gap-1 font-mono">
              <dt className="text-text-muted">namespace</dt>
              <dd className="truncate">https://loanops.local/ontology/{domain}/</dd>
              <dt className="text-text-muted">scheme</dt>
              <dd className="truncate">https://loanops.local/ontology/{domain}/scheme</dd>
              <dt className="text-text-muted">prefix</dt>
              <dd>loanops</dd>
            </dl>
          </section>
          <section className="rounded border border-surface-3 bg-surface-1 p-3 space-y-2">
            <h3 className="font-semibold">Competency questions</h3>
            <p className="text-text-muted">
              {cqs.filter((c) => c.status === "approved" || c.status === "modified").length} approved
              · {cqs.filter((c) => c.status === "proposed" || c.status === "pending_review").length}{" "}
              pending
            </p>
            <ul className="space-y-1 max-h-40 overflow-auto">
              {cqs.slice(0, 12).map((c) => (
                <li key={c.candidate_id} className="truncate">
                  <span className="font-mono text-text-muted mr-2">{c.status}</span>
                  {c.definition || c.label}
                </li>
              ))}
              {cqs.length === 0 && <li className="text-text-muted">No CQ candidates yet.</li>}
            </ul>
            <pre className="overflow-auto max-h-28 text-[11px]">
              {JSON.stringify(
                {
                  passed: cqEval?.passed,
                  total: cqEval?.total ?? (cqEval?.results as unknown[] | undefined)?.length,
                  rate: cqEval?.pass_rate,
                },
                null,
                2,
              )}
            </pre>
          </section>
        </div>
      )}

      {tab === "tbox" && (
        <CandidatePanel
          domain={domain}
          layer="ontology"
          reviewer={reviewer}
          apiKey={apiKey}
          setNote={setNote}
        />
      )}

      {tab === "shacl" && (
        <div className="flex-1 min-h-0 overflow-auto space-y-3 text-xs p-1">
          <section className="rounded border border-surface-3 bg-surface-1 p-3 space-y-2">
            <h3 className="font-semibold">SHACL check</h3>
            <p>
              conforms:{" "}
              <span className="font-mono">
                {shaclOk == null ? "—" : String(shaclOk)}
              </span>
            </p>
            <pre className="overflow-auto max-h-56 text-[11px]">{shaclDetail}</pre>
            {onGoValidation ? (
              <button
                type="button"
                className="px-3 py-1.5 rounded border border-brand-500/40 text-brand-300"
                onClick={onGoValidation}
              >
                Open Validation stage
              </button>
            ) : null}
          </section>
        </div>
      )}
    </div>
  );
}

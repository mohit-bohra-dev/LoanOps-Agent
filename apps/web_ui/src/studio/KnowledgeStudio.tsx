import { useCallback, useEffect, useMemo, useState } from "react";
import { formatApiError, getValidation, listCandidates, listDomains } from "./api";
import { StageChecklist, type ChecklistItem } from "./components/StageChecklist";
import { DiffStage } from "./stages/DiffStage";
import { GraphStage } from "./stages/GraphStage";
import { IngestStage } from "./stages/IngestStage";
import { LayerStage } from "./stages/LayerStage";
import { LearningsStage } from "./stages/LearningsStage";
import { OntologyStage } from "./stages/OntologyStage";
import { RdfStage } from "./stages/RdfStage";
import { ReleasesStage } from "./stages/ReleasesStage";
import { RunsStage } from "./stages/RunsStage";
import { SourcesStage } from "./stages/SourcesStage";
import { TaxonomyStage } from "./stages/TaxonomyStage";
import { ThesaurusStage } from "./stages/ThesaurusStage";
import { ValidationStage } from "./stages/ValidationStage";
import type { SemanticLayer, StudioStage } from "./types";

type Props = { reviewer: string };

const STAGES: { id: StudioStage; label: string; layer?: SemanticLayer }[] = [
  { id: "ingest", label: "Ingest" },
  { id: "runs", label: "Runs" },
  { id: "diff", label: "Diff" },
  { id: "sources", label: "Sources" },
  { id: "vocabulary", label: "Vocabulary", layer: "vocabulary" },
  { id: "metadata_schema", label: "Metadata", layer: "metadata_schema" },
  { id: "taxonomy", label: "Taxonomy", layer: "taxonomy" },
  { id: "thesaurus", label: "Thesaurus", layer: "thesaurus" },
  { id: "ontology", label: "Ontology", layer: "ontology" },
  { id: "competency_question", label: "CQs", layer: "competency_question" },
  { id: "graph", label: "Graph" },
  { id: "rdf", label: "RDF" },
  { id: "validation", label: "Validation" },
  { id: "releases", label: "Releases" },
  { id: "learnings", label: "Learnings" },
];

const LAYER_ORDER: SemanticLayer[] = [
  "vocabulary",
  "metadata_schema",
  "taxonomy",
  "thesaurus",
  "ontology",
  "competency_question",
];

const CHECKLIST_STAGES: StudioStage[] = [
  "vocabulary",
  "metadata_schema",
  "taxonomy",
  "thesaurus",
  "ontology",
  "validation",
  "releases",
];

function isPending(status: string): boolean {
  return status === "pending_review" || status === "proposed" || status === "under_review";
}

function isApproved(status: string): boolean {
  return status === "approved" || status === "modified";
}

export function KnowledgeStudio({ reviewer }: Props) {
  const [stage, setStage] = useState<StudioStage>("vocabulary");
  const [domains, setDomains] = useState<string[]>([]);
  const [domain, setDomain] = useState("escrow");
  const [apiKey, setApiKey] = useState(() => localStorage.getItem("ontology.apiKey") ?? "");
  const [note, setNote] = useState("");
  const [counts, setCounts] = useState<Record<string, { pending: number; approved: number }>>(
    {},
  );
  const [checklistRows, setChecklistRows] = useState<ChecklistItem[]>([]);
  const [graphFocus, setGraphFocus] = useState("");
  const [selectedBatchId, setSelectedBatchId] = useState("");

  const loadDomains = useCallback(async () => {
    try {
      const ds = await listDomains();
      setDomains(ds);
      if (ds.length && !ds.includes(domain)) setDomain(ds[0]);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain]);

  const loadCounts = useCallback(async () => {
    if (!domain) return;
    try {
      const next: Record<string, { pending: number; approved: number }> = {};
      await Promise.all(
        LAYER_ORDER.map(async (layer) => {
          const rows = await listCandidates(domain, layer);
          next[layer] = {
            pending: rows.filter((r) => isPending(r.status)).length,
            approved: rows.filter((r) => isApproved(r.status)).length,
          };
        }),
      );
      setCounts(next);
    } catch {
      /* counts are advisory */
    }
  }, [domain]);

  const loadChecklist = useCallback(async () => {
    if (!domain) return;
    try {
      const matrix = await getValidation(domain);
      const rows = Array.isArray(matrix.rows) ? (matrix.rows as ChecklistItem[]) : [];
      setChecklistRows(rows);
    } catch {
      setChecklistRows([]);
    }
  }, [domain]);

  useEffect(() => {
    void loadDomains();
  }, [loadDomains]);

  useEffect(() => {
    void loadCounts();
    void loadChecklist();
  }, [loadCounts, loadChecklist]);

  const lockHint = useMemo(() => {
    const idx = LAYER_ORDER.indexOf(stage as SemanticLayer);
    if (idx <= 0) return "";
    for (let i = 0; i < idx; i++) {
      const lyr = LAYER_ORDER[i];
      if ((counts[lyr]?.approved ?? 0) === 0) {
        return `Advisory: ${lyr.replace(/_/g, " ")} has no approved terms yet.`;
      }
    }
    return "";
  }, [stage, counts]);

  const ctx = {
    domain,
    reviewer,
    apiKey,
    setNote,
    note,
  };

  function drawInGraph(focus: string) {
    setGraphFocus(focus);
    setStage("graph");
  }

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-2 overflow-hidden">
      <div className="flex flex-wrap gap-2 items-end text-xs shrink-0">
        <label className="flex flex-col gap-1 text-text-secondary">
          Domain
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
            value={domain}
            onChange={(e) => setDomain(e.target.value)}
          >
            {(domains.length ? domains : ["escrow"]).map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-text-secondary">
          X-API-Key
          <input
            type="password"
            className="w-56 bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
            value={apiKey}
            onChange={(e) => {
              setApiKey(e.target.value);
              localStorage.setItem("ontology.apiKey", e.target.value);
            }}
          />
        </label>
        <button
          type="button"
          className="underline text-text-secondary"
          onClick={() => {
            void loadCounts();
            void loadChecklist();
            setNote("");
          }}
        >
          Refresh counts
        </button>
        {note ? <span className="text-amber-200 max-w-xl truncate">{note}</span> : null}
      </div>

      <nav className="flex flex-wrap gap-1 shrink-0">
        {STAGES.map((s) => {
          const c = s.layer ? counts[s.layer] : null;
          return (
            <button
              key={s.id}
              type="button"
              className={`text-[11px] px-2 py-1 rounded border ${
                stage === s.id
                  ? "border-brand-500 text-brand-300 bg-brand-500/10"
                  : "border-surface-3 text-text-secondary"
              }`}
              onClick={() => setStage(s.id)}
            >
              {s.label}
              {c ? (
                <span className="ml-1 font-mono text-text-muted">
                  {c.pending}/{c.approved}
                </span>
              ) : null}
            </button>
          );
        })}
      </nav>

      {lockHint ? (
        <p className="text-[11px] text-amber-200/90 shrink-0">{lockHint}</p>
      ) : (
        <p className="text-[11px] text-text-muted shrink-0">
          Knowledge Studio · ADR-036 pipeline stages · HITL only
        </p>
      )}

      {stage === "ingest" && (
        <IngestStage
          {...ctx}
          onBatchStarted={(bid) => {
            setSelectedBatchId(bid);
            setStage("runs");
          }}
        />
      )}
      {stage === "runs" && (
        <RunsStage
          {...ctx}
          selectedBatchId={selectedBatchId}
          onSelectBatchId={setSelectedBatchId}
          onOpenDiff={(bid) => {
            setSelectedBatchId(bid);
            setStage("diff");
          }}
        />
      )}
      {stage === "diff" && (
        <DiffStage
          {...ctx}
          selectedBatchId={selectedBatchId}
          onSelectBatchId={setSelectedBatchId}
          onNavigateStage={(target) => setStage(target)}
        />
      )}
      {stage === "sources" && <SourcesStage {...ctx} />}
      {stage === "vocabulary" && <LayerStage {...ctx} layer="vocabulary" />}
      {stage === "metadata_schema" && <LayerStage {...ctx} layer="metadata_schema" />}
      {stage === "taxonomy" && <TaxonomyStage {...ctx} />}
      {stage === "thesaurus" && <ThesaurusStage {...ctx} />}
      {stage === "ontology" && (
        <OntologyStage {...ctx} onGoValidation={() => setStage("validation")} />
      )}
      {stage === "competency_question" && (
        <LayerStage {...ctx} layer="competency_question" />
      )}
      {stage === "graph" && <GraphStage {...ctx} initialFocus={graphFocus} />}
      {stage === "rdf" && <RdfStage {...ctx} />}
      {stage === "validation" && (
        <ValidationStage {...ctx} onDrawInGraph={drawInGraph} />
      )}
      {stage === "releases" && <ReleasesStage {...ctx} />}
      {stage === "learnings" && <LearningsStage {...ctx} />}

      {CHECKLIST_STAGES.includes(stage) ? (
        <StageChecklist
          stage={stage}
          rows={checklistRows}
          lockHint={lockHint}
          onContinue={(next) => setStage(next)}
        />
      ) : null}
    </div>
  );
}

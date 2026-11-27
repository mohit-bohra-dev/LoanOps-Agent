import type { StudioStage } from "../types";

export type ChecklistItem = {
  check: string;
  status: string;
  blocking?: boolean;
  detail?: string;
  layer?: string;
};

type Props = {
  stage: StudioStage;
  rows: ChecklistItem[];
  lockHint?: string;
  nextStage?: StudioStage | null;
  onContinue?: (next: StudioStage) => void;
};

const STAGE_LAYERS: Partial<Record<StudioStage, string[]>> = {
  vocabulary: ["vocabulary"],
  metadata_schema: ["metadata_schema"],
  taxonomy: ["taxonomy"],
  thesaurus: ["thesaurus"],
  ontology: ["ontology"],
  competency_question: ["competency_question"],
  validation: ["governance", "vocabulary", "taxonomy", "ontology", "competency_question"],
  releases: ["governance", "vocabulary", "ontology"],
};

const NEXT: Partial<Record<StudioStage, StudioStage>> = {
  sources: "vocabulary",
  vocabulary: "metadata_schema",
  metadata_schema: "taxonomy",
  taxonomy: "thesaurus",
  thesaurus: "ontology",
  ontology: "competency_question",
  competency_question: "validation",
  validation: "releases",
  releases: "rdf",
};

function statusClass(status: string): string {
  if (status === "pass") return "text-emerald-300";
  if (status === "warn") return "text-amber-200";
  if (status === "fail") return "text-red-300";
  return "text-text-muted";
}

export function StageChecklist({ stage, rows, lockHint, nextStage, onContinue }: Props) {
  const layers = STAGE_LAYERS[stage];
  const filtered =
    layers == null
      ? rows.slice(0, 8)
      : rows.filter((r) => !r.layer || layers.includes(r.layer)).slice(0, 8);
  const next = nextStage ?? NEXT[stage] ?? null;

  return (
    <div className="shrink-0 rounded border border-surface-3 bg-surface-1 p-3 text-xs space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-semibold">Stage checklist</h3>
        {next && onContinue ? (
          <button
            type="button"
            className="px-2 py-1 rounded border border-brand-500/40 text-brand-300"
            onClick={() => onContinue(next)}
          >
            Continue to {next.replace(/_/g, " ")}
          </button>
        ) : null}
      </div>
      {lockHint ? <p className="text-amber-200/90">{lockHint}</p> : null}
      <ul className="space-y-1">
        {filtered.map((r, i) => (
          <li key={`${r.check}-${i}`} className="flex gap-2 items-start">
            <span className={`font-mono shrink-0 ${statusClass(r.status)}`}>{r.status}</span>
            <span className="font-mono text-text-secondary">{r.check}</span>
            {r.blocking ? <span className="text-red-300 text-[10px]">blocking</span> : null}
            <span className="text-text-muted truncate" title={r.detail}>
              {r.detail || ""}
            </span>
          </li>
        ))}
        {filtered.length === 0 && (
          <li className="text-text-muted">No validation rows for this stage yet — open Validation.</li>
        )}
      </ul>
    </div>
  );
}

import { CandidatePanel } from "../components/CandidatePanel";
import type { SemanticLayer, StudioContext } from "../types";

type Props = StudioContext & { layer: SemanticLayer };

export function LayerStage({ layer, domain, reviewer, apiKey, setNote }: Props) {
  return (
    <div className="flex-1 min-h-0 flex flex-col gap-2 overflow-hidden">
      <p className="text-xs text-text-secondary shrink-0">
        Review {layer.replace(/_/g, " ")} candidates. Decisions require ontology.review scope.
      </p>
      <CandidatePanel
        domain={domain}
        layer={layer}
        reviewer={reviewer}
        apiKey={apiKey}
        setNote={setNote}
      />
    </div>
  );
}

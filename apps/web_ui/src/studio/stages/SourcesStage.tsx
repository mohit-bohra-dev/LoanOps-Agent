import { useCallback, useEffect, useState } from "react";
import {
  discover,
  formatApiError,
  getGovernance,
  getStructuredIndex,
  kgPage,
  kgStatus,
  pipelineRuns,
  putGovernance,
  startPipeline,
} from "../api";
import type { StudioContext } from "../types";

const LAYERS = [
  "vocabulary",
  "metadata_schema",
  "taxonomy",
  "thesaurus",
  "ontology",
  "competency_question",
] as const;

type Props = StudioContext;

export function SourcesStage({ domain, reviewer, apiKey, setNote }: Props) {
  const [status, setStatus] = useState<Awaited<ReturnType<typeof kgStatus>> | null>(null);
  const [pageDetail, setPageDetail] = useState<Record<string, unknown> | null>(null);
  const [runs, setRuns] = useState<unknown[]>([]);
  const [busy, setBusy] = useState(false);
  const [layer, setLayer] = useState<string>("vocabulary");
  const [indexSummary, setIndexSummary] = useState<Awaited<
    ReturnType<typeof getStructuredIndex>
  > | null>(null);
  const [caps, setCaps] = useState("Sentence case");
  const [abbrevs, setAbbrevs] = useState("Spell out; acronym as alternative label");
  const [ownersText, setOwnersText] = useState("");

  const load = useCallback(async () => {
    try {
      const [s, r, idx, g] = await Promise.all([
        kgStatus(domain),
        pipelineRuns(20),
        getStructuredIndex(domain),
        getGovernance(domain),
      ]);
      setStatus(s);
      const list = Array.isArray(r) ? r : r.runs ?? [];
      setRuns(list);
      setIndexSummary(idx);
      const governance = g.governance as
        | {
            owners?: Record<string, string[]> | string[];
            style_guide?: { capitalization?: string; abbreviations?: string };
          }
        | null;
      const owners = governance?.owners;
      if (Array.isArray(owners)) setOwnersText(owners.join(", "));
      else if (owners && typeof owners === "object") {
        setOwnersText(Object.values(owners).flat().join(", "));
      }
      const sg = governance?.style_guide;
      if (sg?.capitalization) setCaps(String(sg.capitalization));
      if (sg?.abbreviations) setAbbrevs(String(sg.abbreviations));
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, setNote]);

  useEffect(() => {
    void load();
  }, [load]);

  async function openPage(pageId: string) {
    try {
      setPageDetail(await kgPage(pageId, domain));
    } catch (err) {
      setNote(formatApiError(err));
    }
  }

  async function runDiscover() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.publish scope.");
      return;
    }
    setBusy(true);
    try {
      const out = await discover(apiKey, domain, layer);
      setNote(`Discovery queued: ${String(out.pipeline_id)} / ${String(out.run_id)}`);
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function runStructuredIndex() {
    if (!apiKey) {
      setNote("Set X-API-Key to run pipelines.");
      return;
    }
    setBusy(true);
    try {
      const out = await startPipeline(apiKey, "semantic_structured_index", {
        domain,
        environment: "dev",
      });
      setNote(
        `Structured index run: ${String(out.run_id || out.status || "queued")}`,
      );
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function saveStyleGuide() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.admin scope.");
      return;
    }
    const owners = ownersText
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (owners.length === 0) {
      setNote("Owners required to save style guide (reuse existing owners list).");
      return;
    }
    setBusy(true);
    try {
      await putGovernance(apiKey, domain, owners, reviewer || "anonymous", {
        style_guide: {
          capitalization: caps,
          abbreviations: abbrevs,
          number: "Singular unless inherently plural",
          multi_word: "Spaces",
          source_kinds: ["content", "schema"],
        },
      });
      setNote("Style guide saved on governance record.");
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  const pages = status?.page_versions ?? {};

  return (
    <div className="flex-1 min-h-0 overflow-auto space-y-3 text-xs">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
        {[
          ["Pages", status?.pages ?? "—"],
          ["Facts", status?.facts ?? "—"],
          ["Sections tagged", status?.sections_tagged ?? "—"],
          ["Ontology", status?.ontology_version ?? "—"],
        ].map(([k, v]) => (
          <div key={k} className="rounded border border-surface-3 bg-surface-1 p-3">
            <div className="text-text-muted uppercase tracking-wider text-[10px]">{k}</div>
            <div className="text-sm font-mono mt-1">{v}</div>
          </div>
        ))}
      </div>

      <section className="rounded border border-surface-3 bg-surface-1 p-3 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-semibold">Structured index (code / OpenAPI)</h3>
          <button
            type="button"
            disabled={busy}
            className="px-3 py-1.5 rounded border border-brand-500 text-brand-300 bg-brand-500/10 disabled:opacity-50"
            onClick={() => void runStructuredIndex()}
          >
            Build structured index
          </button>
        </div>
        <dl className="grid grid-cols-2 md:grid-cols-4 gap-2 font-mono">
          <div>
            <dt className="text-text-muted text-[10px]">present</dt>
            <dd>{String(indexSummary?.present ?? false)}</dd>
          </div>
          <div>
            <dt className="text-text-muted text-[10px]">symbols</dt>
            <dd>{indexSummary?.symbol_count ?? 0}</dd>
          </div>
          <div>
            <dt className="text-text-muted text-[10px]">enums</dt>
            <dd>{indexSummary?.enum_count ?? 0}</dd>
          </div>
          <div>
            <dt className="text-text-muted text-[10px]">built_at</dt>
            <dd className="truncate">{indexSummary?.built_at || "—"}</dd>
          </div>
        </dl>
        <p className="text-text-muted truncate">
          repos: {(indexSummary?.repositories || []).join(", ") || "—"}
        </p>
      </section>

      <section className="rounded border border-surface-3 bg-surface-1 p-3 space-y-2">
        <h3 className="font-semibold">Style guide (Stage 1)</h3>
        <div className="grid md:grid-cols-2 gap-2">
          <label className="flex flex-col gap-1 text-text-secondary">
            Capitalization
            <select
              className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
              value={caps}
              onChange={(e) => setCaps(e.target.value)}
            >
              <option>Sentence case</option>
              <option>Title Case</option>
              <option>lowercase</option>
            </select>
          </label>
          <label className="flex flex-col gap-1 text-text-secondary">
            Abbreviations
            <input
              className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
              value={abbrevs}
              onChange={(e) => setAbbrevs(e.target.value)}
            />
          </label>
          <label className="flex flex-col gap-1 text-text-secondary md:col-span-2">
            Owners (required to save)
            <input
              className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
              value={ownersText}
              onChange={(e) => setOwnersText(e.target.value)}
              placeholder="alice, bob"
            />
          </label>
        </div>
        <button
          type="button"
          disabled={busy}
          className="px-3 py-1.5 rounded border border-surface-3 text-text-secondary disabled:opacity-50"
          onClick={() => void saveStyleGuide()}
        >
          Save style guide
        </button>
      </section>

      <div className="flex flex-wrap gap-2 items-end">
        <label className="flex flex-col gap-1 text-text-secondary">
          Layer
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
            value={layer}
            onChange={(e) => setLayer(e.target.value)}
          >
            {LAYERS.map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          disabled={busy}
          className="px-3 py-1.5 rounded border border-brand-500 text-brand-300 bg-brand-500/10 disabled:opacity-50"
          onClick={() => void runDiscover()}
        >
          Run discovery
        </button>
        <button type="button" className="underline text-text-secondary" onClick={() => void load()}>
          Refresh
        </button>
      </div>

      <section className="rounded border border-surface-3 bg-surface-1 p-3">
        <h3 className="font-semibold mb-2">Crawl / extraction pages</h3>
        <ul className="space-y-1 max-h-48 overflow-auto">
          {Object.entries(pages).map(([id, meta]) => (
            <li key={id}>
              <button
                type="button"
                className="underline text-left"
                onClick={() => void openPage(id)}
              >
                {id} · facts {meta.facts ?? 0} · onto {meta.ontology_version ?? "—"}
              </button>
            </li>
          ))}
          {Object.keys(pages).length === 0 && (
            <li className="text-text-muted">No page versions yet.</li>
          )}
        </ul>
      </section>

      {pageDetail && (
        <section className="rounded border border-surface-3 bg-surface-1 p-3">
          <div className="flex justify-between mb-1">
            <h3 className="font-semibold">Page detail</h3>
            <button type="button" className="underline" onClick={() => setPageDetail(null)}>
              Close
            </button>
          </div>
          <pre className="overflow-auto max-h-56 text-[11px]">
            {JSON.stringify(pageDetail, null, 2)}
          </pre>
        </section>
      )}

      <section className="rounded border border-surface-3 bg-surface-1 p-3">
        <h3 className="font-semibold mb-2">Recent pipeline runs</h3>
        <pre className="overflow-auto max-h-40 text-[11px]">{JSON.stringify(runs, null, 2)}</pre>
      </section>
    </div>
  );
}

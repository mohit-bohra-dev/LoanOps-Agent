import { useCallback, useEffect, useState } from "react";
import { formatApiError, getArtifact, getReleases } from "../api";
import type { StudioContext } from "../types";

const LAYERS = [
  "",
  "vocabulary",
  "metadata_schema",
  "taxonomy",
  "thesaurus",
  "ontology",
  "competency_question",
];

type Props = StudioContext;

export function RdfStage({ domain, setNote }: Props) {
  const [versions, setVersions] = useState<string[]>([]);
  const [version, setVersion] = useState("");
  const [layer, setLayer] = useState("");
  const [fmt, setFmt] = useState("turtle");
  const [body, setBody] = useState("");
  const [shacl, setShacl] = useState<{
    conforms?: boolean;
    ok?: boolean;
    ran?: boolean;
    detail?: string;
  } | null>(null);

  const loadMeta = useCallback(async () => {
    try {
      const rel = await getReleases(domain);
      setVersions(rel.releases.map((r) => r.version));
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, setNote]);

  const load = useCallback(async () => {
    try {
      const art = await getArtifact(domain, {
        version: version || undefined,
        layer: layer || undefined,
        format: fmt,
      });
      setBody(art.body || "");
      setShacl(art.shacl ?? null);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, version, layer, fmt, setNote]);

  useEffect(() => {
    void loadMeta();
  }, [loadMeta]);

  useEffect(() => {
    void load();
  }, [load]);

  function copy() {
    void navigator.clipboard.writeText(body);
    setNote("Copied RDF to clipboard.");
  }

  function download() {
    const blob = new Blob([body], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${domain}-${version || "draft"}.${fmt === "jsonld" ? "jsonld" : fmt === "nt" ? "nt" : "ttl"}`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const conforms = shacl?.conforms ?? shacl?.ok;

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-2 overflow-hidden text-xs">
      <div className="flex flex-wrap gap-2 items-end shrink-0">
        <label className="flex flex-col gap-1">
          Version
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
            value={version}
            onChange={(e) => setVersion(e.target.value)}
          >
            <option value="">draft (approved)</option>
            {versions.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          Layer
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
            value={layer}
            onChange={(e) => setLayer(e.target.value)}
          >
            {LAYERS.map((l) => (
              <option key={l || "all"} value={l}>
                {l || "all layers"}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          Format
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
            value={fmt}
            onChange={(e) => setFmt(e.target.value)}
          >
            <option value="turtle">Turtle</option>
            <option value="nt">N-Triples</option>
            <option value="jsonld">JSON-LD</option>
          </select>
        </label>
        <span
          className={`px-2 py-1 rounded border ${
            conforms === false
              ? "border-red-500/40 text-red-200"
              : conforms
                ? "border-emerald-500/40 text-emerald-200"
                : "border-surface-3 text-text-muted"
          }`}
        >
          SHACL{" "}
          {shacl?.ran === false
            ? "skipped"
            : conforms === false
              ? "fail"
              : conforms
                ? "pass"
                : "n/a"}
        </span>
        <button type="button" className="underline" onClick={copy}>
          Copy
        </button>
        <button type="button" className="underline" onClick={download}>
          Download
        </button>
      </div>
      {shacl?.detail ? (
        <p className="text-text-muted shrink-0 truncate" title={shacl.detail}>
          {shacl.detail}
        </p>
      ) : null}
      <pre className="flex-1 min-h-0 overflow-auto rounded border border-surface-3 bg-surface-1 p-3 text-[11px] font-mono whitespace-pre">
        {body || "—"}
      </pre>
    </div>
  );
}

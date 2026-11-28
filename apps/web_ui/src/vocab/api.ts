import type {
  ExtractorMetadata,
  RunComparison,
  RunRequestConfig,
  ValidationReport,
  VocabCandidateRecord,
  VocabPresetRecord,
  VocabRunRecord,
} from "./types";

const API = import.meta.env.VITE_AGENT_API_URL ?? "http://127.0.0.1:8000";

async function reqJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`${res.status}: ${text}`);
  }
  return (await res.json()) as T;
}

export async function fetchExtractors(): Promise<ExtractorMetadata[]> {
  const data = await reqJson<{ extractors: ExtractorMetadata[] }>("/vocab/extractors");
  return data.extractors;
}

export async function fetchSources(): Promise<{
  confluence_spaces: Array<{ space_key: string; page_count: number }>;
  local_sops: string[];
  supported_source_types: string[];
}> {
  return reqJson("/vocab/sources");
}

export async function fetchPresets(): Promise<VocabPresetRecord[]> {
  const data = await reqJson<{ presets: VocabPresetRecord[] }>("/vocab/presets");
  return data.presets;
}

export async function savePreset(body: {
  name: string;
  description: string;
  selected_extractors: string[];
  common_config: Record<string, unknown>;
  extractor_configs: Record<string, Record<string, unknown>>;
}): Promise<VocabPresetRecord> {
  const data = await reqJson<{ preset: VocabPresetRecord }>("/vocab/presets", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return data.preset;
}

export async function validateRunConfig(body: RunRequestConfig): Promise<ValidationReport> {
  return reqJson("/vocab/runs/validate", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function startVocabRun(
  body: RunRequestConfig,
): Promise<{ run: VocabRunRecord; candidate_count: number }> {
  return reqJson("/vocab/runs", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function listVocabRuns(domain?: string): Promise<VocabRunRecord[]> {
  const qs = domain ? `?domain=${encodeURIComponent(domain)}` : "";
  const data = await reqJson<{ runs: VocabRunRecord[] }>(`/vocab/runs${qs}`);
  return data.runs;
}

export async function cancelVocabRun(runId: string): Promise<void> {
  await reqJson(`/vocab/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" });
}

export async function fetchRunCandidates(
  runId: string,
  params?: { extractor?: string; search?: string; sort?: string },
): Promise<VocabCandidateRecord[]> {
  const qs = new URLSearchParams();
  if (params?.extractor) qs.set("extractor", params.extractor);
  if (params?.search) qs.set("search", params.search);
  if (params?.sort) qs.set("sort", params.sort);
  const q = qs.toString() ? `?${qs.toString()}` : "";
  const data = await reqJson<{ candidates: VocabCandidateRecord[] }>(
    `/vocab/runs/${encodeURIComponent(runId)}/candidates${q}`,
  );
  return data.candidates;
}

export async function compareVocabRuns(base: string, target: string): Promise<RunComparison> {
  return reqJson(
    `/vocab/runs/compare?base=${encodeURIComponent(base)}&target=${encodeURIComponent(target)}`,
  );
}

export function exportRunUrl(runId: string, format: "json" | "csv" | "skos_ttl"): string {
  return `${API}/vocab/runs/${encodeURIComponent(runId)}/export?format=${format}`;
}

export async function promoteRunToStudio(
  runId: string,
  domain: string,
  apiKey: string,
  candidateIds?: string[],
): Promise<{ promoted_count: number; domain: string }> {
  return reqJson(`/vocab/runs/${encodeURIComponent(runId)}/promote`, {
    method: "POST",
    headers: { "X-API-Key": apiKey },
    body: JSON.stringify({ domain, candidate_ids: candidateIds ?? null }),
  });
}

export async function runGoldenBenchmark(body: {
  domain: string;
  gold_grades: Record<string, "term" | "near-term" | "not">;
  inline_texts?: Array<{ doc_id: string; title: string; text: string }>;
}): Promise<{
  eval_id: string;
  best_benchmark: string;
  results: Array<{
    benchmark: string;
    extractors: string[];
    wall_time_ms: number;
    candidate_count: number;
    metrics: Record<string, number | boolean>;
  }>;
}> {
  return reqJson("/vocab/eval/benchmark", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

import type {
  Candidate,
  GraphView,
  HistoryEvent,
  IngestionBatch,
  IngestPipelineSummary,
  IssueMrLink,
  KnowledgeDiff,
  LearningKind,
  LearningRecord,
  LearningReviewState,
  PipelineRunRow,
  ReviewItem,
  SemanticLayer,
  SourceKind,
  SourceRef,
  ValidationReport,
} from "./types";

export const API = import.meta.env.VITE_AGENT_API_URL ?? "http://127.0.0.1:8000";

export class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, detail: string) {
    super(detail || `HTTP ${status}`);
    this.status = status;
    this.detail = detail;
  }
}

async function parse<T>(res: Response): Promise<T> {
  const body = (await res.json().catch(() => ({}))) as { detail?: string };
  if (!res.ok) {
    throw new ApiError(res.status, String(body.detail ?? `HTTP ${res.status}`));
  }
  return body as T;
}

function authHeaders(apiKey: string): HeadersInit {
  const h: Record<string, string> = { "Content-Type": "application/json" };
  if (apiKey) h["X-API-Key"] = apiKey;
  return h;
}

export async function listDomains(): Promise<string[]> {
  const res = await fetch(`${API}/ontology/domains`);
  const body = await parse<{ domains: string[] }>(res);
  return body.domains ?? [];
}

export async function listCandidates(
  domain: string,
  layer?: SemanticLayer | string,
  status?: string,
): Promise<Candidate[]> {
  const params = new URLSearchParams({ domain });
  if (layer) params.set("layer", layer);
  if (status) params.set("status", status);
  const res = await fetch(`${API}/ontology/candidates?${params}`);
  const body = await parse<{ candidates: Candidate[] }>(res);
  return body.candidates ?? [];
}

export async function candidateHistory(
  candidateId: string,
  domain: string,
): Promise<HistoryEvent[]> {
  const res = await fetch(
    `${API}/ontology/candidates/${encodeURIComponent(candidateId)}/history?domain=${encodeURIComponent(domain)}`,
  );
  const body = await parse<{ events: HistoryEvent[] }>(res);
  return body.events ?? [];
}

export async function decideCandidate(
  apiKey: string,
  candidate: Candidate,
  action: string,
  reviewer: string,
  opts?: {
    reason?: string;
    comment?: string;
    rationale?: string;
    merge_into?: string;
    patch?: Record<string, unknown>;
  },
): Promise<Candidate> {
  const res = await fetch(`${API}/ontology/candidates/${candidate.candidate_id}/decide`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify({
      action,
      reviewer: reviewer || "anonymous",
      expected_revision: candidate.revision,
      domain: candidate.domain,
      reason: opts?.reason,
      comment: opts?.comment,
      rationale: opts?.rationale,
      merge_into: opts?.merge_into,
      patch: opts?.patch,
    }),
  });
  const body = await parse<{ candidate: Candidate }>(res);
  return body.candidate;
}

export async function getSenseSuggestions(
  domain: string,
  candidateId?: string,
): Promise<Record<string, unknown[]>> {
  const qs = candidateId ? `?candidate_id=${encodeURIComponent(candidateId)}` : "";
  const res = await fetch(
    `${API}/ontology/domains/${encodeURIComponent(domain)}/sense-suggestions${qs}`,
  );
  const body = await parse<{ suggestions_by_candidate?: Record<string, unknown[]> }>(res);
  return body.suggestions_by_candidate ?? {};
}

export async function publishDomain(
  apiKey: string,
  domain: string,
  reviewer: string,
  opts?: { strict_definitions?: boolean | null },
) {
  const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/publish`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify({
      reviewer: reviewer || "anonymous",
      strict_definitions: opts?.strict_definitions ?? null,
    }),
  });
  return parse<Record<string, unknown>>(res);
}

export async function rollbackDomain(
  apiKey: string,
  domain: string,
  version: string,
  reviewer: string,
) {
  const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/rollback`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify({ version, reviewer: reviewer || "anonymous" }),
  });
  return parse<Record<string, unknown>>(res);
}

export async function discover(
  apiKey: string,
  domain: string,
  layer: string,
  dryRun = false,
) {
  const res = await fetch(`${API}/ontology/discover`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify({ domain, layer, dry_run: dryRun, triggered_by: "studio" }),
  });
  return parse<Record<string, unknown>>(res);
}

export async function getTaxonomy(domain: string) {
  const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/taxonomy`);
  return parse<{ edges: Candidate[] }>(res);
}

export async function getReleases(domain: string) {
  const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/releases`);
  return parse<{
    domain: string;
    active: string | null;
    releases: {
      version: string;
      published_at?: string;
      published_by?: string;
      change?: string;
      concepts?: number;
      active?: boolean;
      shacl?: { conforms?: boolean; ran?: boolean };
    }[];
  }>(res);
}

export async function getArtifact(
  domain: string,
  opts?: { version?: string; layer?: string; format?: string },
) {
  const params = new URLSearchParams();
  if (opts?.version) params.set("version", opts.version);
  if (opts?.layer) params.set("layer", opts.layer);
  if (opts?.format) params.set("format", opts.format);
  const q = params.toString();
  const res = await fetch(
    `${API}/ontology/domains/${encodeURIComponent(domain)}/artifact${q ? `?${q}` : ""}`,
  );
  return parse<{
    domain: string;
    version: string | null;
    layer?: string | null;
    format: string;
    body: string;
    shacl?: { conforms?: boolean; ok?: boolean; ran?: boolean; detail?: string };
  }>(res);
}

export async function getDiff(domain: string, from: string, to: string) {
  const res = await fetch(
    `${API}/ontology/domains/${encodeURIComponent(domain)}/diff?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`,
  );
  return parse<Record<string, unknown>>(res);
}

export async function getGovernance(domain: string) {
  const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/governance`);
  return parse<Record<string, unknown>>(res);
}

export async function putGovernance(
  apiKey: string,
  domain: string,
  owners: string[],
  createdBy: string,
  opts?: {
    style_guide?: Record<string, unknown> | null;
    strict_definitions?: boolean | null;
  },
) {
  const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/governance`, {
    method: "PUT",
    headers: authHeaders(apiKey),
    body: JSON.stringify({
      owners: { "*": owners },
      created_by: createdBy,
      style_guide: opts?.style_guide ?? undefined,
      strict_definitions: opts?.strict_definitions ?? undefined,
    }),
  });
  return parse<Record<string, unknown>>(res);
}

export async function getStructuredIndex(domain: string) {
  const res = await fetch(
    `${API}/ontology/domains/${encodeURIComponent(domain)}/structured-index`,
  );
  return parse<{
    domain: string;
    present: boolean;
    repositories: string[];
    symbol_count: number;
    enum_count: number;
    built_at?: string | null;
    content_hash?: string | null;
  }>(res);
}

export async function startPipeline(
  apiKey: string,
  pipelineId: string,
  params: Record<string, unknown>,
) {
  const res = await fetch(`${API}/pipelines/${encodeURIComponent(pipelineId)}/runs`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify({ params }),
  });
  return parse<Record<string, unknown>>(res);
}

export async function getValidation(domain: string) {
  const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/validation`);
  return parse<Record<string, unknown>>(res);
}

export async function getChangelog(domain: string) {
  const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/changelog`);
  return parse<{ entries: unknown[] }>(res);
}

export async function runAssist(apiKey: string, domain: string) {
  const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/assist`, {
    method: "POST",
    headers: authHeaders(apiKey),
  });
  return parse<Record<string, unknown>>(res);
}

export async function evaluateCq(domain: string, version?: string) {
  const params = version ? `?version=${encodeURIComponent(version)}` : "";
  const res = await fetch(
    `${API}/ontology/domains/${encodeURIComponent(domain)}/competency-questions/evaluate${params}`,
  );
  return parse<Record<string, unknown>>(res);
}

export async function addCq(
  apiKey: string,
  domain: string,
  body: { question: string; sparql?: string; expected?: string; author: string },
) {
  const res = await fetch(
    `${API}/ontology/domains/${encodeURIComponent(domain)}/competency-questions`,
    {
      method: "POST",
      headers: authHeaders(apiKey),
      body: JSON.stringify(body),
    },
  );
  return parse<Record<string, unknown>>(res);
}

export async function kgStatus(domain: string) {
  const res = await fetch(`${API}/kg/status?domain=${encodeURIComponent(domain)}`);
  return parse<{
    domain: string;
    ontology_version?: string | null;
    pages: number;
    facts: number;
    sections_tagged: number;
    page_versions: Record<string, { facts?: number; ontology_version?: string }>;
  }>(res);
}

export async function kgPage(pageId: string, domain: string) {
  const res = await fetch(
    `${API}/kg/pages/${encodeURIComponent(pageId)}?domain=${encodeURIComponent(domain)}`,
  );
  return parse<Record<string, unknown>>(res);
}

export async function kgGraph(
  domain: string,
  opts?: { version?: string; focus?: string; depth?: number },
): Promise<GraphView> {
  const params = new URLSearchParams({ domain });
  if (opts?.version) params.set("version", opts.version);
  if (opts?.focus) params.set("focus", opts.focus);
  if (opts?.depth != null) params.set("depth", String(opts.depth));
  const res = await fetch(`${API}/kg/graph?${params}`);
  return parse<GraphView>(res);
}

export async function pipelineRuns(limit = 20) {
  const res = await fetch(`${API}/pipelines/runs?limit=${limit}`);
  return parse<{ runs?: unknown[] } | unknown[]>(res);
}

export function formatApiError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 409) return `Revision conflict — reload and retry. ${err.detail}`;
    if (err.status === 403) return `Governance blocked: ${err.detail}`;
    if (err.status === 401) return "Set X-API-Key with the required ontology scope.";
    return err.detail;
  }
  return "Agent API unreachable";
}

export async function listIngestSources(): Promise<SourceRef[]> {
  const res = await fetch(`${API}/ingest/sources`);
  const body = await parse<{ sources: SourceRef[] }>(res);
  return body.sources ?? [];
}

export async function createIngestSource(
  apiKey: string,
  payload: { kind: SourceKind; reference: string },
): Promise<SourceRef> {
  const res = await fetch(`${API}/ingest/sources`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify(payload),
  });
  const body = await parse<{ source: SourceRef }>(res);
  return body.source;
}

export async function deleteIngestSource(apiKey: string, sourceId: string): Promise<void> {
  const res = await fetch(`${API}/ingest/sources/${encodeURIComponent(sourceId)}`, {
    method: "DELETE",
    headers: authHeaders(apiKey),
  });
  await parse<{ deleted: boolean }>(res);
}

export async function validateIngestSource(sourceId: string): Promise<SourceRef> {
  const res = await fetch(`${API}/ingest/sources/${encodeURIComponent(sourceId)}/validate`, {
    method: "POST",
  });
  const body = await parse<{ source: SourceRef }>(res);
  return body.source;
}

export async function listIngestPipelines(
  environment = "dev",
): Promise<IngestPipelineSummary[]> {
  const res = await fetch(
    `${API}/ingest/pipelines?environment=${encodeURIComponent(environment)}`,
  );
  const body = await parse<{ pipelines: IngestPipelineSummary[] }>(res);
  return body.pipelines ?? [];
}

export async function listIngestRepositories(): Promise<Record<string, unknown>[]> {
  const res = await fetch(`${API}/ingest/repositories`);
  const body = await parse<{ repositories: Record<string, unknown>[] }>(res);
  return body.repositories ?? [];
}

export async function registerIngestRepository(
  apiKey: string,
  payload: {
    repository_id: string;
    application: string;
    git_url?: string;
    application_id?: string;
    team?: string;
  },
): Promise<Record<string, unknown>> {
  const res = await fetch(`${API}/ingest/repositories`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify(payload),
  });
  const body = await parse<{ repository: Record<string, unknown> }>(res);
  return body.repository;
}

export async function createIngestBatch(
  apiKey: string,
  payload: {
    domain: string;
    source_ids: string[];
    pipeline_ids: string[];
    params?: Record<string, unknown>;
    created_by?: string;
  },
): Promise<IngestionBatch> {
  const res = await fetch(`${API}/ingest/batches`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify(payload),
  });
  const body = await parse<{ batch: IngestionBatch }>(res);
  return body.batch;
}

export async function validateIngestBatch(batchId: string): Promise<ValidationReport> {
  const res = await fetch(`${API}/ingest/batches/${encodeURIComponent(batchId)}/validate`, {
    method: "POST",
  });
  return parse<ValidationReport>(res);
}

export async function startIngestBatchRuns(
  apiKey: string,
  batchId: string,
  triggeredBy?: string,
): Promise<{ batch: IngestionBatch; run_ids: string[] }> {
  const res = await fetch(`${API}/ingest/batches/${encodeURIComponent(batchId)}/runs`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify({ triggered_by: triggeredBy || "anonymous" }),
  });
  return parse<{ batch: IngestionBatch; run_ids: string[] }>(res);
}

export async function listIngestBatches(opts?: {
  domain?: string;
  status?: string;
}): Promise<IngestionBatch[]> {
  const params = new URLSearchParams();
  if (opts?.domain) params.set("domain", opts.domain);
  if (opts?.status) params.set("status", opts.status);
  const qs = params.toString();
  const res = await fetch(`${API}/ingest/batches${qs ? `?${qs}` : ""}`);
  const body = await parse<{ batches: IngestionBatch[] }>(res);
  return body.batches ?? [];
}

export async function getIngestBatch(batchId: string): Promise<IngestionBatch> {
  const res = await fetch(`${API}/ingest/batches/${encodeURIComponent(batchId)}`);
  const body = await parse<{ batch: IngestionBatch }>(res);
  return body.batch;
}

export async function getIngestBatchReview(
  batchId: string,
  family?: string,
): Promise<ReviewItem[]> {
  const qs = family ? `?family=${encodeURIComponent(family)}` : "";
  const res = await fetch(
    `${API}/ingest/batches/${encodeURIComponent(batchId)}/review${qs}`,
  );
  const body = await parse<{ items: ReviewItem[] }>(res);
  return body.items ?? [];
}

export async function getIngestBatchDiff(batchId: string): Promise<KnowledgeDiff> {
  const res = await fetch(`${API}/ingest/batches/${encodeURIComponent(batchId)}/diff`);
  return parse<KnowledgeDiff>(res);
}

export async function decideEakgProposal(
  apiKey: string,
  proposalId: string,
  body: { decision: "approved" | "rejected"; reviewer?: string; note?: string },
): Promise<Record<string, unknown>> {
  const res = await fetch(
    `${API}/ingest/proposals/${encodeURIComponent(proposalId)}/decide`,
    {
      method: "POST",
      headers: authHeaders(apiKey),
      body: JSON.stringify(body),
    },
  );
  return parse<Record<string, unknown>>(res);
}

export async function approveIngestProcess(
  apiKey: string,
  processId: string,
  reviewer?: string,
): Promise<Record<string, unknown>> {
  const res = await fetch(
    `${API}/ingest/processes/${encodeURIComponent(processId)}/approve`,
    {
      method: "POST",
      headers: authHeaders(apiKey),
      body: JSON.stringify({ reviewer: reviewer || "anonymous" }),
    },
  );
  return parse<Record<string, unknown>>(res);
}

export async function publishEakgCatalog(
  apiKey: string,
  reviewer?: string,
): Promise<Record<string, unknown>> {
  const res = await fetch(`${API}/ingest/publish/eakg-catalog`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify({ reviewer: reviewer || "anonymous" }),
  });
  return parse<Record<string, unknown>>(res);
}

export async function getPipelineRunDetail(runId: string): Promise<PipelineRunRow> {
  const res = await fetch(`${API}/pipelines/runs/${encodeURIComponent(runId)}`);
  return parse<PipelineRunRow>(res);
}

export async function listLearnings(params?: {
  status?: LearningReviewState;
  kind?: LearningKind;
  repository_id?: string;
}): Promise<LearningRecord[]> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.kind) qs.set("kind", params.kind);
  if (params?.repository_id) qs.set("repository_id", params.repository_id);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await fetch(`${API}/learnings${suffix}`);
  return parse<LearningRecord[]>(res);
}

export async function decideLearning(
  apiKey: string,
  learningId: string,
  body: { decision: "approved" | "rejected"; reviewer: string; note?: string },
): Promise<LearningRecord> {
  const res = await fetch(`${API}/learnings/${encodeURIComponent(learningId)}/decide`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify(body),
  });
  return parse<LearningRecord>(res);
}

export async function listIngestLinks(
  apiKey: string,
  params?: {
    issue_key?: string;
    status?: string;
  },
): Promise<IssueMrLink[]> {
  const qs = new URLSearchParams();
  if (params?.issue_key) qs.set("issue_key", params.issue_key);
  if (params?.status) qs.set("status", params.status);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await fetch(`${API}/ingest/links${suffix}`, {
    headers: authHeaders(apiKey),
  });
  const body = await parse<{ links: IssueMrLink[] }>(res);
  return body.links ?? [];
}

export async function discoverIngestLinks(
  apiKey: string,
  payload: {
    issue_key: string;
    project_id?: string;
    mr_iid?: string;
    manual?: boolean;
    reviewer?: string;
    note?: string;
  },
): Promise<{ links: IssueMrLink[]; discovered?: number; manual?: boolean }> {
  const res = await fetch(`${API}/ingest/links`, {
    method: "POST",
    headers: authHeaders(apiKey),
    body: JSON.stringify(payload),
  });
  return parse<{ links: IssueMrLink[]; discovered?: number; manual?: boolean }>(res);
}

export async function decideIngestLink(
  apiKey: string,
  linkId: string,
  body: { decision: "confirm" | "reject"; reviewer?: string; note?: string },
): Promise<IssueMrLink> {
  const res = await fetch(
    `${API}/ingest/links/${encodeURIComponent(linkId)}/decide`,
    {
      method: "POST",
      headers: authHeaders(apiKey),
      body: JSON.stringify(body),
    },
  );
  const out = await parse<{ link: IssueMrLink }>(res);
  return out.link;
}

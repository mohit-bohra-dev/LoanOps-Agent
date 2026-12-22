import { useCallback, useEffect, useMemo, useState } from "react";
import {
  createIngestBatch,
  createIngestSource,
  decideIngestLink,
  deleteIngestSource,
  discoverIngestLinks,
  formatApiError,
  listIngestLinks,
  listIngestPipelines,
  listIngestRepositories,
  listIngestSources,
  registerIngestRepository,
  startIngestBatchRuns,
  validateIngestBatch,
  validateIngestSource,
} from "../api";
import type {
  IngestionBatch,
  IngestPipelineSummary,
  IssueMrLink,
  SourceKind,
  SourceRef,
  StudioContext,
  ValidationReport,
} from "../types";

type Props = StudioContext & {
  onBatchStarted?: (batchId: string) => void;
};

const SOURCE_KINDS: { value: SourceKind; label: string; placeholder: string }[] = [
  { value: "jira_issue", label: "Jira Issue", placeholder: "ESC-101" },
  { value: "gitlab_mr", label: "GitLab MR", placeholder: "MR-401" },
  { value: "gitlab_repo", label: "GitLab Repo", placeholder: "escrow" },
  {
    value: "doc_url",
    label: "Doc URL",
    placeholder: "https://pennymac.atlassian.net/wiki/spaces/SC/pages/...",
  },
];

export function IngestStage({ domain, reviewer, apiKey, setNote, onBatchStarted }: Props) {
  const [sources, setSources] = useState<SourceRef[]>([]);
  const [pipelines, setPipelines] = useState<IngestPipelineSummary[]>([]);
  const [repos, setRepos] = useState<Record<string, unknown>[]>([]);
  const [kind, setKind] = useState<SourceKind>("jira_issue");
  const [reference, setReference] = useState("");
  const [selectedSourceIds, setSelectedSourceIds] = useState<string[]>([]);
  const [selectedPipelineIds, setSelectedPipelineIds] = useState<string[]>([]);
  const [environment, setEnvironment] = useState("dev");
  const [includeOpen, setIncludeOpen] = useState(false);
  const [dryRun, setDryRun] = useState(false);
  const [extraParamsText, setExtraParamsText] = useState("{}");
  const [batch, setBatch] = useState<IngestionBatch | null>(null);
  const [report, setReport] = useState<ValidationReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [showRegisterRepo, setShowRegisterRepo] = useState(false);
  const [newRepoId, setNewRepoId] = useState("");
  const [newRepoApp, setNewRepoApp] = useState("");
  const [newRepoUrl, setNewRepoUrl] = useState("");
  const [linkIssueKey, setLinkIssueKey] = useState("");
  const [discoveredLinks, setDiscoveredLinks] = useState<IssueMrLink[]>([]);

  async function onDiscoverLinks(targetKey?: string) {
    const issueKey = (targetKey ?? linkIssueKey).trim().toUpperCase();
    if (!issueKey) return;
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope to run link discovery.");
      return;
    }
    setBusy(true);
    try {
      setLinkIssueKey(issueKey);
      const out = await discoverIngestLinks(apiKey, {
        issue_key: issueKey,
        reviewer,
      });
      setDiscoveredLinks(out.links);
      setNote(`Discovered ${out.links.length} link(s) for ${issueKey}`);
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onLoadStoredLinks(issueKey?: string) {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope to load stored links.");
      return;
    }
    setBusy(true);
    try {
      const links = await listIngestLinks(
        apiKey,
        issueKey ? { issue_key: issueKey } : undefined,
      );
      setDiscoveredLinks(links);
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onDecideLink(linkId: string, decision: "confirm" | "reject") {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope to confirm or reject links.");
      return;
    }
    setBusy(true);
    try {
      const updated = await decideIngestLink(apiKey, linkId, { decision, reviewer });
      setDiscoveredLinks((prev) =>
        prev.map((l) => (l.link_id === updated.link_id ? updated : l)),
      );
      setNote(`Link ${updated.issue_key} ↔ ${updated.mr_id} marked ${updated.verification_status}`);
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  const load = useCallback(async () => {
    try {
      const [srcs, pipes, repoRows] = await Promise.all([
        listIngestSources(),
        listIngestPipelines(environment),
        listIngestRepositories(),
      ]);
      setSources(srcs);
      setPipelines(pipes);
      setRepos(repoRows);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [environment, setNote]);

  useEffect(() => {
    void load();
  }, [load]);

  const selectedSources = useMemo(
    () => sources.filter((s) => selectedSourceIds.includes(s.source_id)),
    [sources, selectedSourceIds],
  );

  function compatibilityFor(p: IngestPipelineSummary): {
    status: "neutral" | "compatible" | "blocked";
    reason: string;
  } {
    const supported = p.supported_source_kinds ?? [];
    if (selectedSources.length === 0) {
      return {
        status: "neutral",
        reason: supported.length ? `accepts ${supported.join(", ")}` : "not ingestion-mapped",
      };
    }
    const incompatible = selectedSources.filter((s) => !supported.includes(s.kind));
    if (incompatible.length === 0) {
      return { status: "compatible", reason: "Compatible" };
    }
    const badKinds = Array.from(new Set(incompatible.map((s) => s.kind))).join(", ");
    return {
      status: "blocked",
      reason: supported.length
        ? `Blocked: requires ${supported.join("/")}, got ${badKinds}`
        : `Blocked: does not accept ${badKinds}`,
    };
  }

  async function onAddSource() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope.");
      return;
    }
    if (!reference.trim()) return;
    setBusy(true);
    try {
      const created = await createIngestSource(apiKey, {
        kind,
        reference: reference.trim(),
      });
      const validated = await validateIngestSource(created.source_id);
      setReference("");
      setSelectedSourceIds((prev) => [...prev, validated.source_id]);
      setBatch(null);
      setReport(null);
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onValidateSource(sourceId: string) {
    setBusy(true);
    try {
      await validateIngestSource(sourceId);
      setBatch(null);
      setReport(null);
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onRemoveSource(sourceId: string) {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope.");
      return;
    }
    setBusy(true);
    try {
      await deleteIngestSource(apiKey, sourceId);
      setSelectedSourceIds((prev) => prev.filter((id) => id !== sourceId));
      setBatch(null);
      setReport(null);
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onRegisterRepo() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope.");
      return;
    }
    if (!newRepoId.trim() || !newRepoApp.trim()) return;
    setBusy(true);
    try {
      await registerIngestRepository(apiKey, {
        repository_id: newRepoId.trim(),
        application: newRepoApp.trim(),
        git_url: newRepoUrl.trim(),
      });
      setNewRepoId("");
      setNewRepoApp("");
      setNewRepoUrl("");
      setShowRegisterRepo(false);
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onPickRepoAsSource(repoId: string) {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope.");
      return;
    }
    setBusy(true);
    try {
      const existing = sources.find(
        (s) => s.kind === "gitlab_repo" && s.reference === repoId,
      );
      if (existing) {
        await validateIngestSource(existing.source_id);
        setSelectedSourceIds((prev) =>
          prev.includes(existing.source_id) ? prev : [...prev, existing.source_id],
        );
      } else {
        const created = await createIngestSource(apiKey, {
          kind: "gitlab_repo",
          reference: repoId,
        });
        await validateIngestSource(created.source_id);
        setSelectedSourceIds((prev) => [...prev, created.source_id]);
      }
      setBatch(null);
      setReport(null);
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onValidateBatch() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope to create and validate batch.");
      return;
    }
    if (selectedSourceIds.length === 0 || selectedPipelineIds.length === 0) {
      setNote("Select at least one source and one pipeline.");
      return;
    }
    let parsedExtra: Record<string, unknown> = {};
    try {
      const raw = JSON.parse(extraParamsText || "{}");
      if (raw && typeof raw === "object" && !Array.isArray(raw)) {
        parsedExtra = raw as Record<string, unknown>;
      }
    } catch {
      setNote("Parameter overrides must be valid JSON object.");
      return;
    }

    setBusy(true);
    try {
      const created = await createIngestBatch(apiKey, {
        domain,
        source_ids: selectedSourceIds,
        pipeline_ids: selectedPipelineIds,
        params: {
          environment,
          include_open: includeOpen,
          dry_run: dryRun,
          ...parsedExtra,
        },
        created_by: reviewer,
      });
      const val = await validateIngestBatch(created.batch_id);
      setBatch({ ...created, validation_report: val });
      setReport(val);
      setNote(
        val.executable
          ? `Batch ${created.batch_id} validated: executable`
          : `Batch ${created.batch_id} blocked by validation`,
      );
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function onStartRuns() {
    if (!batch || !report?.executable) return;
    if (!apiKey) {
      setNote("Set X-API-Key with pipelines.run scope.");
      return;
    }
    setBusy(true);
    try {
      const out = await startIngestBatchRuns(apiKey, batch.batch_id, reviewer);
      setBatch(out.batch);
      setNote(`Started ${out.run_ids.length} run(s) for batch ${batch.batch_id}`);
      onBatchStarted?.(batch.batch_id);
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  const toggleSource = (sid: string) => {
    setSelectedSourceIds((prev) =>
      prev.includes(sid) ? prev.filter((x) => x !== sid) : [...prev, sid],
    );
    setReport(null);
    setBatch(null);
  };

  const togglePipeline = (pid: string) => {
    setSelectedPipelineIds((prev) =>
      prev.includes(pid) ? prev.filter((x) => x !== pid) : [...prev, pid],
    );
    setReport(null);
    setBatch(null);
  };

  const activePlaceholder =
    SOURCE_KINDS.find((k) => k.value === kind)?.placeholder ?? "";

  return (
    <div className="flex-1 min-h-0 overflow-auto grid grid-cols-1 lg:grid-cols-2 gap-3 text-xs">
      <div className="flex flex-col gap-3">
        <div className="border border-surface-3 rounded p-3 bg-surface-1 flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <h3 className="font-semibold text-text-primary">1. Source References</h3>
            <button type="button" className="underline text-text-secondary" onClick={() => void load()}>
              Refresh
            </button>
          </div>

          <div className="flex flex-wrap gap-2">
            <select
              aria-label="Source kind"
              className="bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
              value={kind}
              onChange={(e) => setKind(e.target.value as SourceKind)}
            >
              {SOURCE_KINDS.map((k) => (
                <option key={k.value} value={k.value}>
                  {k.label}
                </option>
              ))}
            </select>
            <input
              aria-label="Source reference"
              className="flex-1 min-w-48 bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
              placeholder={activePlaceholder}
              value={reference}
              onChange={(e) => setReference(e.target.value)}
            />
            <button
              type="button"
              disabled={busy || !reference.trim()}
              className="px-2.5 py-1 rounded bg-brand-600 text-white disabled:opacity-50"
              onClick={() => void onAddSource()}
            >
              Add & Validate
            </button>
          </div>

          <div className="flex flex-col gap-1 max-h-56 overflow-auto">
            {sources.length === 0 ? (
              <p className="text-text-muted">No sources added yet.</p>
            ) : (
              sources.map((s) => {
                const checked = selectedSourceIds.includes(s.source_id);
                const val = s.validation;
                return (
                  <div
                    key={s.source_id}
                    className="flex items-center justify-between gap-2 border border-surface-3 rounded px-2 py-1.5 bg-surface-0"
                  >
                    <label className="flex items-center gap-2 min-w-0 flex-1 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleSource(s.source_id)}
                      />
                      <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-surface-2 text-text-secondary shrink-0">
                        {s.kind}
                      </span>
                      <span className="truncate text-text-primary">{s.reference}</span>
                    </label>
                    <div className="flex items-center gap-2 shrink-0">
                      {val ? (
                        <span
                          className={`text-[10px] px-1.5 py-0.5 rounded ${
                            val.ok
                              ? "bg-emerald-500/20 text-emerald-300"
                              : "bg-rose-500/20 text-rose-300"
                          }`}
                          title={val.problem ?? "Validated"}
                        >
                          {val.ok ? "ok" : "blocked"}
                        </span>
                      ) : (
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-200">
                          unvalidated
                        </span>
                      )}
                      <button
                        type="button"
                        className="underline text-text-secondary"
                        onClick={() => void onValidateSource(s.source_id)}
                      >
                        Validate
                      </button>
                      {s.kind === "jira_issue" ? (
                        <button
                          type="button"
                          disabled={busy}
                          aria-label={`Discover MR links for ${s.reference}`}
                          className="underline text-brand-300 disabled:opacity-40"
                          onClick={() => void onDiscoverLinks(s.reference)}
                        >
                          Links
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="underline text-rose-300"
                        onClick={() => void onRemoveSource(s.source_id)}
                      >
                        Remove
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
          {sources.some((s) => s.validation && !s.validation.ok) ? (
            <div className="text-[11px] text-rose-300 flex flex-col gap-0.5">
              {sources
                .filter((s) => s.validation && !s.validation.ok)
                .map((s) => (
                  <div key={s.source_id}>
                    {s.reference}: {s.validation?.problem}
                  </div>
                ))}
            </div>
          ) : null}
        </div>

        <div className="border border-surface-3 rounded p-3 bg-surface-1 flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <h3 className="font-semibold text-text-primary">Registered Repositories</h3>
            <button
              type="button"
              className="underline text-text-secondary"
              onClick={() => setShowRegisterRepo((v) => !v)}
            >
              {showRegisterRepo ? "Hide form" : "+ Register repo"}
            </button>
          </div>
          {showRegisterRepo ? (
            <div className="flex flex-wrap gap-2">
              <input
                className="bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary w-28"
                placeholder="repo id"
                value={newRepoId}
                onChange={(e) => setNewRepoId(e.target.value)}
              />
              <input
                className="bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary w-28"
                placeholder="application"
                value={newRepoApp}
                onChange={(e) => setNewRepoApp(e.target.value)}
              />
              <input
                className="flex-1 bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
                placeholder="https://gitlab.local/..."
                value={newRepoUrl}
                onChange={(e) => setNewRepoUrl(e.target.value)}
              />
              <button
                type="button"
                disabled={busy}
                className="px-2 py-1 rounded bg-surface-2 border border-surface-3 text-text-primary"
                onClick={() => void onRegisterRepo()}
              >
                Save
              </button>
            </div>
          ) : null}
          <div className="flex flex-wrap gap-1.5">
            {repos.length === 0 ? (
              <span className="text-text-muted">No repositories registered.</span>
            ) : (
              repos.map((r) => {
                const rid = String(r.repository_id ?? "");
                return (
                  <button
                    key={rid}
                    type="button"
                    className="px-2 py-1 rounded border border-surface-3 bg-surface-0 text-text-primary hover:border-brand-500"
                    onClick={() => void onPickRepoAsSource(rid)}
                    title={`Add ${rid} as gitlab_repo source`}
                  >
                    + {rid}
                  </button>
                );
              })
            )}
          </div>
        </div>
      </div>

      <div className="flex flex-col gap-3">
        <div className="border border-surface-3 rounded p-3 bg-surface-1 flex flex-col gap-2">
          <h3 className="font-semibold text-text-primary">2. Select Extraction Pipelines</h3>
          <div className="flex flex-col gap-1 max-h-64 overflow-auto">
            {pipelines.map((p) => {
              const checked = selectedPipelineIds.includes(p.pipeline_id);
              const compat = compatibilityFor(p);
              const badgeCls =
                compat.status === "compatible"
                  ? "bg-emerald-500/20 text-emerald-300"
                  : compat.status === "blocked"
                    ? "bg-rose-500/20 text-rose-300"
                    : "bg-surface-2 text-text-secondary";
              return (
                <label
                  key={p.pipeline_id}
                  className={`flex items-start justify-between gap-2 border rounded px-2 py-1.5 cursor-pointer ${
                    checked && compat.status === "blocked"
                      ? "border-rose-500/70 bg-rose-500/10"
                      : "border-surface-3 bg-surface-0"
                  }`}
                >
                  <div className="flex items-start gap-2 min-w-0">
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={checked}
                      onChange={() => togglePipeline(p.pipeline_id)}
                    />
                    <div className="min-w-0">
                      <div className="font-medium text-text-primary">
                        {p.title}{" "}
                        <span className="font-mono text-[10px] text-text-muted">
                          ({p.pipeline_id})
                        </span>
                      </div>
                      <div className="text-[11px] text-text-secondary truncate">
                        {p.description}
                      </div>
                    </div>
                  </div>
                  <span className={`text-[10px] px-1.5 py-0.5 rounded shrink-0 ${badgeCls}`}>
                    {compat.reason}
                  </span>
                </label>
              );
            })}
          </div>
        </div>

        <div className="border border-surface-3 rounded p-3 bg-surface-1 flex flex-col gap-2">
          <h3 className="font-semibold text-text-primary">3. Parameters & Batch Gate</h3>
          <div className="flex flex-wrap gap-3 items-center">
            <label className="flex items-center gap-1 text-text-secondary">
              Env
              <select
                className="bg-surface-0 border border-surface-3 rounded px-1.5 py-0.5 text-text-primary"
                value={environment}
                onChange={(e) => setEnvironment(e.target.value)}
              >
                <option value="local">local</option>
                <option value="dev">dev</option>
                <option value="stage">stage</option>
                <option value="prod">prod</option>
              </select>
            </label>
            <label className="flex items-center gap-1 text-text-secondary">
              <input
                type="checkbox"
                checked={includeOpen}
                onChange={(e) => setIncludeOpen(e.target.checked)}
              />
              include_open
            </label>
            <label className="flex items-center gap-1 text-text-secondary">
              <input
                type="checkbox"
                checked={dryRun}
                onChange={(e) => setDryRun(e.target.checked)}
              />
              dry_run
            </label>
          </div>
          <label className="flex flex-col gap-1 text-text-secondary">
            Extra JSON params
            <input
              className="font-mono text-[11px] bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
              value={extraParamsText}
              onChange={(e) => setExtraParamsText(e.target.value)}
            />
          </label>

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy || selectedSourceIds.length === 0 || selectedPipelineIds.length === 0}
              className="px-3 py-1.5 rounded border border-brand-500 text-brand-300 disabled:opacity-50"
              onClick={() => void onValidateBatch()}
            >
              Validate batch
            </button>
            <button
              type="button"
              disabled={busy || !report?.executable || !apiKey}
              className="px-3 py-1.5 rounded bg-brand-600 text-white disabled:opacity-40"
              title={
                !report?.executable
                  ? "Validate batch with executable=true before starting runs"
                  : !apiKey
                    ? "Set X-API-Key with pipelines.run scope"
                    : "Start queued runs for this batch"
              }
              onClick={() => void onStartRuns()}
            >
              Start runs
            </button>
          </div>

          {report ? (
            <div className="border border-surface-3 rounded p-2 bg-surface-0 flex flex-col gap-1 text-[11px]">
              <div className="flex items-center justify-between">
                <span className="font-semibold">
                  Validation: {report.executable ? "EXECUTABLE" : "BLOCKED"}
                </span>
                {batch ? (
                  <span className="font-mono text-text-muted">{batch.batch_id}</span>
                ) : null}
              </div>
              {report.sources
                .filter((s) => !s.ok)
                .map((s) => (
                  <div key={s.source_id} className="text-rose-300">
                    Source {s.reference || s.source_id}: {s.problem}
                  </div>
                ))}
              {report.pairs
                .filter((p) => !p.ok)
                .map((p, idx) => (
                  <div key={`${p.pipeline_id}-${p.source_id}-${idx}`} className="text-rose-300">
                    Pair {p.pipeline_id} / {p.source_id}: {p.reason}
                  </div>
                ))}
              {report.layers
                .filter((l) => !l.ok)
                .map((l, idx) => (
                  <div key={`${l.pipeline_id}-${l.layer}-${idx}`} className="text-rose-300">
                    Layer gate {l.pipeline_id}: requires approved {l.layer}
                  </div>
                ))}
              {report.busy.map((b) => (
                <div key={b.pipeline_id} className="text-rose-300">
                  Busy: {b.pipeline_id} (active run {b.active_run_id})
                </div>
              ))}
              {report.executable ? (
                <div className="text-emerald-300 font-mono">
                  Derived params: {JSON.stringify(report.params)}
                </div>
              ) : null}
            </div>
          ) : null}
        </div>

        <div className="border border-surface-3 rounded p-3 bg-surface-1 flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <h3 className="font-semibold text-text-primary">4. Issue ↔ MR Link Discovery</h3>
            <button
              type="button"
              disabled={busy || !apiKey}
              className="underline text-text-secondary disabled:opacity-40"
              onClick={() => void onLoadStoredLinks(linkIssueKey.trim() || undefined)}
            >
              Load stored
            </button>
          </div>
          <div className="flex flex-wrap gap-2">
            <input
              aria-label="Jira issue key for link discovery"
              className="flex-1 min-w-36 bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
              placeholder="ESC-101"
              value={linkIssueKey}
              onChange={(e) => setLinkIssueKey(e.target.value)}
            />
            <button
              type="button"
              disabled={busy || !linkIssueKey.trim()}
              className="px-2.5 py-1 rounded bg-brand-600 text-white disabled:opacity-50"
              onClick={() => void onDiscoverLinks()}
            >
              Discover Links
            </button>
          </div>
          <div className="flex flex-col gap-1.5 max-h-56 overflow-auto">
            {discoveredLinks.length === 0 ? (
              <p className="text-text-muted">No link candidates loaded yet.</p>
            ) : (
              discoveredLinks.map((lnk) => (
                <div
                  key={lnk.link_id}
                  className="border border-surface-3 rounded px-2 py-1.5 bg-surface-0 flex flex-col gap-1"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-text-primary">
                      {lnk.issue_key} ↔ {lnk.mr_id}
                    </span>
                    <div className="flex items-center gap-1.5">
                      <span className="text-[10px] text-text-secondary">
                        conf {lnk.confidence.toFixed(2)}
                      </span>
                      <span
                        className={`text-[10px] px-1.5 py-0.5 rounded ${
                          lnk.verification_status === "human_confirmed"
                            ? "bg-emerald-500/20 text-emerald-300"
                            : lnk.verification_status === "auto_confirmed"
                              ? "bg-sky-500/20 text-sky-300"
                              : lnk.verification_status === "rejected"
                                ? "bg-rose-500/20 text-rose-300"
                                : "bg-amber-500/20 text-amber-200"
                        }`}
                      >
                        {lnk.verification_status}
                      </span>
                    </div>
                  </div>
                  <div className="text-[10px] text-text-muted">
                    classes: {lnk.source_classes.join(", ") || "none"} · methods:{" "}
                    {lnk.discovery_methods.join(", ")}
                  </div>
                  {lnk.evidence[0]?.excerpt ? (
                    <div className="text-[10px] text-text-secondary truncate">
                      {lnk.evidence[0].source_ref}: {lnk.evidence[0].excerpt}
                    </div>
                  ) : null}
                  <div className="flex items-center gap-2 pt-0.5">
                    <button
                      type="button"
                      disabled={busy || lnk.verification_status === "human_confirmed"}
                      aria-label={`Confirm link between ${lnk.issue_key} and ${lnk.mr_id}`}
                      className="text-[10px] px-2 py-0.5 rounded border border-emerald-500/50 text-emerald-300 disabled:opacity-40"
                      onClick={() => void onDecideLink(lnk.link_id, "confirm")}
                    >
                      Confirm
                    </button>
                    <button
                      type="button"
                      disabled={busy || lnk.verification_status === "rejected"}
                      aria-label={`Reject link between ${lnk.issue_key} and ${lnk.mr_id}`}
                      className="text-[10px] px-2 py-0.5 rounded border border-rose-500/50 text-rose-300 disabled:opacity-40"
                      onClick={() => void onDecideLink(lnk.link_id, "reject")}
                    >
                      Reject
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

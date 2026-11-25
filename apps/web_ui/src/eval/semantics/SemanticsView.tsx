import { useCallback, useEffect, useState } from "react";
import { EvidenceDrawer } from "./EvidenceDrawer";

const API = import.meta.env.VITE_AGENT_API_URL ?? "http://127.0.0.1:8000";

type Candidate = {
  candidate_id: string;
  domain: string;
  layer?: string;
  kind: string;
  label: string;
  status: string;
  evidence_page_count?: number;
  revision: number;
  confidence?: number;
  evidence?: { page_id?: string; section_key?: string; quote?: string }[];
  duplicate_of_suggestions?: unknown[];
  definition?: string;
  proposed_by?: string;
};

type HistoryEvent = {
  action?: string;
  reviewer?: string;
  decided_at?: string;
  reason?: string;
  comment?: string;
};

type Props = { reviewer: string };

const LAYERS = [
  "vocabulary",
  "metadata_schema",
  "taxonomy",
  "thesaurus",
  "ontology",
  "competency_question",
] as const;

const STATUS_COLORS: Record<string, string> = {
  pending_review: "bg-amber-500/20 text-amber-200 border-amber-500/40",
  proposed: "bg-amber-500/20 text-amber-200 border-amber-500/40",
  under_review: "bg-sky-500/20 text-sky-200 border-sky-500/40",
  approved: "bg-emerald-500/20 text-emerald-200 border-emerald-500/40",
  rejected: "bg-red-500/20 text-red-200 border-red-500/40",
  deferred: "bg-violet-500/20 text-violet-200 border-violet-500/40",
  deprecated: "bg-surface-3 text-text-muted border-surface-3",
  merged: "bg-sky-500/20 text-sky-200 border-sky-500/40",
  modified: "bg-violet-500/20 text-violet-200 border-violet-500/40",
};

type Tab = (typeof LAYERS)[number] | "releases" | "kg" | "governance";

export function SemanticsView({ reviewer }: Props) {
  const [tab, setTab] = useState<Tab>("vocabulary");
  const [domains, setDomains] = useState<string[]>([]);
  const [domain, setDomain] = useState("escrow");
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [apiKey, setApiKey] = useState(() => localStorage.getItem("ontology.apiKey") ?? "");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [evidence, setEvidence] = useState<Candidate["evidence"] | null>(null);
  const [history, setHistory] = useState<{ id: string; events: HistoryEvent[] } | null>(null);
  const [diff, setDiff] = useState<Record<string, unknown> | null>(null);
  const [kg, setKg] = useState<Record<string, unknown> | null>(null);
  const [gov, setGov] = useState<Record<string, unknown> | null>(null);
  const [validation, setValidation] = useState<Record<string, unknown> | null>(null);
  const [changelog, setChangelog] = useState<unknown[] | null>(null);
  const [assist, setAssist] = useState<Record<string, unknown> | null>(null);
  const [fromVer, setFromVer] = useState("0.1.0");
  const [toVer, setToVer] = useState("0.2.0");

  const loadDomains = useCallback(async () => {
    try {
      const res = await fetch(`${API}/ontology/domains`);
      if (res.ok) {
        const body = (await res.json()) as { domains: string[] };
        setDomains(body.domains ?? []);
        if (!domain && body.domains?.length) setDomain(body.domains[0]);
      }
    } catch {
      setNote("Agent API unreachable");
    }
  }, [domain]);

  const loadCandidates = useCallback(async () => {
    if (!domain || tab === "releases" || tab === "kg" || tab === "governance") return;
    try {
      const res = await fetch(
        `${API}/ontology/candidates?domain=${encodeURIComponent(domain)}&layer=${encodeURIComponent(tab)}`
      );
      if (res.ok) {
        const body = (await res.json()) as { candidates: Candidate[] };
        setCandidates(body.candidates ?? []);
        setNote("");
      } else setNote(`HTTP ${res.status}`);
    } catch {
      setNote("Agent API unreachable");
    }
  }, [domain, tab]);

  useEffect(() => {
    void loadDomains();
  }, [loadDomains]);

  useEffect(() => {
    void loadCandidates();
  }, [loadCandidates]);

  async function decide(c: Candidate, action: "approve" | "reject" | "defer") {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.review scope.");
      return;
    }
    setBusy(true);
    try {
      const res = await fetch(`${API}/ontology/candidates/${c.candidate_id}/decide`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-API-Key": apiKey },
        body: JSON.stringify({
          action,
          reviewer: reviewer || "anonymous",
          expected_revision: c.revision,
          domain: c.domain || domain,
        }),
      });
      const body = (await res.json()) as { detail?: string };
      setNote(res.ok ? `${action} ok: ${c.label}` : `HTTP ${res.status}: ${body.detail ?? ""}`);
      await loadCandidates();
    } finally {
      setBusy(false);
    }
  }

  async function loadHistory(c: Candidate) {
    const res = await fetch(
      `${API}/ontology/candidates/${encodeURIComponent(c.candidate_id)}/history?domain=${encodeURIComponent(c.domain || domain)}`
    );
    if (res.ok) {
      const body = (await res.json()) as { events: HistoryEvent[] };
      setHistory({ id: c.candidate_id, events: body.events ?? [] });
    }
  }

  async function publish() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.publish scope.");
      return;
    }
    setBusy(true);
    try {
      const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/publish`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-API-Key": apiKey },
        body: JSON.stringify({ reviewer: reviewer || "anonymous" }),
      });
      const body = (await res.json()) as {
        version?: string;
        status?: string;
        error?: string;
        governance?: string;
      };
      setNote(
        res.ok && body.status === "ok"
          ? `Published ${body.version} (${body.governance ?? ""})`
          : `Error: ${body.error ?? body.status}`
      );
      await loadCandidates();
    } finally {
      setBusy(false);
    }
  }

  async function loadDiff() {
    const res = await fetch(
      `${API}/ontology/domains/${encodeURIComponent(domain)}/diff?from=${encodeURIComponent(fromVer)}&to=${encodeURIComponent(toVer)}`
    );
    if (res.ok) setDiff((await res.json()) as Record<string, unknown>);
  }

  async function loadKg() {
    const res = await fetch(`${API}/kg/status?domain=${encodeURIComponent(domain)}`);
    if (res.ok) setKg((await res.json()) as Record<string, unknown>);
  }

  async function loadGovernance() {
    const [g, v, c] = await Promise.all([
      fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/governance`),
      fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/validation`),
      fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/changelog`),
    ]);
    if (g.ok) setGov((await g.json()) as Record<string, unknown>);
    if (v.ok) setValidation((await v.json()) as Record<string, unknown>);
    if (c.ok) {
      const body = (await c.json()) as { entries: unknown[] };
      setChangelog(body.entries ?? []);
    }
    // Assist is manual only — opening this tab must not spend LLM calls.
  }

  async function runAssist() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.publish scope to run assist.");
      return;
    }
    setBusy(true);
    try {
      const a = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/assist`, {
        method: "POST",
        headers: { "X-API-Key": apiKey },
      });
      if (a.ok) {
        setAssist((await a.json()) as Record<string, unknown>);
        setNote("Assist run queued/complete (proposals only — never publishes).");
      } else {
        setNote(`Assist HTTP ${a.status}`);
      }
    } catch {
      setNote("Assist failed — Agent API unreachable");
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (tab === "kg") void loadKg();
    if (tab === "governance") void loadGovernance();
  }, [tab, domain]);

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <p className="text-xs text-text-secondary shrink-0">
        Semantic foundation review (ADR-036). Layers + governance / AI assist.
        {note ? ` — ${note}` : ""}
      </p>

      <div className="flex flex-wrap gap-1 shrink-0">
        {[...LAYERS, "releases", "kg", "governance"].map((t) => (
          <button
            key={t}
            type="button"
            className={`text-[11px] px-2 py-1 rounded border ${
              tab === t
                ? "border-brand-500 text-brand-300 bg-brand-500/10"
                : "border-surface-3 text-text-secondary"
            }`}
            onClick={() => setTab(t as Tab)}
          >
            {t}
          </button>
        ))}
      </div>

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
            value={apiKey}
            className="w-56 bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
            onChange={(e) => {
              setApiKey(e.target.value);
              localStorage.setItem("ontology.apiKey", e.target.value);
            }}
          />
        </label>
        <button type="button" className="underline text-text-secondary" onClick={() => void loadCandidates()}>
          Refresh
        </button>
        <button
          type="button"
          disabled={busy}
          className="text-xs px-3 py-1.5 rounded border border-brand-500 text-brand-300 bg-brand-500/10 disabled:opacity-50"
          onClick={() => void publish()}
        >
          Publish pack
        </button>
      </div>

      {tab === "releases" && (
        <div className="space-y-2 text-xs">
          <div className="flex gap-2 items-end">
            <label className="flex flex-col gap-1">
              From
              <input
                className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
                value={fromVer}
                onChange={(e) => setFromVer(e.target.value)}
              />
            </label>
            <label className="flex flex-col gap-1">
              To
              <input
                className="bg-surface-0 border border-surface-3 rounded px-2 py-1"
                value={toVer}
                onChange={(e) => setToVer(e.target.value)}
              />
            </label>
            <button type="button" className="underline" onClick={() => void loadDiff()}>
              Diff
            </button>
          </div>
          <pre className="bg-surface-1 border border-surface-3 rounded p-2 overflow-auto max-h-96">
            {JSON.stringify(diff ?? {}, null, 2)}
          </pre>
        </div>
      )}

      {tab === "kg" && (
        <pre className="bg-surface-1 border border-surface-3 rounded p-2 overflow-auto max-h-96 text-xs">
          {JSON.stringify(kg ?? {}, null, 2)}
        </pre>
      )}

      {tab === "governance" && (
        <div className="flex-1 min-h-0 overflow-auto space-y-3 text-xs">
          <section className="bg-surface-1 border border-surface-3 rounded p-3">
            <h3 className="font-semibold mb-1 text-text-primary">Owners</h3>
            <pre className="overflow-auto max-h-40">{JSON.stringify(gov ?? {}, null, 2)}</pre>
          </section>
          <section className="bg-surface-1 border border-surface-3 rounded p-3">
            <h3 className="font-semibold mb-1 text-text-primary">Validation matrix</h3>
            <pre className="overflow-auto max-h-56">{JSON.stringify(validation ?? {}, null, 2)}</pre>
          </section>
          <section className="bg-surface-1 border border-surface-3 rounded p-3">
            <h3 className="font-semibold mb-1 text-text-primary">Changelog</h3>
            <pre className="overflow-auto max-h-40">{JSON.stringify(changelog ?? [], null, 2)}</pre>
          </section>
          <section className="bg-surface-1 border border-surface-3 rounded p-3">
            <div className="flex items-center justify-between gap-2 mb-1">
              <h3 className="font-semibold text-text-primary">AI assist findings</h3>
              <button
                type="button"
                disabled={busy}
                className="text-[11px] px-2 py-1 rounded border border-brand-500/40 text-brand-300 disabled:opacity-50"
                onClick={() => void runAssist()}
              >
                Run assist
              </button>
            </div>
            <p className="text-text-muted mb-2">
              Manual only. Writes proposed vocab/taxonomy candidates; never approves or publishes.
              Hierarchy edges require both ends in approved vocabulary.
            </p>
            <pre className="overflow-auto max-h-40">{JSON.stringify(assist ?? {}, null, 2)}</pre>
          </section>
        </div>
      )}

      {tab !== "releases" && tab !== "kg" && tab !== "governance" && (
        <div className="flex-1 min-h-0 overflow-auto rounded border border-surface-3 bg-surface-1">
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-surface-1 text-left text-text-muted">
              <tr>
                <th className="px-3 py-2">Label</th>
                <th>Kind</th>
                <th>Status</th>
                <th>By</th>
                <th>Conf</th>
                <th>Evidence</th>
                <th className="text-right px-3">Actions</th>
              </tr>
            </thead>
            <tbody>
              {candidates.map((c) => (
                <tr key={c.candidate_id} className="border-t border-surface-3 hover:bg-surface-2">
                  <td className="px-3 py-1.5 max-w-[22rem] truncate" title={c.definition || c.label}>
                    {c.label}
                  </td>
                  <td className="font-mono">{c.kind}</td>
                  <td>
                    <span
                      className={`text-[10px] px-2 py-0.5 rounded-full border ${
                        STATUS_COLORS[c.status] ?? "border-surface-3"
                      }`}
                    >
                      {c.status}
                    </span>
                  </td>
                  <td className="font-mono text-text-muted">{c.proposed_by || "—"}</td>
                  <td className="font-mono">
                    {c.confidence != null ? c.confidence.toFixed(2) : "—"}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="underline text-text-secondary"
                      onClick={() => setEvidence(c.evidence ?? [])}
                    >
                      {c.evidence_page_count ?? c.evidence?.length ?? 0}
                    </button>
                  </td>
                  <td className="text-right px-3 py-1.5 whitespace-nowrap space-x-1">
                    <button
                      type="button"
                      className="text-[11px] px-2 py-1 rounded border border-surface-3 text-text-secondary"
                      onClick={() => void loadHistory(c)}
                    >
                      History
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      className="text-[11px] px-2 py-1 rounded border border-emerald-500/40 text-emerald-200"
                      onClick={() => void decide(c, "approve")}
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      className="text-[11px] px-2 py-1 rounded border border-red-500/40 text-red-200"
                      onClick={() => void decide(c, "reject")}
                    >
                      Reject
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      className="text-[11px] px-2 py-1 rounded border border-violet-500/40 text-violet-200"
                      onClick={() => void decide(c, "defer")}
                    >
                      Defer
                    </button>
                  </td>
                </tr>
              ))}
              {candidates.length === 0 && (
                <tr>
                  <td colSpan={7} className="px-3 py-4 text-text-muted">
                    No candidates for this layer.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {history && (
        <div className="fixed inset-y-0 right-0 w-[28rem] max-w-full bg-surface-1 border-l border-surface-3 shadow-xl z-40 flex flex-col">
          <div className="flex items-center justify-between px-3 py-2 border-b border-surface-3">
            <h3 className="text-sm font-semibold">History — {history.id.slice(0, 12)}…</h3>
            <button type="button" className="text-xs underline" onClick={() => setHistory(null)}>
              Close
            </button>
          </div>
          <ol className="flex-1 overflow-auto p-3 space-y-2 text-xs">
            {history.events.map((e, i) => (
              <li key={`${e.decided_at}-${i}`} className="border border-surface-3 rounded p-2">
                <div className="font-mono text-text-primary">
                  {e.action} · {e.reviewer || "?"}
                </div>
                <div className="text-text-muted">{e.decided_at}</div>
                {(e.reason || e.comment) && (
                  <div className="mt-1 text-text-secondary">{e.reason || e.comment}</div>
                )}
              </li>
            ))}
            {history.events.length === 0 && (
              <li className="text-text-muted">No decision events yet.</li>
            )}
          </ol>
        </div>
      )}

      {evidence && <EvidenceDrawer evidence={evidence} onClose={() => setEvidence(null)} />}
    </div>
  );
}

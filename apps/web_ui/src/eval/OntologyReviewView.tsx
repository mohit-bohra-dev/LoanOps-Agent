import { useCallback, useEffect, useState } from "react";

const API = import.meta.env.VITE_AGENT_API_URL ?? "http://127.0.0.1:8000";

type Candidate = {
  candidate_id: string;
  domain: string;
  kind: string;
  label: string;
  status: string;
  evidence_page_count: number;
  revision: number;
};

type Props = {
  reviewer: string;
};

const STATUS_COLORS: Record<string, string> = {
  pending_review: "bg-amber-500/20 text-amber-200 border-amber-500/40",
  approved: "bg-emerald-500/20 text-emerald-200 border-emerald-500/40",
  rejected: "bg-red-500/20 text-red-200 border-red-500/40",
  merged: "bg-sky-500/20 text-sky-200 border-sky-500/40",
  modified: "bg-violet-500/20 text-violet-200 border-violet-500/40",
  unstaged: "bg-surface-3 text-text-secondary border-surface-3",
};

export function OntologyReviewView({ reviewer }: Props) {
  const [domains, setDomains] = useState<string[]>([]);
  const [domain, setDomain] = useState("");
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [apiKey, setApiKey] = useState(() => localStorage.getItem("ontology.apiKey") ?? "");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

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
    if (!domain) return;
    try {
      const res = await fetch(`${API}/ontology/candidates?domain=${encodeURIComponent(domain)}`);
      if (res.ok) {
        const body = (await res.json()) as { candidates: Candidate[] };
        setCandidates(body.candidates ?? []);
        setNote("");
      } else {
        setNote(`HTTP ${res.status}`);
      }
    } catch {
      setNote("Agent API unreachable");
    }
  }, [domain]);

  useEffect(() => {
    void loadDomains();
  }, [loadDomains]);

  useEffect(() => {
    void loadCandidates();
  }, [loadCandidates]);

  function rememberKey(key: string) {
    setApiKey(key);
    localStorage.setItem("ontology.apiKey", key);
  }

  async function decide(c: Candidate, action: "approve" | "reject") {
    if (!apiKey) {
      setNote("Set an X-API-Key with scope ontology.review first.");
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
          domain: c.domain,
        }),
      });
      if (res.ok) {
        setNote(`${action} ok: ${c.label}`);
        await loadCandidates();
      } else {
        setNote(`HTTP ${res.status}: ${(await res.text()).slice(0, 160)}`);
      }
    } catch (err) {
      setNote(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function publish() {
    if (!apiKey) {
      setNote("Set an X-API-Key with scope ontology.publish first.");
      return;
    }
    setBusy(true);
    try {
      const res = await fetch(`${API}/ontology/domains/${encodeURIComponent(domain)}/publish`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-API-Key": apiKey },
        body: JSON.stringify({ reviewer: reviewer || "anonymous" }),
      });
      const body = (await res.json()) as { status?: string; version?: string; error?: string };
      setNote(res.ok ? `Published ${body.version ?? ""} (${body.status})` : `Error: ${body.error}`);
      await loadCandidates();
    } catch (err) {
      setNote(String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3 overflow-hidden">
      <p className="text-xs text-text-secondary shrink-0">
        Ontology candidate review (ADR-035 Phase 2). Approve/reject discovered candidates, then
        publish an immutable SemVer release.{note ? ` — ${note}` : ""}
      </p>

      <div className="flex flex-wrap gap-2 items-end text-xs shrink-0">
        <label className="flex flex-col gap-1 text-text-secondary">
          Domain
          <select
            className="bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
            value={domain}
            onChange={(e) => setDomain(e.target.value)}
          >
            {domains.length === 0 && <option value="">(no domains)</option>}
            {domains.map((d) => (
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
            placeholder="ontology.review / publish scope"
            className="w-56 bg-surface-0 border border-surface-3 rounded px-2 py-1 text-text-primary"
            onChange={(e) => rememberKey(e.target.value)}
          />
        </label>
        <button
          type="button"
          className="text-xs text-text-secondary underline"
          onClick={() => void loadCandidates()}
        >
          Refresh
        </button>
        <button
          type="button"
          disabled={busy || !domain}
          className="text-xs px-3 py-1.5 rounded border border-brand-500 text-brand-300 bg-brand-500/10 disabled:opacity-50"
          onClick={() => void publish()}
        >
          Publish release
        </button>
      </div>

      <div className="flex-1 min-h-0 overflow-auto rounded border border-surface-3 bg-surface-1">
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-surface-1 text-left text-text-muted">
            <tr>
              <th className="px-3 py-2">Label</th>
              <th>Kind</th>
              <th>Status</th>
              <th>Evidence</th>
              <th>Rev</th>
              <th className="text-right px-3">Actions</th>
            </tr>
          </thead>
          <tbody>
            {candidates.map((c) => (
              <tr key={c.candidate_id} className="border-t border-surface-3 hover:bg-surface-2">
                <td className="px-3 py-1.5 max-w-[22rem] truncate" title={c.label}>
                  {c.label}
                </td>
                <td className="font-mono">{c.kind}</td>
                <td>
                  <span
                    className={`text-[10px] px-2 py-0.5 rounded-full border ${
                      STATUS_COLORS[c.status] ?? "border-surface-3 text-text-secondary"
                    }`}
                  >
                    {c.status}
                  </span>
                </td>
                <td className="font-mono">{c.evidence_page_count}</td>
                <td className="font-mono">{c.revision}</td>
                <td className="text-right px-3 py-1.5 whitespace-nowrap">
                  <button
                    type="button"
                    disabled={busy}
                    className="text-[11px] px-2 py-1 rounded border border-emerald-500/40 text-emerald-200 disabled:opacity-50"
                    onClick={() => void decide(c, "approve")}
                  >
                    Approve
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    className="ml-1 text-[11px] px-2 py-1 rounded border border-red-500/40 text-red-200 disabled:opacity-50"
                    onClick={() => void decide(c, "reject")}
                  >
                    Reject
                  </button>
                </td>
              </tr>
            ))}
            {candidates.length === 0 && (
              <tr>
                <td colSpan={6} className="px-3 py-4 text-text-muted">
                  No candidates for this domain yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

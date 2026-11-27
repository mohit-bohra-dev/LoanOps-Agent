import { useCallback, useEffect, useState } from "react";
import {
  formatApiError,
  getChangelog,
  getDiff,
  getGovernance,
  getReleases,
  publishDomain,
  putGovernance,
  rollbackDomain,
  runAssist,
} from "../api";
import type { StudioContext } from "../types";

type Props = StudioContext;

export function ReleasesStage({ domain, reviewer, apiKey, setNote }: Props) {
  const [releases, setReleases] = useState<
    Awaited<ReturnType<typeof getReleases>>["releases"]
  >([]);
  const [active, setActive] = useState<string | null>(null);
  const [fromVer, setFromVer] = useState("");
  const [toVer, setToVer] = useState("");
  const [diff, setDiff] = useState<Record<string, unknown> | null>(null);
  const [gov, setGov] = useState<Record<string, unknown> | null>(null);
  const [ownersText, setOwnersText] = useState("");
  const [changelog, setChangelog] = useState<unknown[]>([]);
  const [assistReport, setAssistReport] = useState<Record<string, unknown> | null>(null);
  const [busy, setBusy] = useState(false);
  const [strictDefinitions, setStrictDefinitions] = useState(false);

  const load = useCallback(async () => {
    try {
      const [rel, g, c] = await Promise.all([
        getReleases(domain),
        getGovernance(domain),
        getChangelog(domain),
      ]);
      setReleases(rel.releases);
      setActive(rel.active);
      if (!fromVer && rel.releases.length > 1) setFromVer(rel.releases[1]?.version || "");
      if (!toVer && rel.active) setToVer(rel.active);
      setGov(g);
      const governance = g.governance as { owners?: Record<string, string[]> | string[] } | null;
      const owners = governance?.owners;
      if (Array.isArray(owners)) setOwnersText(owners.join(", "));
      else if (owners && typeof owners === "object") {
        const flat = Object.values(owners).flat();
        setOwnersText(flat.join(", "));
      }
      setChangelog(c.entries ?? []);
    } catch (err) {
      setNote(formatApiError(err));
    }
  }, [domain, setNote, fromVer, toVer]);

  useEffect(() => {
    void load();
  }, [load]);

  async function publish() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.publish scope.");
      return;
    }
    if (!window.confirm(`Publish pack for ${domain}?`)) return;
    setBusy(true);
    try {
      const out = await publishDomain(apiKey, domain, reviewer, {
        strict_definitions: strictDefinitions ? true : null,
      });
      setNote(
        out.status === "ok"
          ? `Published ${String(out.version)}`
          : `Publish ${String(out.status)}: ${String(out.error ?? "")}`,
      );
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function rollback(ver: string) {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.publish scope.");
      return;
    }
    if (!window.confirm(`Roll back active pointer to ${ver}?`)) return;
    setBusy(true);
    try {
      const out = await rollbackDomain(apiKey, domain, ver, reviewer);
      setNote(`Rollback ${String(out.status)} → ${ver}`);
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function loadDiff() {
    if (!fromVer || !toVer) return;
    try {
      setDiff(await getDiff(domain, fromVer, toVer));
    } catch (err) {
      setNote(formatApiError(err));
    }
  }

  async function saveOwners() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.admin scope.");
      return;
    }
    setBusy(true);
    try {
      const owners = ownersText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      await putGovernance(apiKey, domain, owners, reviewer);
      setNote("Governance owners updated.");
      await load();
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  async function runAssistClick() {
    if (!apiKey) {
      setNote("Set X-API-Key with ontology.publish scope.");
      return;
    }
    setBusy(true);
    try {
      setAssistReport(await runAssist(apiKey, domain));
      setNote("Assist run queued/complete — proposals only, never publishes.");
    } catch (err) {
      setNote(formatApiError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex-1 min-h-0 overflow-auto space-y-3 text-xs">
      <div className="flex flex-wrap gap-2 items-center">
        <span className="text-text-secondary">
          Active: <span className="font-mono">{active ?? "—"}</span>
        </span>
        <label className="flex items-center gap-1 text-text-secondary">
          <input
            type="checkbox"
            checked={strictDefinitions}
            onChange={(e) => setStrictDefinitions(e.target.checked)}
          />
          Strict definitions (block empty / self-ref)
        </label>
        <button
          type="button"
          disabled={busy}
          className="px-3 py-1.5 rounded border border-brand-500 text-brand-300 bg-brand-500/10 disabled:opacity-50"
          onClick={() => void publish()}
        >
          Publish pack
        </button>
        <button type="button" className="underline" onClick={() => void load()}>
          Refresh
        </button>
      </div>

      <section className="rounded border border-surface-3 bg-surface-1 overflow-hidden">
        <table className="w-full">
          <thead className="text-left text-text-muted">
            <tr>
              <th className="px-3 py-2">Version</th>
              <th>Published</th>
              <th>By</th>
              <th>Change</th>
              <th>SHACL</th>
              <th>Concepts</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {releases.map((r) => (
              <tr key={r.version} className="border-t border-surface-3">
                <td className="px-3 py-1.5 font-mono">
                  {r.version}
                  {r.active || r.version === active ? (
                    <span className="ml-2 text-[10px] text-emerald-200">active</span>
                  ) : null}
                </td>
                <td>{r.published_at || "—"}</td>
                <td>{r.published_by || "—"}</td>
                <td>{r.change || "—"}</td>
                <td>{String(r.shacl?.conforms ?? "—")}</td>
                <td>{r.concepts ?? "—"}</td>
                <td className="px-2">
                  {r.version !== active && (
                    <button
                      type="button"
                      disabled={busy}
                      className="underline text-amber-200"
                      onClick={() => void rollback(r.version)}
                    >
                      Rollback
                    </button>
                  )}
                </td>
              </tr>
            ))}
            {releases.length === 0 && (
              <tr>
                <td colSpan={7} className="px-3 py-3 text-text-muted">
                  No releases yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>

      <section className="rounded border border-surface-3 bg-surface-1 p-3 space-y-2">
        <h3 className="font-semibold">Diff</h3>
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
        <pre className="overflow-auto max-h-48 text-[11px]">{JSON.stringify(diff ?? {}, null, 2)}</pre>
      </section>

      <section className="rounded border border-surface-3 bg-surface-1 p-3 space-y-2">
        <h3 className="font-semibold">Governance owners</h3>
        <pre className="overflow-auto max-h-24 text-[11px]">{JSON.stringify(gov ?? {}, null, 2)}</pre>
        <div className="flex gap-2">
          <input
            className="flex-1 bg-surface-0 border border-surface-3 rounded px-2 py-1"
            value={ownersText}
            onChange={(e) => setOwnersText(e.target.value)}
            placeholder="owner1, owner2"
          />
          <button
            type="button"
            disabled={busy}
            className="px-2 py-1 rounded border border-surface-3"
            onClick={() => void saveOwners()}
          >
            Save owners
          </button>
        </div>
      </section>

      <section className="rounded border border-surface-3 bg-surface-1 p-3">
        <h3 className="font-semibold mb-1">Changelog</h3>
        <pre className="overflow-auto max-h-40 text-[11px]">
          {JSON.stringify(changelog, null, 2)}
        </pre>
      </section>

      <section className="rounded border border-surface-3 bg-surface-1 p-3 space-y-2">
        <div className="flex justify-between items-center">
          <h3 className="font-semibold">AI assist</h3>
          <button
            type="button"
            disabled={busy}
            className="px-2 py-1 rounded border border-brand-500/40 text-brand-300 disabled:opacity-50"
            onClick={() => void runAssistClick()}
          >
            Run assist
          </button>
        </div>
        <p className="text-text-muted">
          Manual only. Writes proposed candidates; never approves or publishes.
        </p>
        <pre className="overflow-auto max-h-32 text-[11px]">
          {JSON.stringify(assistReport ?? {}, null, 2)}
        </pre>
      </section>
    </div>
  );
}

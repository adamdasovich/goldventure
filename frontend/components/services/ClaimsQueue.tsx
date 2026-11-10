"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Badge } from "@/components/ui/Badge";
import { servicesAdminAPI, type ServiceClaimRow } from "@/lib/services";

/**
 * The Claims tab on /admin/service-providers: firms claiming their profile
 * or asking for it to be removed (backend core/service_claims.py). A request
 * reaches "Waiting for review" once its work email's link was clicked; the
 * domain match is evidence for the reviewer, not a rule.
 */
const FILTERS: { key: string; label: string }[] = [
  { key: "open", label: "Open" },
  { key: "approved", label: "Approved" },
  { key: "rejected", label: "Rejected" },
  { key: "cancelled", label: "Cancelled" },
];

export default function ClaimsQueue() {
  const [filter, setFilter] = useState("open");
  const [rows, setRows] = useState<ServiceClaimRow[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    (f: string) =>
      servicesAdminAPI
        .claims(f)
        .then((r) => {
          setRows(r.results);
          setCounts(r.counts);
        })
        .catch((e) =>
          setError(e instanceof Error ? e.message : "Could not load"),
        ),
    [],
  );

  useEffect(() => {
    load(filter);
  }, [filter, load]);

  const decide = async (row: ServiceClaimRow, action: "approve" | "reject") => {
    setBusy(row.id);
    setError(null);
    try {
      await servicesAdminAPI.decideClaim(row.id, action, notes[row.id] || "");
      await load(filter);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save");
    } finally {
      setBusy(null);
    }
  };

  const open = (counts.awaiting_email ?? 0) + (counts.pending ?? 0);

  return (
    <section className="mt-6 space-y-4">
      <div className="flex flex-wrap gap-2">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            type="button"
            onClick={() => setFilter(f.key)}
            className={`min-h-9 rounded-full border px-3 text-xs ${
              filter === f.key
                ? "border-gold-500/60 bg-gold-500/15 text-gold-200"
                : "border-slate-700 text-slate-400 hover:border-slate-500"
            }`}
          >
            {f.label}
            {f.key === "open"
              ? ` (${open})`
              : counts[f.key]
                ? ` (${counts[f.key]})`
                : ""}
          </button>
        ))}
      </div>
      {error && <p className="text-sm text-red-400">{error}</p>}
      {rows.length === 0 ? (
        <p className="rounded-xl border border-slate-700/60 p-6 text-sm text-slate-400">
          No requests here.
        </p>
      ) : (
        <ul className="space-y-3">
          {rows.map((r) => (
            <li
              key={r.id}
              className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-4 text-sm"
            >
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={r.intent === "remove" ? "warning" : "info"}>
                  {r.intent_label}
                </Badge>
                <Link
                  href={r.provider.path}
                  target="_blank"
                  className="font-semibold text-slate-100 hover:text-gold-300"
                >
                  {r.provider.name}
                </Link>
                <span className="text-xs text-slate-500">
                  {r.status_label} · {r.created_at.slice(0, 10)}
                </span>
              </div>
              <dl className="mt-2 grid gap-x-6 gap-y-1 text-slate-300 sm:grid-cols-2">
                <div>
                  <dt className="inline text-slate-500">Signed in as </dt>
                  <dd className="inline">
                    {r.user.name} ({r.user.email})
                  </dd>
                </div>
                <div>
                  <dt className="inline text-slate-500">Job title </dt>
                  <dd className="inline">{r.job_title}</dd>
                </div>
                <div>
                  <dt className="inline text-slate-500">Work email </dt>
                  <dd className="inline">
                    {r.work_email}{" "}
                    {r.email_verified_at ? (
                      <span className="text-emerald-400">(link clicked)</span>
                    ) : (
                      <span className="text-amber-400">
                        (link not clicked yet)
                      </span>
                    )}
                  </dd>
                </div>
                <div>
                  <dt className="inline text-slate-500">Firm&apos;s domain </dt>
                  <dd className="inline">
                    {r.provider.domain || "none on record"}{" "}
                    {r.provider.domain &&
                      (r.domain_matches ? (
                        <span className="text-emerald-400">matches</span>
                      ) : (
                        <span className="text-red-400">does not match</span>
                      ))}
                  </dd>
                </div>
              </dl>
              {r.message && (
                <p className="mt-2 rounded bg-slate-800/60 px-3 py-2 text-slate-300">
                  {r.message}
                </p>
              )}
              {r.status === "pending" && (
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <input
                    value={notes[r.id] ?? ""}
                    onChange={(e) =>
                      setNotes((n) => ({ ...n, [r.id]: e.target.value }))
                    }
                    placeholder="Note to the requester (optional, sent on reject)"
                    maxLength={500}
                    className="min-w-0 flex-1 basis-64 rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm text-slate-100 focus:border-gold-500 focus:outline-none"
                  />
                  <button
                    type="button"
                    disabled={busy === r.id}
                    onClick={() => decide(r, "approve")}
                    className="min-h-10 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 text-sm font-semibold text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50"
                  >
                    {r.intent === "remove"
                      ? "Approve: remove the profile"
                      : "Approve the claim"}
                  </button>
                  <button
                    type="button"
                    disabled={busy === r.id}
                    onClick={() => decide(r, "reject")}
                    className="min-h-10 rounded-lg border border-red-500/40 bg-red-500/10 px-4 text-sm font-semibold text-red-300 hover:bg-red-500/20 disabled:opacity-50"
                  >
                    Reject
                  </button>
                </div>
              )}
              {r.review_notes && r.status !== "pending" && (
                <p className="mt-2 text-xs text-slate-500">
                  Note: {r.review_notes}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

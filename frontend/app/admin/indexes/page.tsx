"use client";

import { useCallback, useEffect, useState } from "react";
import { companyHref } from "@/lib/companyUrl";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import {
  changeClass,
  fmtCap,
  fmtLevel,
  indexesAdminAPI,
  type AdminReview,
} from "@/lib/indexes";

const field =
  "rounded-lg border border-slate-600 bg-slate-900 px-2 py-1 text-sm text-slate-100 focus:border-gold-500 focus:outline-none";

/**
 * /admin/indexes: what the next review would do with today's data, the
 * share counts that failed their sanity check, the eligible companies no
 * sub-index can take (with the override that places them), and the state
 * of each index's latest day. Reads /api/admin/indexes/review/.
 */
export default function IndexesAdminPage() {
  const { user } = useAuth();
  const [data, setData] = useState<AdminReview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [picks, setPicks] = useState<Record<number, string>>({});
  const [saving, setSaving] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // The request itself: state is set only in its handlers, so the mount
  // effect can start it without a synchronous update (the page starts in
  // the loading state). load() below adds the spinner for later refreshes.
  const fetchReview = useCallback(
    (recompute = false) =>
      indexesAdminAPI
        .review(recompute)
        .then((d) => setData(d))
        .catch((e) => {
          setError(e instanceof Error ? e.message : "Failed to load");
        })
        .finally(() => setLoading(false)),
    [],
  );

  const load = (recompute = false) => {
    setLoading(true);
    setError(null);
    return fetchReview(recompute);
  };

  const act = async (
    label: string,
    companyId: number,
    fn: () => Promise<unknown>,
  ) => {
    setSaving(companyId);
    setNotice(null);
    try {
      await fn();
      setNotice(label);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Action failed");
    } finally {
      setSaving(null);
    }
  };

  useEffect(() => {
    if (user?.is_superuser) fetchReview();
  }, [user?.is_superuser, fetchReview]);

  const save = async (companyId: number, commodity: string) => {
    setSaving(companyId);
    setNotice(null);
    try {
      await indexesAdminAPI.setOverride(companyId, commodity);
      setNotice(
        commodity
          ? `Override saved: ${commodity}. It applies at the next review.`
          : "Override cleared.",
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed");
    } finally {
      setSaving(null);
    }
  };

  if (!user?.is_superuser) {
    return (
      <div className="p-6 text-slate-400">
        The index review is superuser-only.
      </div>
    );
  }

  return (
    <div className="space-y-8 p-4 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-display text-xl font-semibold text-gold-400">
            JMI Indexes
          </h2>
          <p className="text-sm text-slate-400">
            The next review as today&apos;s data would run it, the share counts
            to check, and the companies no sub-index can take.{" "}
            <Link href="/indexes" className="text-gold-400 hover:underline">
              Public pages
            </Link>
          </p>
        </div>
        <Button variant="secondary" onClick={() => load()} disabled={loading}>
          {loading ? "Loading…" : "Refresh"}
        </Button>
      </div>

      {error && (
        <p className="rounded bg-red-900/40 px-3 py-2 text-sm text-red-300">
          {error}
        </p>
      )}
      {notice && (
        <p className="rounded bg-green-900/30 px-3 py-2 text-sm text-green-300">
          {notice}
        </p>
      )}
      {!data && !error && (
        <p className="text-slate-400">Computing the review (a few seconds)…</p>
      )}

      {data && (
        <>
          {/* Latest day per index */}
          <section>
            <h3 className="mb-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
              Latest day
            </h3>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-slate-400">
                  <tr>
                    <th className="px-2 py-1.5 text-left font-medium">Index</th>
                    <th className="px-2 py-1.5 text-left font-medium">Date</th>
                    <th className="px-2 py-1.5 text-right font-medium">
                      Level
                    </th>
                    <th className="px-2 py-1.5 text-left font-medium">
                      Status
                    </th>
                    <th className="px-2 py-1.5 text-right font-medium">
                      Members
                    </th>
                    <th className="px-2 py-1.5 text-right font-medium">
                      Fresh weight
                    </th>
                    <th className="px-2 py-1.5 text-right font-medium">
                      Carried
                    </th>
                    <th className="px-2 py-1.5 text-left font-medium">
                      Live from
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.definitions.map((d) => {
                    const l = data.latest[d.code];
                    return (
                      <tr key={d.code} className="border-t border-slate-800">
                        <td className="px-2 py-1.5 text-slate-200">{d.code}</td>
                        <td className="px-2 py-1.5 text-slate-400">
                          {l?.date ?? "–"}
                        </td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-slate-200">
                          {l ? fmtLevel(l.level) : "–"}
                        </td>
                        <td className="px-2 py-1.5">
                          <span
                            className={
                              l?.status === "published"
                                ? "text-green-400"
                                : "text-amber-400"
                            }
                          >
                            {l?.status ?? "–"}
                          </span>
                          {l?.note && (
                            <span className="ml-2 text-xs text-slate-500">
                              {l.note}
                            </span>
                          )}
                          {l && l.held.length > 0 && (
                            <span className="ml-2 text-xs text-amber-400">
                              held: {l.held.map((h) => h.name).join(", ")}
                            </span>
                          )}
                        </td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-slate-300">
                          {l?.members ?? "–"}
                        </td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-slate-300">
                          {l ? `${(l.fresh_weight * 100).toFixed(1)}%` : "–"}
                        </td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-slate-300">
                          {l?.carried ?? "–"}
                        </td>
                        <td className="px-2 py-1.5 text-slate-400">
                          {d.live_from ?? "not live"}
                          {!d.is_published && " · unpublished"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>

          {/* Universe */}
          <section className="text-sm text-slate-300">
            <h3 className="mb-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
              Screen as of {data.as_of}
            </h3>
            <p>
              {data.universe} companies in the universe, {data.eligible}{" "}
              eligible.{" "}
              {Object.entries(data.ineligible_by_reason)
                .sort((a, b) => b[1] - a[1])
                .map(([k, v]) => `${v} ${k}`)
                .join(" · ")}
            </p>
          </section>

          {/* Next review */}
          <section>
            <h3 className="mb-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
              {data.proposal_source === "stored"
                ? "Next review, as proposed on the second Friday"
                : "Next review, as today's data would run it"}
            </h3>
            <p className="mb-3 text-xs text-slate-500">
              {data.proposal_source === "stored"
                ? "This is the stored proposal the apply will use (reference-date share counts). "
                : "No stored proposal since the last review; computed from today's data. "}
              <button
                type="button"
                className="text-gold-400 hover:underline"
                onClick={() => load(true)}
                disabled={loading}
              >
                Recompute with today&apos;s data
              </button>
            </p>
            <div className="grid gap-4 lg:grid-cols-2">
              {Object.entries(data.proposal).map(([code, p]) => (
                <div
                  key={code}
                  className="rounded-lg border border-slate-700/60 bg-slate-900/50 p-4 text-sm"
                >
                  <div className="flex items-baseline justify-between">
                    <span className="font-semibold text-slate-100">
                      {p.name}
                    </span>
                    <span className="text-slate-400">
                      {p.members} members · {p.weighting}
                      {p.too_small ? " · TOO SMALL" : ""}
                    </span>
                  </div>
                  {p.adds.length > 0 && (
                    <p className="mt-2 text-green-300">
                      +{" "}
                      {p.adds
                        .map(
                          (a) => `${a.name} (${(a.weight * 100).toFixed(2)}%)`,
                        )
                        .join(", ")}
                    </p>
                  )}
                  {p.drops.length > 0 && (
                    <p className="mt-1 text-red-300">
                      −{" "}
                      {p.drops.map((d) => `${d.name} (${d.reason})`).join(", ")}
                    </p>
                  )}
                  {p.commodity_changes.length > 0 && (
                    <p className="mt-1 text-amber-300">
                      ~{" "}
                      {p.commodity_changes
                        .map(
                          (c) =>
                            `${c.name}: ${c.from || "–"} → ${c.to || "–"} (${c.how})`,
                        )
                        .join(", ")}
                    </p>
                  )}
                  {p.adds.length === 0 &&
                    p.drops.length === 0 &&
                    p.commodity_changes.length === 0 && (
                      <p className="mt-2 text-slate-500">No changes.</p>
                    )}
                </div>
              ))}
            </div>
          </section>

          {/* Frozen names */}
          <section>
            <h3 className="mb-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
              Frozen at a previous close ({data.frozen.length})
            </h3>
            {data.frozen.length === 0 ? (
              <p className="text-sm text-slate-500">None.</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {data.frozen.map((f) => (
                  <li
                    key={`${f.index}-${f.company_id}`}
                    className="flex flex-wrap items-center gap-3 text-slate-300"
                  >
                    <span className="text-slate-500">{f.index}</span>
                    <Link
                      href={companyHref({
                        id: f.company_id,
                        slug: f.company_slug,
                      })}
                      className="text-slate-100 hover:text-gold-400"
                    >
                      {f.name}
                    </Link>
                    <span className="text-slate-500">
                      {f.ticker} · held at ${f.held_price} since{" "}
                      {f.held_since ?? "?"}
                    </span>
                    <Button
                      variant="secondary"
                      disabled={saving === f.company_id}
                      onClick={() =>
                        act(
                          "Price accepted; the name flows from its latest close.",
                          f.company_id,
                          () => indexesAdminAPI.acceptPrice(f.company_id),
                        )
                      }
                    >
                      {saving === f.company_id ? "Saving…" : "Accept the print"}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-2 text-xs text-slate-500">
              A close 5× from the previous one is a consolidation the feed never
              restated, or a different instrument. Restate it with{" "}
              <code>adjust_price_history</code> on the server (the index
              releases the name on its own), or accept the print if the move is
              real.
            </p>
          </section>

          {/* Flagged share counts */}
          <section>
            <h3 className="mb-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
              Share counts that failed the sanity check (
              {data.flagged_share_counts.length})
            </h3>
            {data.flagged_share_counts.length === 0 ? (
              <p className="text-sm text-slate-500">None.</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {data.flagged_share_counts.map((f) => (
                  <li
                    key={f.company_id}
                    className="flex flex-wrap items-center gap-3 text-slate-300"
                  >
                    <Link
                      href={companyHref({
                        id: f.company_id,
                        slug: f.company_slug,
                      })}
                      className="text-slate-100 hover:text-gold-400"
                    >
                      {f.name}
                    </Link>
                    <span className="text-slate-500">
                      {f.exchange}:{f.ticker} ·{" "}
                      {f.shares?.toLocaleString("en-US") ?? "no count"} shares
                      {f.price !== null ? ` at $${f.price}` : ""}
                    </span>
                    <span className="text-amber-300">{f.flags.join("; ")}</span>
                    {f.shares ? (
                      <Button
                        variant="secondary"
                        disabled={saving === f.company_id}
                        onClick={() =>
                          act(
                            "Count accepted; it is the baseline at the next review.",
                            f.company_id,
                            () => indexesAdminAPI.acceptCount(f.company_id),
                          )
                        }
                      >
                        {saving === f.company_id
                          ? "Saving…"
                          : "Accept the count"}
                      </Button>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-2 text-xs text-slate-500">
              The count on file is the exchange&apos;s (refreshed weekly). If it
              is right, accept it: a dated snapshot becomes the baseline and the
              flag clears. If it is wrong, fix it in the Django admin (Company →
              shares outstanding); a consolidation also needs{" "}
              <code>adjust_price_history</code> on the server. The name
              re-enters at the next review.
            </p>
          </section>

          {/* Unassigned */}
          <section>
            <h3 className="mb-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
              Eligible, no sub-index ({data.unassigned.length})
            </h3>
            {data.unassigned.length === 0 ? (
              <p className="text-sm text-slate-500">
                Every eligible company has a commodity.
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-slate-400">
                    <tr>
                      <th className="px-2 py-1.5 text-left font-medium">
                        Company
                      </th>
                      <th className="px-2 py-1.5 text-left font-medium">Why</th>
                      <th className="px-2 py-1.5 text-right font-medium">
                        Market cap
                      </th>
                      <th className="px-2 py-1.5 text-left font-medium">
                        Set commodity
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.unassigned.map((u) => (
                      <tr
                        key={u.company_id}
                        className="border-t border-slate-800"
                      >
                        <td className="px-2 py-1.5">
                          <Link
                            href={companyHref({
                              id: u.company_id,
                              slug: u.company_slug,
                            })}
                            className="text-slate-100 hover:text-gold-400"
                          >
                            {u.name}
                          </Link>{" "}
                          <span className="text-slate-500">{u.ticker}</span>
                        </td>
                        <td className="px-2 py-1.5 text-slate-400">
                          {u.commodity_how === "tie"
                            ? "projects tie at the same stage"
                            : "no commodity on any project"}
                        </td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-slate-300">
                          {u.cap ? fmtCap(u.cap) : "–"}
                        </td>
                        <td className="px-2 py-1.5">
                          <select
                            className={field}
                            value={picks[u.company_id] ?? ""}
                            onChange={(e) =>
                              setPicks((p) => ({
                                ...p,
                                [u.company_id]: e.target.value,
                              }))
                            }
                          >
                            <option value="">choose…</option>
                            {data.commodities.map((c) => (
                              <option key={c} value={c}>
                                {c}
                              </option>
                            ))}
                          </select>
                          <Button
                            variant="secondary"
                            className="ml-2"
                            disabled={
                              !picks[u.company_id] || saving === u.company_id
                            }
                            onClick={() =>
                              save(u.company_id, picks[u.company_id])
                            }
                          >
                            {saving === u.company_id ? "Saving…" : "Save"}
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Overrides */}
          <section>
            <h3 className="mb-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
              Overrides in force ({data.overrides.length})
            </h3>
            {data.overrides.length === 0 ? (
              <p className="text-sm text-slate-500">None.</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {data.overrides.map((o) => (
                  <li
                    key={o.company_id}
                    className="flex items-center gap-3 text-slate-300"
                  >
                    <span className="text-slate-100">{o.name}</span>
                    <span className={changeClass(1)}>{o.index_commodity}</span>
                    {o.disagrees && (
                      <span className="text-xs text-amber-300">
                        flagship {o.flagship} is {o.flagship_commodity}
                      </span>
                    )}
                    <button
                      type="button"
                      className="text-xs text-slate-400 hover:text-red-300"
                      disabled={saving === o.company_id}
                      onClick={() => save(o.company_id, "")}
                    >
                      clear
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  );
}

"use client";

/**
 * The most-active-insiders table. The server page renders the anonymous
 * version (indexable: names, companies, counts); this re-fetches with the
 * signed-in token so entitled users get the dollar columns.
 */

import Link from "next/link";
import { useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import InsiderUnlockBanner from "@/components/insiders/InsiderUnlockBanner";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import { displayInsiderName } from "@/lib/insiderIndexing";
import {
  fetchInsiderJson,
  formatDate,
  formatMoney,
  type InsiderPeopleIndex,
} from "@/lib/insiders";

export default function InsiderPeopleClient({
  initial,
}: {
  initial: InsiderPeopleIndex | null;
}) {
  const { accessToken, isLoading: authLoading } = useAuth();
  const [data, setData] = useState<InsiderPeopleIndex | null>(initial);

  useEffect(() => {
    if (authLoading || !accessToken) return;
    const controller = new AbortController();
    fetchInsiderJson<InsiderPeopleIndex>(
      "/insiders/people/?days=90&limit=100",
      controller.signal,
    )
      .then((d) => {
        if (!controller.signal.aborted) setData(d);
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [accessToken, authLoading]);

  const people = data?.people ?? [];
  const locked = Boolean(data?.is_locked);

  return (
    <>
      {locked && (
        <InsiderUnlockBanner
          heading={`Dollar figures for ${data?.locked_count ?? 0} more insiders`}
          body="What each insider bought and sold in dollars, across every company they file at."
        />
      )}
      {people.length === 0 ? (
        <p className="text-slate-400">
          No open-market insider buying in the last 90 days.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-700">
          <table className="min-w-full text-sm">
            <thead className="bg-slate-800/70 text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="px-3 py-2 text-left">Insider</th>
                <th className="px-3 py-2 text-right">Companies</th>
                <th className="px-3 py-2 text-right">Buys</th>
                <th className="px-3 py-2 text-right">Bought</th>
                <th className="px-3 py-2 text-right">Sells</th>
                <th className="px-3 py-2 text-right">Net</th>
                <th className="px-3 py-2 text-right">Last filing</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {people.map((p, i) => (
                <tr key={p.insider_number ?? i}>
                  <td className="px-3 py-2">
                    {p.insider_number ? (
                      <Link
                        href={`/insiders/people/${encodeURIComponent(p.insider_number)}`}
                        className="text-slate-100 hover:text-gold-300 font-medium"
                      >
                        {p.name}
                      </Link>
                    ) : (
                      <span className="text-slate-200">{p.name}</span>
                    )}
                    {/* Under the name rather than in a column of its own,
                        so the table is no wider on a phone. */}
                    <div className="mt-1">
                      <AskSocratesLink
                        question={`What else has ${displayInsiderName(p.name)} bought or sold, and in which companies?`}
                        via="insider_row"
                      />
                    </div>
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-slate-300">
                    {p.companies ?? "—"}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-emerald-300">
                    {p.buy_count ?? "—"}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-slate-200">
                    {p.buy_value != null ? formatMoney(p.buy_value) : "•••"}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-rose-300">
                    {p.sell_count ?? "—"}
                  </td>
                  <td
                    className={`px-3 py-2 text-right font-mono ${
                      p.net_value == null
                        ? "text-slate-500"
                        : p.net_value >= 0
                          ? "text-emerald-300"
                          : "text-rose-300"
                    }`}
                  >
                    {p.net_value != null ? formatMoney(p.net_value) : "•••"}
                  </td>
                  <td className="px-3 py-2 text-right text-slate-400 whitespace-nowrap">
                    {formatDate(p.last_date)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-xs text-slate-500 mt-4">
        Open-market trades of equity shares only, Canadian dollars. Source: SEDI
        filings as published by TMX Money.
      </p>
    </>
  );
}

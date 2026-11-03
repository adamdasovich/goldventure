"use client";

/**
 * One insider across every company they filed at. The server page renders
 * the anonymous version (indexable: name, companies, counts); this
 * component re-fetches with the signed-in token so entitled users get the
 * dollar figures and the full filing list. Free during the beta.
 */

import Link from "next/link";
import { useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import InsiderUnlockBanner from "@/components/insiders/InsiderUnlockBanner";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import { companyHref } from "@/lib/companyUrl";
import { displayInsiderName } from "@/lib/insiderIndexing";
import { exchangeLabel } from "@/lib/companySeo";
import {
  fetchInsiderJson,
  formatDate,
  formatMoney,
  formatPrice,
  formatUnits,
  num,
  shortRelationship,
  type InsiderPerson,
} from "@/lib/insiders";

export default function InsiderPersonClient({
  initial,
}: {
  initial: InsiderPerson;
}) {
  const { accessToken, isLoading: authLoading } = useAuth();
  const [data, setData] = useState<InsiderPerson>(initial);

  useEffect(() => {
    if (authLoading || !accessToken) return;
    const controller = new AbortController();
    fetchInsiderJson<InsiderPerson>(
      `/insiders/people/${encodeURIComponent(initial.insider_number)}/?limit=300`,
      controller.signal,
    )
      .then((d) => {
        if (!controller.signal.aborted) setData(d);
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [accessToken, authLoading, initial.insider_number]);

  const locked = Boolean(data.is_locked) || data.totals.net_value == null;
  const t = data.totals;

  return (
    <div className="max-w-6xl mx-auto px-4 py-10">
      <nav className="text-xs text-slate-500 mb-3">
        <Link href="/insiders" className="hover:text-gold-300">
          Insider activity
        </Link>
        <span className="mx-1">/</span>
        <Link href="/insiders/people" className="hover:text-gold-300">
          People
        </Link>
      </nav>
      <h1 className="text-4xl font-bold text-gold-400 mb-1">{data.name}</h1>
      <p className="text-slate-400 mb-3">
        SEDI insider {data.insider_number}
        {data.other_names.length > 0 && (
          <> · also filed as {data.other_names.join(", ")}</>
        )}
        {t.first_date && (
          <>
            {" "}
            · filings from {formatDate(t.first_date)} to{" "}
            {formatDate(t.last_date)}
          </>
        )}
      </p>
      <div className="mb-6">
        <AskSocratesLink
          question={`What else has ${displayInsiderName(data.name)} bought or sold, and in which companies?`}
          via="insider_person"
        >
          Ask Socrates about this insider&apos;s trades
        </AskSocratesLink>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-6">
        <Tile
          label="Companies"
          main={`${t.companies}`}
          sub="insider at"
          tone="text-slate-100"
        />
        <Tile
          label="Open-market buys"
          main={`${t.buy_count}`}
          sub={t.buy_value != null ? formatMoney(t.buy_value) : "value locked"}
          tone="text-emerald-300"
        />
        <Tile
          label="Open-market sells"
          main={`${t.sell_count}`}
          sub={
            t.sell_value != null ? formatMoney(t.sell_value) : "value locked"
          }
          tone="text-rose-300"
        />
        <Tile
          label="Net"
          main={t.net_value != null ? formatMoney(t.net_value) : "•••"}
          sub={`${t.filings} filings on record`}
          tone={
            t.net_value == null
              ? "text-slate-500"
              : (num(t.net_value) ?? 0) >= 0
                ? "text-emerald-300"
                : "text-rose-300"
          }
        />
      </div>

      {locked && (
        <InsiderUnlockBanner
          heading="Dollar values and the full filing history"
          body="See what this insider paid, how their holdings changed, and every filing across every company."
        />
      )}

      <section className="mb-8">
        <h2 className="text-xl font-semibold text-slate-100 mb-3">Companies</h2>
        <div className="overflow-x-auto rounded-lg border border-slate-700">
          <table className="min-w-full text-sm">
            <thead className="bg-slate-800/70 text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="px-3 py-2 text-left">Company</th>
                <th className="px-3 py-2 text-left">Role</th>
                <th className="px-3 py-2 text-right">Filings</th>
                <th className="px-3 py-2 text-right">Buys</th>
                <th className="px-3 py-2 text-right">Sells</th>
                <th className="px-3 py-2 text-right">Placements</th>
                <th className="px-3 py-2 text-right">Net</th>
                <th className="px-3 py-2 text-right">Last filing</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {data.companies.map((c) => (
                <tr key={c.company_id}>
                  <td className="px-3 py-2">
                    <Link
                      href={`${companyHref({ id: c.company_id, slug: c.company_slug, name: c.company_name })}?tab=insiders`}
                      className="text-slate-100 hover:text-gold-300 font-medium"
                    >
                      {c.company_name}
                    </Link>
                    {c.ticker_symbol && (
                      <span className="ml-2 text-xs text-slate-500">
                        {c.ticker_symbol}
                      </span>
                    )}
                    {c.exchange && (
                      <span className="ml-2 text-xs text-slate-600">
                        {exchangeLabel(c.exchange)}
                      </span>
                    )}
                    {!c.listed && (
                      <span className="ml-2 text-[10px] uppercase text-slate-600">
                        delisted
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-slate-300">
                    {shortRelationship(c.relationship)}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-slate-300">
                    {c.filings}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-emerald-300">
                    {c.buy_count}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-rose-300">
                    {c.sell_count}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-gold-300">
                    {c.placement_count}
                  </td>
                  <td
                    className={`px-3 py-2 text-right font-mono ${c.net_value == null ? "text-slate-500" : (num(c.net_value) ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}`}
                  >
                    {c.net_value == null ? "•••" : formatMoney(c.net_value)}
                  </td>
                  <td className="px-3 py-2 text-right text-slate-400 whitespace-nowrap">
                    {formatDate(c.last_date)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <h2 className="text-xl font-semibold text-slate-100 mb-3">Filings</h2>
        <div className="overflow-x-auto rounded-lg border border-slate-700">
          <table className="min-w-full text-sm">
            <thead className="bg-slate-800/70 text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="px-3 py-2 text-left">Trade date</th>
                <th className="px-3 py-2 text-left">Company</th>
                <th className="px-3 py-2 text-left">Transaction</th>
                <th className="px-3 py-2 text-left">Security</th>
                <th className="px-3 py-2 text-right">Units</th>
                <th className="px-3 py-2 text-right">Price</th>
                <th className="px-3 py-2 text-right">Value</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {data.filings.map((f, i) =>
                f.is_locked ? (
                  <tr key={f.id ?? i} className="opacity-70">
                    <td className="px-3 py-2 text-slate-500">•••• •• ••</td>
                    <td className="px-3 py-2">
                      <div className="h-3 w-28 rounded bg-slate-700/70" />
                    </td>
                    <td className="px-3 py-2">
                      <div className="h-4 w-20 rounded bg-slate-700/70" />
                    </td>
                    <td className="px-3 py-2">
                      <div className="h-3 w-24 rounded bg-slate-700/70" />
                    </td>
                    <td className="px-3 py-2 text-right text-slate-500">•••</td>
                    <td className="px-3 py-2 text-right text-slate-500">•••</td>
                    <td className="px-3 py-2 text-right text-slate-500">•••</td>
                  </tr>
                ) : (
                  <tr
                    key={f.id}
                    className={
                      f.category === "open_market" ? "bg-slate-800/20" : ""
                    }
                  >
                    <td className="px-3 py-2 whitespace-nowrap text-slate-300">
                      {formatDate(f.transaction_date)}
                    </td>
                    <td className="px-3 py-2 text-slate-200">
                      {f.company_name}
                      {f.ticker_symbol && (
                        <span className="ml-1 text-xs text-slate-500">
                          {f.ticker_symbol}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <span
                        className={`inline-block rounded px-1.5 py-0.5 text-xs ${f.category === "open_market" ? "bg-gold-500/15 text-gold-300" : "bg-slate-700/60 text-slate-300"}`}
                      >
                        {f.category_label || f.transaction_type}
                      </span>
                      {f.category === "open_market" && (
                        <span
                          className={`ml-2 text-xs font-medium ${(num(f.amount) ?? 0) > 0 ? "text-emerald-300" : "text-rose-300"}`}
                        >
                          {(num(f.amount) ?? 0) > 0 ? "Buy" : "Sell"}
                        </span>
                      )}
                    </td>
                    <td
                      className="px-3 py-2 text-slate-300 max-w-[14rem] truncate"
                      title={f.security_designation || ""}
                    >
                      {f.security_designation}
                    </td>
                    <td
                      className={`px-3 py-2 text-right whitespace-nowrap font-mono ${(num(f.amount) ?? 0) > 0 ? "text-emerald-300" : (num(f.amount) ?? 0) < 0 ? "text-rose-300" : "text-slate-300"}`}
                    >
                      {formatUnits(f.amount, true)}
                    </td>
                    <td className="px-3 py-2 text-right whitespace-nowrap font-mono text-slate-300">
                      {formatPrice(f.unit_price, f.price_currency)}
                    </td>
                    <td className="px-3 py-2 text-right whitespace-nowrap font-mono text-slate-200">
                      {formatMoney(f.market_value, undefined, false)}
                    </td>
                  </tr>
                ),
              )}
            </tbody>
          </table>
        </div>
        <p className="text-xs text-slate-500 mt-3">
          {data.total_filings.toLocaleString()} filing
          {data.total_filings === 1 ? "" : "s"} on record. Source: SEDI filings
          as published by TMX Money; official record at{" "}
          <a
            href={data.source.url}
            target="_blank"
            rel="noopener noreferrer"
            className="text-gold-400 hover:underline"
          >
            sedi.ca
          </a>
          . SEDI identifies insiders by number, so a page follows the person
          through name changes.
        </p>
      </section>
    </div>
  );
}

function Tile({
  label,
  main,
  sub,
  tone,
}: {
  label: string;
  main: string;
  sub: string;
  tone: string;
}) {
  return (
    <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-4">
      <div className="text-xs uppercase tracking-wide text-slate-500">
        {label}
      </div>
      <div className={`text-2xl font-semibold ${tone}`}>{main}</div>
      <div className="text-xs text-slate-500">{sub}</div>
    </div>
  );
}

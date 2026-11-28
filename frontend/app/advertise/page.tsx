import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";

const BASE = "https://juniorminingintelligence.com";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";
const CONTACT = "info@juniorminingintelligence.com";

// A minute, so a rate change on /admin/advertise shows at once (the API
// is cached an hour and the save clears it).
export const revalidate = 60;

// Published 2026-11-10: in the sitemap and the homepage footer.
export const metadata: Metadata = {
  title: { absolute: "Advertise on Junior Mining Intelligence" },
  description:
    "Flat-fee placements on Junior Mining Intelligence, sold directly and labelled as paid, with the audience measured each month.",
  alternates: { canonical: `${BASE}/advertise` },
};

interface Totals {
  sessions?: number;
  engagedSessions?: number;
  screenPageViews?: number;
  activeUsers?: number;
}

interface Audience {
  period_start: string;
  period_end: string;
  excluded_countries: string[];
  // Since the snapshot of December 2026; absent on older ones.
  excluded_screens?: { resolution: string; os: string }[];
  ga4: {
    totals?: Totals;
    by_month?: ({ month: string } & Totals)[];
    countries?: { country: string; engaged_sessions: number }[];
    core_shack_impressions?: number;
    error?: string;
  };
  platform: {
    accounts: number;
    accounts_joined: number;
    account_types: { type: string; n: number }[];
    weekly_snapshot_recipients: number;
    socrates_answers: number;
    companies_covered: number;
    releases_12m: number;
    service_firms: number;
  };
}

interface Rates {
  currency: string;
  core_shack: { term: string; buys: string; founding: number; list: number }[];
  make_good_impressions: number;
  list_rate_engaged_sessions: number;
  directory_founding?: number;
  company_plan_weeks?: number;
  company_plan_annual?: number;
}

async function getAdvertise(): Promise<{
  rates: Rates;
  audience: Audience | null;
} | null> {
  try {
    const res = await fetch(`${API_BASE_URL}/advertise/`, {
      next: { revalidate: 60 },
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

const n = (v: number | undefined) => (v ?? 0).toLocaleString("en-CA");

function monthLabel(iso: string) {
  const [y, m] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString("en-CA", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

function shortMonth(yyyymm: string) {
  const y = Number(yyyymm.slice(0, 4));
  const m = Number(yyyymm.slice(4, 6));
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString("en-CA", {
    month: "short",
    timeZone: "UTC",
  });
}

function Tile({
  label,
  value,
  note,
}: {
  label: string;
  value: string;
  note?: string;
}) {
  return (
    <div className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-4">
      <p className="text-xs uppercase tracking-wide text-slate-400">{label}</p>
      <p className="mt-1 font-display text-2xl font-semibold text-slate-100 tabular-nums">
        {value}
      </p>
      {note && <p className="mt-0.5 text-xs text-slate-500">{note}</p>}
    </div>
  );
}

/**
 * /advertise: the media kit. The audience is the monthly snapshot
 * (backend core/advertising.py), measured the same way every month; the
 * rate card is the backend's, so the page cannot quote a price the admin
 * would not honour.
 */
export default async function AdvertisePage() {
  const data = await getAdvertise();
  const rates = data?.rates;
  const a = data?.audience ?? null;
  const t = a?.ga4.totals ?? {};
  const countries = a?.ga4.countries ?? [];
  const countryTotal = countries.reduce((s, c) => s + c.engaged_sessions, 0);
  const engagedAll = t.engagedSessions ?? 0;

  return (
    <div className="min-h-screen">
      <SiteHeader />
      <main className="mx-auto max-w-5xl px-4 py-8 sm:px-6 lg:px-8">
        <header className="mb-8">
          <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
            Media kit{a ? ` · ${monthLabel(a.period_start)}` : ""}
          </p>
          <h1 className="mt-1 font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
            Advertise on Junior Mining Intelligence
          </h1>
          <p className="mt-3 max-w-2xl text-slate-300">
            Flat-fee placements, sold directly, shown beside the platform&apos;s
            own data on the company. No ad network, no advertising cookies, and
            every placement says it is paid.
          </p>
        </header>

        <section>
          <h2 className="font-display text-xl font-semibold text-slate-100">
            The audience{a ? `, ${monthLabel(a.period_start)}` : ""}
          </h2>
          {!a ? (
            <p className="mt-2 text-sm text-slate-400">
              Last month&apos;s figures are being prepared. Write to{" "}
              <a href={`mailto:${CONTACT}`} className="text-gold-300 underline">
                {CONTACT}
              </a>{" "}
              for them.
            </p>
          ) : (
            <>
              <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-4">
                <Tile label="Sessions" value={n(t.sessions)} />
                <Tile
                  label="Engaged sessions"
                  value={n(t.engagedSessions)}
                  note="Over 10 s, two pages, or a key event"
                />
                <Tile label="Page views" value={n(t.screenPageViews)} />
                <Tile label="Readers" value={n(t.activeUsers)} />
                <Tile
                  label="Registered accounts"
                  value={n(a.platform.accounts)}
                  note={`${n(a.platform.accounts_joined)} joined that month`}
                />
                <Tile
                  label="Weekly Snapshot recipients"
                  value={n(a.platform.weekly_snapshot_recipients)}
                  note="The Friday email"
                />
                <Tile
                  label="Ask Socrates answers"
                  value={n(a.platform.socrates_answers)}
                />
                <Tile
                  label="Companies covered"
                  value={n(a.platform.companies_covered)}
                  note={`${n(a.platform.releases_12m)} releases in 12 months`}
                />
              </div>
              {(a.ga4.by_month ?? []).length > 1 && (
                <p className="mt-3 text-sm text-slate-400">
                  Engaged sessions by month:{" "}
                  {(a.ga4.by_month ?? [])
                    .map(
                      (m) => `${shortMonth(m.month)} ${n(m.engagedSessions)}`,
                    )
                    .join(" · ")}
                </p>
              )}
              <p className="mt-2 max-w-3xl text-xs text-slate-500">
                Google Analytics for {monthLabel(a.period_start)}, with traffic
                from {a.excluded_countries.join(" and ")} left out: crawler
                farms there have inflated this site&apos;s numbers before.
                {(a.excluded_screens ?? []).length > 0 &&
                  ` So are sessions on a ${(a.excluded_screens ?? [])
                    .map((s) => `${s.resolution} ${s.os}`)
                    .join(
                      " or ",
                    )} screen, a crawler that leaves after one page.`}
                Accounts, email recipients and answers are counted in our own
                database. The figures are frozen on the first of each month.
              </p>

              <div className="mt-6 grid gap-6 md:grid-cols-2">
                <div className="rounded-2xl border border-slate-700/60 bg-slate-900/60 p-5">
                  <h3 className="font-display text-base font-semibold text-gold-400">
                    Who has an account
                  </h3>
                  <ul className="mt-2 space-y-1 text-sm text-slate-300">
                    {a.platform.account_types.map((r) => (
                      <li key={r.type} className="flex justify-between">
                        <span>{r.type}</span>
                        <span className="tabular-nums text-slate-400">
                          {n(r.n)}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
                <div className="rounded-2xl border border-slate-700/60 bg-slate-900/60 p-5">
                  <h3 className="font-display text-base font-semibold text-gold-400">
                    Where they read from
                  </h3>
                  <ul className="mt-2 space-y-1 text-sm text-slate-300">
                    {countries.slice(0, 6).map((c) => (
                      <li key={c.country} className="flex justify-between">
                        <span>{c.country}</span>
                        <span className="tabular-nums text-slate-400">
                          {engagedAll
                            ? `${Math.round((c.engaged_sessions / engagedAll) * 100)}%`
                            : n(c.engaged_sessions)}
                        </span>
                      </li>
                    ))}
                  </ul>
                  {countryTotal > 0 && (
                    <p className="mt-2 text-xs text-slate-500">
                      Share of engaged sessions.
                    </p>
                  )}
                </div>
              </div>
            </>
          )}
        </section>

        <section className="mt-10">
          <h2 className="font-display text-xl font-semibold text-slate-100">
            The Core Shack
          </h2>
          <p className="mt-2 max-w-3xl text-slate-300">
            One company a week on the homepage, above the fold, with a headline,
            a pitch line, a link of its choosing and a project photo, beside the
            platform&apos;s own figures for it: price, last financing, insider
            filings, latest release. The week stays in the{" "}
            <Link href="/core-shack" className="text-gold-300 underline">
              Core Shack record
            </Link>{" "}
            for good.
          </p>
          {rates && (
            <>
              <div className="mt-4 overflow-x-auto rounded-xl border border-slate-700/60">
                <table className="w-full text-left text-sm">
                  <thead className="bg-slate-900/80 text-xs uppercase tracking-wide text-slate-400">
                    <tr>
                      <th className="px-4 py-2">Term</th>
                      <th className="px-4 py-2">What it buys</th>
                      <th className="px-4 py-2 text-right">Founding rate</th>
                      <th className="px-4 py-2 text-right">List rate</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rates.core_shack.map((r) => (
                      <tr key={r.term} className="border-t border-slate-800">
                        <td className="px-4 py-2 font-medium text-slate-100">
                          {r.term}
                        </td>
                        <td className="px-4 py-2 text-slate-300">{r.buys}</td>
                        <td className="px-4 py-2 text-right tabular-nums text-gold-300">
                          C${n(r.founding)}
                        </td>
                        <td className="px-4 py-2 text-right tabular-nums text-slate-400">
                          C${n(r.list)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <ul className="mt-3 space-y-1 text-sm text-slate-400">
                <li>
                  Founding rates go to the first buyers. List rates apply once
                  the site passes {n(rates.list_rate_engaged_sessions)} engaged
                  sessions a month for two months in a row.
                </li>
                <li>
                  A week that shows fewer than {n(rates.make_good_impressions)}{" "}
                  impressions of the card, measured in Google Analytics, is
                  followed by a second week free.
                </li>
                {rates.company_plan_weeks && rates.company_plan_annual ? (
                  <li>
                    The annual{" "}
                    <Link href="/pricing" className="text-gold-300 underline">
                      company plan
                    </Link>{" "}
                    (C${n(rates.company_plan_annual)} a year) includes{" "}
                    {rates.company_plan_weeks === 2
                      ? "two weeks"
                      : `${rates.company_plan_weeks} weeks`}{" "}
                    a year.
                  </li>
                ) : null}
                <li>Prices in Canadian dollars, before tax.</li>
              </ul>
            </>
          )}
        </section>

        <section className="mt-10">
          <h2 className="font-display text-xl font-semibold text-slate-100">
            Service companies and dealers
          </h2>
          <p className="mt-2 max-w-3xl text-slate-300">
            A directory of assay labs, drillers, geophysical contractors,
            consultants and investment dealers is being built from the releases
            that name them
            {a?.platform.service_firms
              ? `: ${n(a.platform.service_firms)} firms so far`
              : ""}
            . Listings and page sponsorships open when its pages go live, with
            founding listings from C${n(rates?.directory_founding ?? 300)} a
            year. Write to be on the first list.
          </p>
        </section>

        <section className="mt-10 rounded-2xl border border-slate-700/60 bg-slate-900/60 p-5">
          <h2 className="font-display text-lg font-semibold text-gold-400">
            The rules
          </h2>
          <ul className="mt-2 list-disc space-y-1.5 pl-5 text-sm text-slate-300">
            <li>
              Every placement is labelled as paid, where it cannot be missed.
            </li>
            <li>
              Promotional language is refused: no price targets, no
              &ldquo;undervalued&rdquo;, no claims of returns (CSA Staff Notice
              51-356).
            </li>
            <li>
              A sponsor never changes the platform&apos;s data, or the order it
              is shown in.
            </li>
            <li>
              Ask Socrates is never paid for a mention, and it does not
              recommend.
            </li>
            <li>
              Dealers pay flat fees only: no fee per account opened or trade
              made.
            </li>
          </ul>
        </section>

        <footer className="mt-10">
          <a
            href={`mailto:${CONTACT}?subject=Advertising`}
            className="inline-flex min-h-11 items-center rounded-lg border border-gold-500/40 bg-gold-500/10 px-5 py-2.5 text-sm font-semibold text-gold-300 transition-colors hover:bg-gold-500/20"
          >
            Ask about a placement →
          </a>
          <p className="mt-2 text-xs text-slate-500">{CONTACT}</p>
        </footer>
      </main>
    </div>
  );
}

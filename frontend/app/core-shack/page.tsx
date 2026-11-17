import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import CoreShackCard from "@/components/core-shack/CoreShackCard";
import {
  fmtDate,
  isCard,
  type CoreShackArchiveRow,
  type CoreShackCard as CoreShackCardData,
} from "@/lib/coreShack";

const BASE = "https://juniorminingintelligence.com";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const revalidate = 600;

export const metadata: Metadata = {
  title: {
    absolute: "The Core Shack: One Junior Miner a Week, Beside Its Own Filings",
  },
  description:
    "The Core Shack is Junior Mining Intelligence's paid featured-company placement: one issuer a week, labelled as paid, shown beside the platform's own data on its price, financings, insider filings and releases.",
  alternates: { canonical: `${BASE}/core-shack` },
  openGraph: {
    title: "The Core Shack - Junior Mining Intelligence",
    description:
      "One junior miner a week, labelled as paid, beside the platform's own rows for it. The rocks are theirs; the numbers are ours.",
    url: `${BASE}/core-shack`,
    type: "website",
  },
};

async function getJson<T>(path: string): Promise<T | null> {
  try {
    const res = await fetch(`${API_BASE_URL}${path}`, {
      next: { revalidate: 600 },
    });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

/**
 * The shack's own page: today's card, the record of past weeks, and what
 * the placement is (and is not). The archive is what keeps the slot honest:
 * every buyer stands in a row with every other, beside the same data.
 */
export default async function CoreShackPage() {
  const [current, archive] = await Promise.all([
    getJson<CoreShackCardData | Record<string, never>>("/core-shack/current/"),
    getJson<{ results: CoreShackArchiveRow[] }>("/core-shack/archive/"),
  ]);
  const card = isCard(current) ? current : null;
  const past = archive?.results ?? [];

  return (
    <div className="min-h-screen">
      <SiteHeader />
      <main className="mx-auto max-w-5xl px-4 py-8 sm:px-6 lg:px-8">
        <header className="mb-6">
          <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
            Paid placement · one company a week
          </p>
          <h1 className="mt-1 font-display text-3xl font-semibold italic tracking-tight text-gold-400 sm:text-4xl">
            The Core Shack
          </h1>
          <p className="mt-3 max-w-2xl text-slate-300">
            At PDAC, the core shack is where juniors lay their drill core on the
            table for anyone to pick up. This is ours. One company a week pays
            for the shelf; the figures beside it are the platform&apos;s own,
            and the company cannot take them down.
          </p>
        </header>

        {card ? (
          <CoreShackCard card={card} surface="page" />
        ) : (
          <div className="rounded-2xl border border-dashed border-gold-500/30 px-6 py-10 text-center text-slate-400">
            The shack is empty this week. The shelf is{" "}
            <a
              href="mailto:info@juniorminingintelligence.com?subject=The%20Core%20Shack"
              className="text-gold-300 underline underline-offset-2"
            >
              available
            </a>
            .
          </div>
        )}

        <section className="mt-10 grid gap-6 md:grid-cols-2">
          <div className="rounded-2xl border border-slate-700/60 bg-slate-900/60 p-5">
            <h2 className="font-display text-lg font-semibold text-gold-400">
              What the company gets
            </h2>
            <ul className="mt-2 space-y-1.5 text-sm text-slate-300">
              <li>
                Above the fold on the homepage for seven days, Monday to Sunday.
              </li>
              <li>
                A headline, a pitch line, a link of its choosing and a project
                photo.
              </li>
              <li>
                A one-click &ldquo;Ask Socrates&rdquo; that answers from its own
                filings.
              </li>
              <li>A permanent place in the record below.</li>
            </ul>
          </div>
          <div className="rounded-2xl border border-slate-700/60 bg-slate-900/60 p-5">
            <h2 className="font-display text-lg font-semibold text-gold-400">
              What the reader gets
            </h2>
            <ul className="mt-2 space-y-1.5 text-sm text-slate-300">
              <li>
                A label that says paid, in gold, where it cannot be missed.
              </li>
              <li>
                The last financing, insider filings, latest release and flagship
                stage, from the platform&apos;s tables.
              </li>
              <li>No recommendation. Socrates cites; he does not recommend.</li>
              <li>
                Promotional language is refused at the door: no price targets,
                no &ldquo;undervalued&rdquo;.
              </li>
            </ul>
          </div>
        </section>

        <section className="mt-10">
          <h2 className="font-display text-lg font-semibold text-gold-400">
            Previously in the Core Shack
          </h2>
          {past.length === 0 ? (
            <p className="mt-2 text-sm text-slate-500">No past weeks yet.</p>
          ) : (
            <ul className="mt-3 divide-y divide-slate-800 rounded-xl border border-slate-800">
              {past.map((row) => (
                <li key={row.id}>
                  <Link
                    href={row.company.url}
                    className="flex items-center gap-3 px-4 py-3 transition-colors hover:bg-slate-800/60"
                  >
                    {row.company.logo ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={row.company.logo}
                        alt=""
                        className="h-8 w-8 shrink-0 rounded bg-white/90 object-contain p-0.5"
                        loading="lazy"
                      />
                    ) : (
                      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded bg-slate-800 text-sm font-bold text-gold-400">
                        {row.company.name.charAt(0)}
                      </span>
                    )}
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-medium text-slate-100">
                        {row.company.name}
                        {row.company.ticker ? (
                          <span className="ml-2 font-mono text-xs text-slate-500">
                            {row.company.ticker}
                          </span>
                        ) : null}
                      </span>
                      <span className="block truncate text-xs text-slate-500">
                        {row.headline}
                      </span>
                    </span>
                    <span className="shrink-0 text-xs text-slate-500">
                      {fmtDate(row.start_date)} – {fmtDate(row.end_date)}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>

        <footer className="mt-10 rounded-2xl border border-gold-500/30 bg-slate-800/40 p-5 text-center">
          <p className="text-sm text-slate-300">
            Want your company in the shack? One week, one issuer, paid,
            labelled.
          </p>
          <a
            href="mailto:info@juniorminingintelligence.com?subject=The%20Core%20Shack"
            className="mt-3 inline-flex min-h-11 items-center rounded-lg border border-gold-500/40 bg-gold-500/10 px-5 py-2.5 text-sm font-semibold text-gold-300 transition-colors hover:bg-gold-500/20"
          >
            Ask about a week →
          </a>
        </footer>
      </main>
    </div>
  );
}

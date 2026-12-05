import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import PhraseEntry from "@/components/phrase/PhraseEntry";
import PhraseMethod from "@/components/phrase/PhraseMethod";
import { fetchPhraseList, fmtWeek } from "@/lib/phraseWeek";

const BASE = "https://juniorminingintelligence.com";

export const revalidate = 60;

const DESCRIPTION =
  "Phrase of the Week: one practice found in junior mining news releases, counted. Every figure is a saved query that links to the rows behind it; the example is fictional.";

export const metadata: Metadata = {
  title: {
    absolute: "Phrase of the Week: Junior Mining Release Language, Counted",
  },
  description: DESCRIPTION,
  alternates: { canonical: `${BASE}/phrase-of-the-week` },
  openGraph: {
    title: "Phrase of the Week - Junior Mining Intelligence",
    description: DESCRIPTION,
    url: `${BASE}/phrase-of-the-week`,
    type: "website",
  },
};

export default async function PhraseWeekIndexPage() {
  const data = await fetchPhraseList();
  const latest = data?.latest ?? null;
  const past = (data?.results ?? []).filter(
    (r) => r.week_ending !== latest?.week_ending,
  );

  return (
    <div className="min-h-screen">
      <SiteHeader />
      <main className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
        <header className="mb-6">
          <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
            Fridays, with the Weekly Snapshot
          </p>
          <h1 className="mt-1 font-display text-3xl font-semibold italic tracking-tight text-gold-400 sm:text-4xl">
            Phrase of the Week
          </h1>
          <p className="mt-3 text-slate-300">
            One practice from the week&apos;s news releases, and what the record
            shows about it. Every figure opens the rows it was counted from.
          </p>
        </header>

        {latest ? (
          <>
            <p className="mb-2 font-mono text-[11px] uppercase tracking-widest text-slate-400">
              Week ending {fmtWeek(latest.week_ending)}
            </p>
            <PhraseEntry
              entry={latest}
              rowsHref={(k) =>
                `/phrase-of-the-week/${latest.week_ending}#rows-${k}`
              }
            />
            <p className="mt-2 text-sm">
              <Link
                href={`/phrase-of-the-week/${latest.week_ending}`}
                className="text-gold-300 underline underline-offset-2 hover:text-gold-200"
              >
                The rows behind each figure
              </Link>
            </p>
          </>
        ) : (
          <div className="rounded-2xl border border-dashed border-gold-500/30 px-6 py-10 text-center text-slate-400">
            No entry is published yet.
          </div>
        )}

        {past.length > 0 && (
          <section className="mt-10">
            <h2 className="font-display text-lg font-semibold text-gold-400">
              Earlier weeks
            </h2>
            <ul className="mt-3 divide-y divide-slate-800 rounded-2xl border border-slate-700/60 bg-slate-900/60">
              {past.map((r) => (
                <li key={r.week_ending}>
                  <Link
                    href={`/phrase-of-the-week/${r.week_ending}`}
                    className="flex min-h-11 flex-wrap items-baseline justify-between gap-2 px-4 py-2 text-sm hover:bg-slate-800/60"
                  >
                    <span className="text-slate-200">{r.title}</span>
                    <span className="font-mono text-xs text-slate-500">
                      {fmtWeek(r.week_ending)}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        )}

        <PhraseMethod />
      </main>
    </div>
  );
}

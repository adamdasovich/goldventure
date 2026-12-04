import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import SiteHeader from "@/components/SiteHeader";
import CardShareRow from "@/components/indexes/CardShareRow";
import EmbedSnippet from "@/components/indexes/EmbedSnippet";
import { INDEX_CODES } from "@/lib/indexes";
import {
  fmtDayIso,
  fmtSigned,
  movedCaption,
  movedPageUrl,
  movedPeriod,
  movedSnippet,
  type MovedCard,
} from "@/lib/indexEmbed";

/**
 * /indexes/<code>/moved: the "What moved the JMI" card on a page of its own
 * (2026-12-04, the Socrates Personality Layer doc, section 4). The page is
 * the address a share carries: its share picture is the card
 * (/embed/moved/<code>), so a link posted to X, the Monday post's among
 * them, shows the three members and the note, and the picture comes with a
 * link back. Every figure is also here as text, for a screen reader and for
 * anyone quoting it. Figures only: nothing says why a member moved.
 *
 * noindex and out of the sitemap: the same figures are on /indexes/<code>
 * ("What moved it"), which is the page search should hold.
 */

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// Rendered on every request, from the API's own ten-minute cache. An ISR
// copy is served stale once and regenerated behind that request, and the
// first reader after a new close is often a preview fetcher (X's, for the
// Monday post): it would get the page of the close before. The page is
// noindex and small, so nothing is lost by not caching it.
export const dynamic = "force-dynamic";

type Params = { params: Promise<{ code: string }> };

async function getCard(code: string): Promise<MovedCard | null> {
  if (!INDEX_CODES.includes(code as (typeof INDEX_CODES)[number])) return null;
  const card = await fetchJsonOr404<MovedCard>(
    `${API_BASE_URL}/indexes/${code}/moved/`,
    { cache: "no-store" },
  );
  return card && !card.reason && card.rows?.length ? card : null;
}

export async function generateMetadata({ params }: Params): Promise<Metadata> {
  const { code } = await params;
  const card = await getCard(code);
  if (!card) return { title: "What moved the index", robots: { index: false } };
  const title = `${card.title} in the ${card.days} days to ${fmtDayIso(card.to)}`;
  const description = `${card.label} ${card.level.toFixed(2)}, ${fmtSigned(card.change_points)} points (${fmtSigned(card.change_pct)}%) over the ${movedPeriod(card)}: the three members that added or took away the most index points, with their own price change. Figures only, not investment advice.`;
  // The close rides in the picture's address, as on /indexes/<code>: a
  // network that keeps a picture by its address fetches each week's.
  const image = `/embed/moved/${card.code}?d=${card.to}`;
  return {
    title,
    description,
    alternates: { canonical: `${movedPageUrl(card.code)}` },
    robots: { index: false, follow: true },
    openGraph: {
      title,
      description,
      url: movedPageUrl(card.code),
      type: "website",
      images: [
        {
          url: image,
          width: 1200,
          height: 630,
          alt: `${card.title}: three members by index points, ${movedPeriod(card)}`,
        },
      ],
    },
    twitter: {
      card: "summary_large_image",
      // A page's `twitter` replaces the root's whole, so the handle too.
      site: "@JuniorMini82636",
      title,
      description,
      images: [image],
    },
  };
}

function tone(v: number | null): string {
  if (v === null || v === 0) return "text-slate-300";
  return v > 0 ? "text-emerald-400" : "text-rose-400";
}

export default async function MovedCardPage({ params }: Params) {
  const { code } = await params;
  const card = await getCard(code);
  if (!card) notFound();
  const metal =
    card.metal && card.metal_change_pct !== null
      ? `${card.metal} ${fmtSigned(card.metal_change_pct)}%`
      : null;

  return (
    <div className="min-h-screen">
      <SiteHeader active="/indexes" />
      <main className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8">
        <p className="mb-2 text-sm">
          <Link
            href={`/indexes/${card.code}`}
            className="inline-flex min-h-11 items-center text-slate-400 hover:text-white md:min-h-9"
          >
            ← {card.name}: members, weights and rules
          </Link>
        </p>
        <h1 className="font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
          {card.title}
        </h1>
        <p className="mt-2 text-slate-300">
          The {movedPeriod(card)}:{" "}
          <span className="tabular-nums">
            {card.level_from.toFixed(2)} to {card.level.toFixed(2)},{" "}
            <span className={tone(card.change_points)}>
              {fmtSigned(card.change_points)} points (
              {fmtSigned(card.change_pct)}%)
            </span>
          </span>
          .{metal ? ` ${metal} over the same days.` : ""}
        </p>

        {/* The card as it travels: the same address a share shows. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={`/embed/moved/${card.code}?d=${card.to}`}
          alt={`${card.title}, ${movedPeriod(card)}. The figures follow as text.`}
          width={1200}
          height={630}
          className="mt-5 h-auto w-full rounded-lg border border-slate-700"
        />
        <CardShareRow
          code={card.code}
          url={movedPageUrl(card.code)}
          text={movedCaption(card)}
        />

        <section className="mt-8" aria-labelledby="moved-figures">
          <h2
            id="moved-figures"
            className="mb-3 text-xl font-bold text-gold-400"
          >
            The figures
          </h2>
          <ol className="divide-y divide-slate-800 rounded-lg bg-slate-900/50 px-4">
            {card.rows.map((r) => (
              <li
                key={r.company_id}
                className="flex flex-wrap items-center justify-between gap-x-4 py-1 text-sm"
              >
                <Link
                  href={r.path}
                  className="flex min-h-11 min-w-0 items-center text-slate-100 hover:text-gold-400"
                >
                  <span className="truncate">{r.name}</span>
                  {r.ticker ? (
                    <span className="ml-1.5 shrink-0 text-xs text-slate-500">
                      {r.ticker}
                    </span>
                  ) : null}
                </Link>
                <span className="shrink-0 tabular-nums">
                  <span className={tone(r.points)}>
                    {fmtSigned(r.points)} index points
                  </span>
                  {r.ret_pct !== null && (
                    <span className="ml-2 text-slate-400">
                      its own price {fmtSigned(r.ret_pct)}%
                    </span>
                  )}
                </span>
              </li>
            ))}
          </ol>
          {card.note && <p className="mt-4 text-slate-200">{card.note.text}</p>}
          {card.footnotes.map((f) => (
            <p key={f} className="mt-2 text-sm text-slate-400">
              {f}
            </p>
          ))}
          <p className="mt-4 text-sm text-slate-400">
            The three members of {card.members} with the largest index points
            either way. A member&apos;s points are its market-value change over
            the index divisor, summed day by day, on today&apos;s share counts.
            The card states what moved; it gives no reason for a move.{" "}
            {card.disclaimer}
          </p>
          <p className="mt-3 text-sm">
            <Link
              href={`/indexes/${card.code}#index-movers-title`}
              className="inline-flex min-h-11 items-center text-gold-400 hover:underline md:min-h-9"
            >
              Every member that moved it, the latest day and the past 7 days
            </Link>
          </p>
        </section>

        <EmbedSnippet
          kind="moved"
          target={card.code}
          label="Embed this card on your site or newsletter"
          note="Paste the code where the card should appear. The picture updates after each close and links back to this page. It is free to use with the link kept."
          image={`/embed/moved/${card.code}`}
          width={600}
          height={315}
          snippet={movedSnippet(card.code, card.name)}
        />
      </main>
    </div>
  );
}

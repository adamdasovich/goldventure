import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { ApiUnavailable, fetchJsonOr404 } from "@/lib/apiFetch";
import SiteHeader from "@/components/SiteHeader";
import IndexChart from "@/components/indexes/IndexChart";
import EmbedSnippet from "@/components/indexes/EmbedSnippet";
import Composition from "@/components/indexes/Composition";
import IndexMovers, {
  type IndexMoversData,
} from "@/components/indexes/IndexMovers";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import { exchangeLabel } from "@/lib/companySeo";
import { titleCase } from "@/lib/companyFormat";
import {
  changeClass,
  fmtCap,
  fmtLevel,
  fmtPct,
  INDEX_CODES,
  statusLabel,
  type IndexComposition,
  type IndexConstituents,
  type IndexEventRow,
  type IndexHistory,
  type IndexSummary,
} from "@/lib/indexes";
import { chartSnippet, type MovedCard } from "@/lib/indexEmbed";
import { jsonLd } from "@/lib/jsonLd";

const BASE = "https://juniorminingintelligence.com";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const revalidate = 600;

// The address a reader's browser, and a dataset crawler, downloads from.
const API_PUBLIC = `${BASE}/api`;
const CC_BY = "https://creativecommons.org/licenses/by/4.0/";

/**
 * Dataset markup for an index's daily levels (SEO plan, 2026-12-09: Google
 * Dataset Search, which journalists and researchers use). The licence is
 * the owner's decision of that day: CC BY 4.0 on the levels, not on the
 * closing prices underneath. The CSV is /api/indexes/<code>/csv/.
 */
function datasetJsonLd(idx: IndexSummary) {
  const of = idx.commodity
    ? `junior ${idx.commodity} mining companies`
    : "junior mining companies";
  return {
    "@context": "https://schema.org",
    "@type": "Dataset",
    name: `${idx.name}: daily levels`,
    description: `Daily levels of the ${idx.name}, a divisor-based price index of ${of} listed on the TSX, the TSX Venture Exchange and the CSE, in Canadian dollars. Members are weighted by market value with a ${Math.round(idx.cap_weight * 100)}% cap (equally while the index has fewer than 15 members). Base ${idx.base_value.toLocaleString("en-US")} on ${idx.base_date}, calculated each trading day from closing prices.${idx.live_from ? ` Levels before ${idx.live_from} are reconstructed from stored closes.` : ""}`,
    url: `${BASE}/indexes/${idx.code}`,
    creator: {
      "@type": "Organization",
      name: "Junior Mining Intelligence",
      url: BASE,
    },
    temporalCoverage: `${idx.base_date}/..`,
    spatialCoverage: "Canada",
    measurementTechnique: `${BASE}/indexes/methodology`,
    variableMeasured: `Index level (CAD, base ${idx.base_value.toLocaleString("en-US")})`,
    license: CC_BY,
    isAccessibleForFree: true,
    ...(idx.latest ? { dateModified: idx.latest.date } : {}),
    distribution: [
      {
        "@type": "DataDownload",
        encodingFormat: "text/csv",
        contentUrl: `${API_PUBLIC}/indexes/${idx.code}/csv/`,
      },
    ],
  };
}

export function generateStaticParams() {
  return INDEX_CODES.map((code) => ({ code }));
}

// null only on an API 404; anything else throws (lib/apiFetch.ts), so ISR
// keeps the last good render instead of caching a 404 or an empty page for
// the next ten minutes.
async function getJson<T>(path: string): Promise<T | null> {
  return fetchJsonOr404<T>(`${API_BASE_URL}${path}`, {
    next: { revalidate: 600 },
  });
}

/** A section the page can do without (the movers, 2026-12-02): any
 *  failure leaves it out rather than failing the page. */
async function getOptional<T>(path: string): Promise<T | null> {
  try {
    return await getJson<T>(path);
  } catch {
    return null;
  }
}

type Params = { params: Promise<{ code: string }> };

export async function generateMetadata({ params }: Params): Promise<Metadata> {
  const { code } = await params;
  const list = await getJson<{ indexes: IndexSummary[] }>("/indexes/");
  const idx = list?.indexes.find((i) => i.code === code);
  if (!idx) return { title: "Index not found" };
  const title = `${idx.name}: members, weights and daily level`;
  // At most 159 characters (JMI Junior Mining Index); it was 162 to 177.
  const description = `${idx.name}: a market-cap-weighted index of Canadian-listed junior miners, calculated every trading day. Members, weights, changes and methodology.`;
  // The index's own chart as the share picture (app/embed/chart, 2026-12-04):
  // a link posted to X, the Monday "what moved the JMI" post among them,
  // shows the level and the year's line. The close's date rides in the
  // address so a network that keeps a picture by its address fetches the
  // new one after each close; the route ignores it.
  const card = `/embed/chart/${idx.code}${idx.latest ? `?d=${idx.latest.date}` : ""}`;
  return {
    title,
    description,
    alternates: { canonical: `${BASE}/indexes/${idx.code}` },
    openGraph: {
      title,
      description,
      url: `${BASE}/indexes/${idx.code}`,
      type: "website",
      images: [
        {
          url: card,
          width: 1200,
          height: 630,
          alt: `${idx.name}: level and one-year chart`,
        },
      ],
    },
    twitter: {
      card: "summary_large_image",
      // A page's `twitter` replaces the root's whole, so the handle too.
      site: "@JuniorMini82636",
      title,
      description,
      images: [card],
    },
  };
}

function eventLine(e: IndexEventRow): string {
  const d = e.detail as {
    members?: number;
    adds?: { name: string }[];
    drops?: { name: string; reason: string }[];
    removed?: { name: string; reason: string }[];
    weighting?: string;
    name?: string;
    marker?: string;
    note?: string;
    old_close?: string;
    new_close?: string;
    close_date?: string;
    shares_before?: number;
    shares_after?: number;
    accepted_close?: string;
  };
  if (e.kind === "base") return `Base: ${d.members ?? ""} members at 1,000.`;
  if (e.kind === "reconstitution") {
    const adds = d.adds?.length ?? 0;
    const drops = d.drops?.length ?? 0;
    const names = [
      ...(d.adds ?? []).slice(0, 6).map((a) => `+ ${a.name}`),
      ...(d.drops ?? []).slice(0, 6).map((x) => `− ${x.name} (${x.reason})`),
    ].join("; ");
    return `Reconstitution: ${d.members ?? ""} members, ${adds} added, ${drops} removed${names ? ". " + names : ""}.`;
  }
  if (e.kind === "deletion")
    return `Removed: ${(d.removed ?? []).map((r) => `${r.name} (${r.reason})`).join(", ")}.`;
  if (e.kind === "share_change")
    return `Share count adjusted for ${d.name}: ${d.marker}.`;
  if (e.kind === "restatement") return "Published level restated.";
  if (e.kind === "correction") {
    const parts: string[] = [];
    if (d.old_close && d.new_close && d.old_close !== d.new_close)
      parts.push(`close ${d.old_close} → ${d.new_close}`);
    if (
      d.shares_before !== undefined &&
      d.shares_after !== undefined &&
      d.shares_before !== d.shares_after
    )
      parts.push(
        `share count ${d.shares_before.toLocaleString("en-US")} → ${d.shares_after.toLocaleString("en-US")}`,
      );
    const what = parts.length ? parts.join(", ") : "data corrected";
    return `Correction for ${d.name ?? "a member"}: ${what}${d.note ? ` (${d.note})` : ""}. Absorbed by the divisor; published levels unchanged.`;
  }
  if (e.kind === "accept")
    return `Frozen print accepted for ${d.name ?? "a member"}${d.accepted_close ? ` at ${d.accepted_close}` : ""}.`;
  return e.kind;
}

export default async function IndexDetailPage({ params }: Params) {
  const { code } = await params;
  if (!INDEX_CODES.includes(code as (typeof INDEX_CODES)[number])) notFound();
  const [
    list,
    history,
    members,
    events,
    composition,
    moversDay,
    moversWeek,
    moved,
  ] = await Promise.all([
    getJson<{ indexes: IndexSummary[] }>("/indexes/"),
    getJson<IndexHistory>(`/indexes/${code}/history/?days=365&overlay=1`),
    getJson<IndexConstituents>(`/indexes/${code}/constituents/`),
    getJson<{ events: IndexEventRow[] }>(`/indexes/${code}/events/`),
    getJson<IndexComposition>(`/indexes/${code}/composition/`),
    getOptional<IndexMoversData>(`/indexes/${code}/movers/?span=day`),
    getOptional<IndexMoversData>(`/indexes/${code}/movers/?span=week`),
    // Only to know whether the week has a card to link (2026-12-04).
    getOptional<MovedCard>(`/indexes/${code}/moved/`),
  ]);
  if (!list) throw new ApiUnavailable("indexes list unavailable");
  const idx = list.indexes.find((i) => i.code === code);
  if (!idx) notFound();
  const latest = idx.latest;
  const rows = members?.constituents ?? [];

  return (
    <div className="min-h-screen">
      <SiteHeader active="/indexes" />
      {latest && (
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: jsonLd(datasetJsonLd(idx)) }}
        />
      )}
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <p className="mb-2 text-sm">
          <Link href="/indexes" className="text-slate-400 hover:text-white">
            ← All JMI indexes
          </Link>
        </p>
        <header className="mb-6">
          <h1 className="font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
            {idx.name}
          </h1>
          {latest ? (
            <div className="mt-3 flex flex-wrap items-baseline gap-x-6 gap-y-1">
              <span className="text-3xl font-semibold tabular-nums text-white">
                {fmtLevel(latest.level)}
              </span>
              <span
                className={`tabular-nums ${changeClass(latest.day_change)}`}
              >
                {fmtPct(latest.day_change, 2)} day
              </span>
              <span
                className={`tabular-nums ${changeClass(latest.month_change)}`}
              >
                {fmtPct(latest.month_change)} 1M
              </span>
              <span
                className={`tabular-nums ${changeClass(latest.since_base)}`}
              >
                {fmtPct(latest.since_base)} since base
              </span>
              <span className="text-sm text-slate-400">
                {latest.members} members ·{" "}
                {latest.weighting === "equal"
                  ? "equal-weighted"
                  : `market cap, ${Math.round(idx.cap_weight * 100)}% cap`}{" "}
                · {latest.date}
              </span>
            </div>
          ) : (
            <p className="mt-3 text-slate-400">Not yet calculated.</p>
          )}
          {latest?.small_sample && (
            <p className="mt-2 text-sm text-amber-400">
              Small sample: fewer than 15 members, so this index is
              equal-weighted until the next review brings it to 15.
            </p>
          )}
          {latest && statusLabel(latest.status) && (
            <p className="mt-2 text-sm text-amber-400">
              {statusLabel(latest.status)}.
            </p>
          )}
          {latest?.reconstructed && (
            <p className="mt-2 text-sm text-slate-400">
              Values are reconstructed from stored closes with today&apos;s
              share counts until the index goes live.
            </p>
          )}
          {latest && (
            <div className="mt-4">
              <AskSocratesLink
                question={`Which members moved the ${idx.name} in the past 7 days?`}
                via="index_page"
              />
            </div>
          )}
        </header>

        <section className="rounded-lg bg-slate-900/50 p-4">
          {history ? (
            <>
              {/* Two drawings, one shown, as in IndexContextCard: the wide
                  one on a phone put its axis words at about 5px. */}
              <div className="sm:hidden">
                <IndexChart
                  history={history}
                  width={420}
                  height={260}
                  svgClassName="h-auto w-full"
                />
              </div>
              <div className="hidden sm:block">
                <IndexChart history={history} />
              </div>
            </>
          ) : (
            <div className="flex h-64 items-center justify-center text-slate-400">
              No history yet.
            </div>
          )}
        </section>

        {/* The chart as a picture another site can show (2026-12-04). */}
        {history && latest && (
          <EmbedSnippet
            kind="chart"
            target={idx.code}
            label="Embed this chart on your site or newsletter"
            note="Paste the code where the chart should appear. The picture updates after each close and links back to this page. It shows the index level only, and is free to use with the link kept."
            image={`/embed/chart/${idx.code}`}
            width={600}
            height={315}
            snippet={chartSnippet(idx.code, idx.name)}
          />
        )}

        {/* The levels as a file, with the licence and a line to cite
            (2026-12-09): what the Dataset markup above points to. */}
        {latest && (
          <section
            id="data"
            className="mt-6 rounded-lg border border-slate-700 bg-slate-900/40 p-4 text-sm leading-relaxed text-slate-300"
          >
            <h2 className="mb-2 text-base font-semibold text-white">
              Use the data
            </h2>
            <p>
              Every daily level since the base of{" "}
              {idx.base_value.toLocaleString("en-US")} on{" "}
              {new Date(`${idx.base_date}T00:00:00Z`).toLocaleDateString(
                "en-US",
                {
                  year: "numeric",
                  month: "long",
                  day: "numeric",
                  timeZone: "UTC",
                },
              )}
              , with each day&apos;s status and whether it is reconstructed or
              live.
            </p>
            <p className="mt-3">
              <a
                href={`${API_PUBLIC}/indexes/${idx.code}/csv/`}
                className="inline-flex min-h-11 items-center rounded-lg border border-gold-500/40 px-4 py-2 font-medium text-gold-300 transition-colors hover:bg-gold-500/10"
              >
                Download the levels (CSV)
              </a>
            </p>
            <p className="mt-3">
              Free to republish under{" "}
              <a
                href={CC_BY}
                rel="license noopener"
                target="_blank"
                className="text-gold-400 hover:underline"
              >
                CC BY 4.0
              </a>
              , with a link to this page. The licence covers the index levels,
              not the closing prices underneath. The rules are on the{" "}
              <Link
                href="/indexes/methodology"
                className="text-gold-400 hover:underline"
              >
                methodology
              </Link>{" "}
              page.
            </p>
            <p className="mt-3 text-slate-400 [overflow-wrap:anywhere]">
              Cite as: Junior Mining Intelligence, &ldquo;{idx.name}&rdquo;,{" "}
              {BASE}/indexes/{idx.code} (CC BY 4.0).
            </p>
          </section>
        )}

        <IndexMovers
          day={moversDay}
          week={moversWeek}
          cardHref={
            moved && !moved.reason && moved.rows?.length
              ? `/indexes/${idx.code}/moved`
              : null
          }
        />

        {composition && composition.members > 0 && (
          <section className="mt-10">
            <h2 className="mb-1 text-2xl font-bold text-gold-400">
              Composition
            </h2>
            <p className="mb-4 text-sm text-slate-400">
              Weight by commodity, exchange and size as of {composition.as_of},
              and how concentrated the basket is. Effective holdings is the
              number of equal-sized positions that would be as diversified.
            </p>
            <Composition data={composition} isMaster={!idx.commodity} />
          </section>
        )}

        <section className="mt-10">
          <h2 className="mb-1 text-2xl font-bold text-gold-400">Members</h2>
          <p className="mb-4 text-sm text-slate-400">
            {rows.length} companies as of {members?.as_of ?? "–"}, by weight.
            Weights drift with prices between reviews; the cap is reset at each
            reconstitution.
          </p>
          <div className="overflow-x-auto">
            <table className="w-full overflow-hidden rounded-lg border border-slate-700 text-sm">
              <thead>
                <tr className="bg-slate-800/60 text-slate-400">
                  <th className="px-3 py-2.5 text-right font-medium">#</th>
                  <th className="px-3 py-2.5 text-left font-medium">Company</th>
                  <th className="px-3 py-2.5 text-left font-medium">Listing</th>
                  <th className="px-3 py-2.5 text-left font-medium">
                    Commodity
                  </th>
                  <th className="px-3 py-2.5 text-right font-medium">Weight</th>
                  <th className="px-3 py-2.5 text-right font-medium">Price</th>
                  <th className="px-3 py-2.5 text-right font-medium">Day</th>
                  <th className="px-3 py-2.5 text-right font-medium">
                    Market cap
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr
                    key={r.company_id}
                    className="border-b border-slate-800 last:border-0"
                  >
                    <td className="px-3 py-2 text-right tabular-nums text-slate-500">
                      {i + 1}
                    </td>
                    <td className="px-3 py-2">
                      <Link
                        href={r.path}
                        className="text-slate-100 hover:text-gold-400"
                      >
                        {r.name}
                      </Link>
                      {r.capped && (
                        <span className="ml-2 rounded bg-slate-700 px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-slate-300">
                          capped
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-slate-400">
                      {exchangeLabel(r.exchange)}: {r.ticker}
                    </td>
                    <td className="px-3 py-2 text-slate-400">
                      {r.commodity ? titleCase(r.commodity) : "–"}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-slate-200">
                      {(r.weight * 100).toFixed(2)}%
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-slate-200">
                      ${r.price.toFixed(r.price < 1 ? 3 : 2)}
                    </td>
                    <td
                      className={`px-3 py-2 text-right tabular-nums ${changeClass(r.change_percent)}`}
                    >
                      {r.change_percent === null
                        ? "–"
                        : fmtPct(r.change_percent / 100)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-slate-200">
                      {fmtCap(r.market_cap)}
                    </td>
                  </tr>
                ))}
                {rows.length === 0 && (
                  <tr>
                    <td
                      colSpan={8}
                      className="px-3 py-6 text-center text-slate-500"
                    >
                      No members yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        <section className="mt-10">
          <h2 className="mb-1 text-2xl font-bold text-gold-400">Changes</h2>
          <p className="mb-4 text-sm text-slate-400">
            Every reconstitution, removal, restatement and correction, newest
            first.
          </p>
          <ul className="space-y-2 text-sm">
            {(events?.events ?? []).map((e, i) => (
              <li key={`${e.date}-${e.kind}-${i}`} className="flex gap-3">
                <span className="w-24 shrink-0 tabular-nums text-slate-500">
                  {e.date}
                </span>
                <span className="text-slate-300">{eventLine(e)}</span>
              </li>
            ))}
            {(events?.events ?? []).length === 0 && (
              <li className="text-slate-500">No changes recorded yet.</li>
            )}
          </ul>
        </section>

        <p className="mt-10 text-sm text-slate-400">
          Rules, thresholds and the divisor method:{" "}
          <Link
            href="/indexes/methodology"
            className="text-gold-400 hover:underline"
          >
            how the JMI indexes are built
          </Link>
          .
        </p>
      </main>
    </div>
  );
}

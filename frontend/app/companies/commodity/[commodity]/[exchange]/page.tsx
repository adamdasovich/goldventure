import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import SiteHeader from "@/components/SiteHeader";
import CommodityFigures from "@/components/commodity/CommodityFigures";
import FacetCompanyTable, {
  capText,
} from "@/components/commodity/FacetCompanyTable";
import {
  EXCHANGE_INFO,
  EXCHANGE_PAGES,
  MIN_EXCHANGE_COMPANIES,
  capFigures,
  exchangeDescription,
  exchangeH1,
  exchangePagesFor,
  exchangeTitle,
  isExchangePage,
  largestByCap,
  onExchange,
} from "@/lib/commodityExchange";
import {
  fetchFacetCompanies,
  getFacet,
  type FacetCompany,
} from "@/lib/commodityFacets";
import { usListingLine } from "@/lib/companySeo";
import { companyHref } from "@/lib/companyUrl";
import { jsonLd } from "@/lib/jsonLd";
import { compactMoney, storedCap, usdCapOf } from "@/lib/usDollars";

/*
 * /companies/commodity/{metal}/{exchange}: one commodity list's companies on
 * one exchange (SEO plan of 2026-12-09, a test of three pages; the pairs,
 * the reasons and the rules are in lib/commodityExchange.ts).
 *
 * Only the listed pairs are routes (dynamicParams is off), and a pair that
 * no longer lists ten companies is a 404, not a thin page. The figures are
 * the group's own: its market value, its US symbols, and through
 * commodity-stats/?exchange= its resources, rounds and releases.
 */

const BASE = "https://juniorminingintelligence.com";

export const revalidate = 3600;
export const dynamicParams = false;

export function generateStaticParams() {
  return EXCHANGE_PAGES.map((p) => ({
    commodity: p.commodity,
    exchange: p.exchange,
  }));
}

type Props = { params: Promise<{ commodity: string; exchange: string }> };

/** The pair's facet and companies, or null when the pair is not a page.
 *  fetchFacetCompanies throws when the API does not answer, which is wanted:
 *  ISR keeps the last good render (see the commodity page). */
async function load(commodity: string, exchange: string) {
  const facet = getFacet(commodity);
  if (!facet || !isExchangePage(commodity, exchange)) return null;
  const all = await fetchFacetCompanies(facet.query);
  const companies = onExchange(all, exchange);
  if (companies.length < MIN_EXCHANGE_COMPANIES) return null;
  return { facet, all, companies, info: EXCHANGE_INFO[exchange] };
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { commodity, exchange } = await params;
  const page = await load(commodity, exchange);
  if (!page) return { title: "Not Found" };
  const { facet, companies } = page;
  const canonical = `${BASE}/companies/commodity/${facet.slug}/${exchange}`;
  const title = exchangeTitle(facet.label, exchange, companies.length);
  const description = exchangeDescription(
    facet.label,
    exchange,
    companies.length,
  );
  return {
    title,
    description,
    alternates: { canonical },
    openGraph: {
      title,
      description,
      url: canonical,
      type: "website",
      siteName: "Junior Mining Intelligence",
      images: [{ url: "/og-image.png", width: 1200, height: 630 }],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: ["/og-image.png"],
    },
  };
}

const US_TIERS: [string, string][] = [
  ["otcqx", "OTCQX"],
  ["otcqb", "OTCQB"],
  ["nyse_american", "NYSE American"],
  ["nyse", "NYSE"],
  ["nasdaq", "NASDAQ"],
];

/** "42 on the OTCQX, 61 on the OTCQB and 9 on another US market". */
function usLine(companies: FacetCompany[]): { total: number; text: string } {
  const named = companies.filter((c) => usListingLine(c));
  const parts: string[] = [];
  let counted = 0;
  for (const [key, label] of US_TIERS) {
    const n = named.filter(
      (c) => (c.us_market || "").toLowerCase() === key,
    ).length;
    if (!n) continue;
    counted += n;
    parts.push(`${n} on the ${label}`);
  }
  const rest = named.length - counted;
  if (rest > 0) parts.push(`${rest} on another US market`);
  const text =
    parts.length <= 1
      ? parts.join("")
      : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
  return { total: named.length, text };
}

export default async function CommodityExchangePage({ params }: Props) {
  const { commodity, exchange } = await params;
  const page = await load(commodity, exchange);
  if (!page) notFound();
  const { facet, all, companies, info } = page;

  const metal = facet.label.toLowerCase();
  const canonical = `${BASE}/companies/commodity/${facet.slug}/${exchange}`;
  const parent = `/companies/commodity/${facet.slug}`;
  const h1 = exchangeH1(facet.label, exchange);
  const share = Math.round((companies.length * 100) / all.length);
  const caps = capFigures(companies);
  const us = usLine(companies);
  const largest = largestByCap(companies, 5);
  const siblings = exchangePagesFor(facet.slug)
    .filter((p) => p.exchange !== exchange)
    .map((p) => ({
      exchange: p.exchange,
      count: onExchange(all, p.exchange).length,
    }))
    .filter((p) => p.count >= MIN_EXCHANGE_COMPANIES);
  const otherMetals = EXCHANGE_PAGES.filter(
    (p) => p.exchange === exchange && p.commodity !== facet.slug,
  )
    .map((p) => getFacet(p.commodity))
    .filter((f): f is NonNullable<typeof f> => Boolean(f));

  const collectionJsonLd = {
    "@context": "https://schema.org",
    "@type": "CollectionPage",
    name: h1,
    url: canonical,
    description: exchangeDescription(facet.label, exchange, companies.length),
    isPartOf: { "@type": "WebSite", "@id": `${BASE}/#website` },
    mainEntity: {
      "@type": "ItemList",
      numberOfItems: companies.length,
      itemListElement: companies.slice(0, 50).map((c, i) => ({
        "@type": "ListItem",
        position: i + 1,
        url: `${BASE}${companyHref(c)}`,
        name: c.name,
      })),
    },
  };

  const breadcrumbJsonLd = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [
      { "@type": "ListItem", position: 1, name: "Home", item: BASE },
      {
        "@type": "ListItem",
        position: 2,
        name: "Companies",
        item: `${BASE}/companies`,
      },
      {
        "@type": "ListItem",
        position: 3,
        name: facet.label,
        item: `${BASE}${parent}`,
      },
      { "@type": "ListItem", position: 4, name: info.short, item: canonical },
    ],
  };

  return (
    <>
      <SiteHeader active="/companies" />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(collectionJsonLd) }}
      />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />

      <div className="min-h-screen bg-slate-900">
        <div className="bg-gradient-to-b from-slate-800 to-slate-900 border-b border-slate-700">
          <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-12">
            <nav className="text-sm mb-6">
              <ol className="flex flex-wrap items-center gap-x-2 text-slate-400">
                <li>
                  <Link href="/" className="hover:text-gold-400">
                    Home
                  </Link>
                </li>
                <li>/</li>
                <li>
                  <Link href="/companies" className="hover:text-gold-400">
                    Companies
                  </Link>
                </li>
                <li>/</li>
                <li>
                  <Link href={parent} className="hover:text-gold-400">
                    {facet.label}
                  </Link>
                </li>
                <li>/</li>
                <li className="text-slate-300">{info.short}</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              {h1}
            </h1>
            <p className="text-lg text-slate-300 max-w-3xl mb-4 leading-relaxed">
              {companies.length} of the {all.length} {metal} companies on file
              here ({share}%) have their home listing on the {info.name}. This
              page is that part of the{" "}
              <Link href={parent} className="text-gold-400 hover:underline">
                full {metal} list
              </Link>
              : each company with its market value in Canadian and US dollars
              and its US trading symbol where it names one.
            </p>
            <p className="text-lg text-slate-300 max-w-3xl mb-0 leading-relaxed">
              {info.about}
            </p>
          </div>
        </div>

        {/* The group's own figures, from the rows on this page. */}
        <section
          id="market-value"
          className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 pt-10"
        >
          <h2 className="text-2xl font-bold text-gold-400 mb-4">
            {info.short} {metal} companies by market value
          </h2>
          <ul className="list-disc pl-6 space-y-2 text-slate-300 max-w-3xl">
            {caps.valued > 0 && caps.median !== null && (
              <li>
                {caps.valued === companies.length
                  ? `Together the ${companies.length} are worth C$`
                  : `${caps.valued} of the ${companies.length} have a closing price and a share count on file. Together they are worth C$`}
                {compactMoney(caps.total)}
                {caps.totalUsd > 0
                  ? ` (US$${compactMoney(caps.totalUsd)})`
                  : ""}
                ; the median company is worth C${compactMoney(caps.median)}.
              </li>
            )}
            {us.total > 0 && (
              <li>
                {us.total} also name a US trading symbol in their own releases:{" "}
                {us.text}.
              </li>
            )}
          </ul>
          {largest.length > 0 && (
            <>
              <h3 className="text-lg font-semibold text-slate-100 mt-6 mb-3">
                The largest by market value
              </h3>
              <ol className="list-decimal pl-5 space-y-2 text-sm text-slate-300 max-w-3xl">
                {largest.map((c) => (
                  <li key={c.id}>
                    <Link
                      href={companyHref(c)}
                      className="text-gold-300 hover:underline"
                    >
                      {c.name}
                    </Link>
                    {c.ticker_symbol
                      ? ` (${info.short}: ${c.ticker_symbol})`
                      : ""}
                    : {capText(c)}
                    {usdCapOf(storedCap(c), c)
                      ? `, ${usdCapOf(storedCap(c), c)}`
                      : ""}
                  </li>
                ))}
              </ol>
            </>
          )}
        </section>

        <CommodityFigures
          query={facet.query}
          slug={facet.slug}
          label={facet.label}
          exchange={exchange}
        />

        <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-10">
          <h2 className="text-2xl font-bold text-gold-400 mb-4">
            Every {metal} company on the {info.short}
          </h2>
          <FacetCompanyTable companies={companies} />
        </div>

        <div className="bg-slate-800/50 border-t border-slate-700">
          <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-10">
            <h2 className="text-2xl font-bold text-gold-400 mb-5">
              Read further
            </h2>
            <ul className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
              <li>
                <Link
                  href={parent}
                  className="inline-flex min-h-11 items-center text-gold-400 hover:underline"
                >
                  All {all.length} {metal} companies
                </Link>
              </li>
              {siblings.map((p) => (
                <li key={p.exchange}>
                  <Link
                    href={`/companies/commodity/${facet.slug}/${p.exchange}`}
                    className="inline-flex min-h-11 items-center text-gold-400 hover:underline"
                  >
                    {facet.label} companies on the{" "}
                    {EXCHANGE_INFO[p.exchange].name} ({p.count})
                  </Link>
                </li>
              ))}
              {otherMetals.map((f) => (
                <li key={f.slug}>
                  <Link
                    href={`/companies/commodity/${f.slug}/${exchange}`}
                    className="inline-flex min-h-11 items-center text-gold-400 hover:underline"
                  >
                    {f.label} companies on the {info.name}
                  </Link>
                </li>
              ))}
              <li>
                <Link
                  href="/guides/tsxv-mining-stocks"
                  className="inline-flex min-h-11 items-center text-gold-400 hover:underline"
                >
                  How the TSX Venture Exchange works
                </Link>
              </li>
              <li>
                <Link
                  href="/guides/how-canadian-mining-stocks-trade-in-the-us"
                  className="inline-flex min-h-11 items-center text-gold-400 hover:underline"
                >
                  How Canadian mining stocks trade in the US
                </Link>
              </li>
              <li>
                <Link
                  href="/guides/how-to-evaluate-junior-mining-stocks"
                  className="inline-flex min-h-11 items-center text-gold-400 hover:underline"
                >
                  How to evaluate a junior mining stock
                </Link>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </>
  );
}

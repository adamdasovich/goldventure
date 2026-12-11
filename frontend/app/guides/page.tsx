import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import {
  DATA_EXPORTS_GUIDE_SUMMARY,
  DATA_EXPORTS_GUIDE_URL,
} from "@/lib/dataExportsGuide";

// Titled for what the guides explain, not for investing (SEO plan,
// 2026-12-09): as "Mining Investment Guides" the hub sat at 33.5 to 44 for
// "how to invest in junior mining stocks" and "junior mining stocks", the
// searches the how-to-invest guide and /companies are written for.
const HUB_TITLE =
  "Junior Mining Guides: NI 43-101, Drill Results, Resources & Financing";
const HUB_DESCRIPTION =
  "Plain-English guides to junior mining disclosure: NI 43-101 reports, resource categories, drill results, gold grade, flow-through shares and placements.";

export const metadata: Metadata = {
  // The root template appends the brand; spelling it here printed it twice.
  title: HUB_TITLE,
  description: HUB_DESCRIPTION,
  keywords: [
    "junior mining guides",
    "ni 43-101 guide",
    "mining drill results",
    "mineral resource categories",
    "junior mining financing",
  ],
  openGraph: {
    title: `${HUB_TITLE} | Junior Mining Intelligence`,
    description: HUB_DESCRIPTION,
    type: "website",
    url: "https://juniorminingintelligence.com/guides",
  },
  alternates: {
    canonical: "https://juniorminingintelligence.com/guides",
  },
};

const guides = [
  {
    // The full reference doc, outside this site: opened in a new tab.
    title: "Data Exports Guide",
    slug: "data-exports-guide",
    href: DATA_EXPORTS_GUIDE_URL,
    description: DATA_EXPORTS_GUIDE_SUMMARY,
    readTime: "Full reference",
    category: "Data Exports",
    featured: true,
    isNew: true,
  },
  {
    title: "Downloading Junior Mining Data as CSV",
    slug: "data-exports",
    description:
      "The ten data exports: what each holds, how to filter it, how to open the file in Excel or Google Sheets, the daily limits, and what to do when a download is refused.",
    readTime: "6 min read",
    category: "Data Exports",
    featured: true,
  },
  {
    title: "The Junior Mining Index (JMI): What It Measures",
    slug: "junior-mining-index",
    description:
      "The five JMI indexes of Canada's listed juniors: what a level means against the base of 1,000, how members are chosen and capped, the quarterly reviews, and how to use the index to judge a stock, a commodity and the sector's mood.",
    readTime: "9 min read",
    category: "Investing",
    featured: true,
  },
  {
    title: "How to Invest in Junior Mining Stocks",
    slug: "how-to-invest-in-junior-mining-stocks",
    description:
      "The beginner's guide: where junior miners trade and how to buy them, the four ways to get exposure, the life cycle of a discovery, position sizing, and the seven mistakes that cost newcomers most.",
    readTime: "9 min read",
    category: "Investing",
    featured: true,
    isNew: true,
  },
  {
    title: "How to Evaluate Junior Mining Stocks",
    slug: "how-to-evaluate-junior-mining-stocks",
    description:
      "A ten-point checklist for junior mining due diligence: management, share structure, cash runway, jurisdiction, stage, drill results, resource quality, who else owns it, valuation against peers, and the promotion red flags.",
    readTime: "14 min read",
    category: "Investing",
    featured: true,
  },
  {
    title: "TSXV Mining Stocks: How the Venture Exchange Works",
    slug: "tsxv-mining-stocks",
    description:
      "Why the world's junior miners list in Canada, Tier 1 vs Tier 2, capital pool companies, graduation to the TSX, the .V suffix and OTC dual listings, and how to build a junior mining companies list by exchange.",
    readTime: "12 min read",
    category: "Investing",
    featured: true,
  },
  {
    title: "How Canadian Mining Stocks Trade in the US",
    slug: "how-canadian-mining-stocks-trade-in-the-us",
    description:
      "For readers in the United States: the five-letter OTC symbol, what OTCQX, OTCQB and OTCID mean, why most juniors file nothing with the SEC, where their Canadian filings are, and the tax forms a US holder meets.",
    readTime: "11 min read",
    category: "Investing",
    featured: true,
    isNew: true,
  },
  {
    title: "LIFE Offerings Explained",
    slug: "life-offerings-explained",
    description:
      "The Listed Issuer Financing Exemption: who can buy, why the shares carry no four-month hold, the C$25 million and C$50 million limits, the offering document, and the LIFE rounds on file.",
    readTime: "12 min read",
    category: "Financing",
    featured: true,
    isNew: true,
  },
  {
    title: "Flow-Through Shares Explained",
    slug: "flow-through-shares-explained",
    description:
      "How Canada's exploration tax incentive works for investors: CEE renunciation, the 15% and 30% federal credits, the premium and the four-month hold, flow-through vs common shares, and where to buy them.",
    readTime: "12 min read",
    category: "Financing",
    featured: true,
  },
  {
    title: "Junior Uranium Stocks",
    slug: "junior-uranium-stocks",
    description:
      "How to evaluate uranium exploration companies: what U3O8 is, why the Athabasca Basin grades are so high, ISR economics, term vs spot price, permitting timelines, and how to screen a uranium mining companies list.",
    readTime: "12 min read",
    category: "Critical Minerals",
    featured: true,
  },
  {
    title: "Junior Mining Newsletters",
    slug: "junior-mining-newsletters",
    description:
      "Paid stock-pick letters, company-sponsored letters, data services and aggregators: what each one is for, the disclosures to look for, and how to build a free daily routine around them.",
    readTime: "10 min read",
    category: "Investing",
    featured: true,
  },
  {
    title: "How to Read an NI 43-101 Report",
    slug: "how-to-read-ni-43-101-report",
    description:
      "A plain-English guide to skimming a 300-page technical report and extracting the five things that actually matter. Covers resource categories, reserves vs. resources, PEA/PFS/DFS, and 10 red flags that signal a weak report.",
    readTime: "20 min read",
    category: "Technical Analysis",
    featured: true,
  },
  {
    title: "JORC vs NI 43-101",
    slug: "jorc-vs-ni-43-101",
    description:
      "Australia's JORC Code beside Canada's NI 43-101: Competent Person and Qualified Person, Table 1 and the technical report, site visits, exploration targets, and scoping studies against PEAs.",
    readTime: "12 min read",
    category: "Technical Analysis",
    featured: true,
    isNew: true,
  },
  {
    title: "Inferred vs Indicated vs Measured Resources",
    slug: "inferred-vs-indicated-vs-measured-resources",
    description:
      "The three NI 43-101 resource categories explained. What drill spacing produces each, why Inferred can't be used in PFS or DFS, and how to read a category-mixed resource table.",
    readTime: "9 min read",
    category: "Technical Analysis",
    featured: true,
  },
  {
    title: "How to Read Mining Drill Results",
    slug: "how-to-interpret-mining-drill-results",
    description:
      "A plain-English guide to drill press releases. What g/t means, why width matters as much as grade, the press-release tricks that make ordinary intercepts look spectacular, and how to spot real winners.",
    readTime: "18 min read",
    category: "Exploration",
    featured: true,
  },
  {
    title: "Gold Grade Explained",
    slug: "gold-grade-explained",
    description:
      "What g/t, oz/t, and ppm actually mean. What 'high grade' looks like by mining method (heap leach, open-pit, underground, narrow-vein). Why a 30 g/t deposit can be worth less than a 1 g/t deposit.",
    readTime: "9 min read",
    category: "Exploration",
    featured: true,
  },
  {
    title: "How Junior Mining Companies Raise Money",
    slug: "how-junior-mining-companies-raise-money",
    description:
      "The complete guide to junior mining financing: private placements, bought deals, flow-through shares, warrants, ATMs, streams, and royalties — with the dilution math worked out and 10 red flags.",
    readTime: "22 min read",
    category: "Financing",
    featured: true,
  },
  {
    title: "Private Placements & Warrants Explained",
    slug: "private-placements-and-warrants",
    description:
      "How junior mining private placements are structured as units of shares plus warrants. What a unit is, how warrants work (strike price, expiry, half vs full warrants), and how to read a placement announcement line by line.",
    readTime: "10 min read",
    category: "Financing",
    featured: true,
  },
  {
    title: "The Complete Guide to Junior Gold Mining Companies",
    slug: "junior-gold-mining-companies-guide",
    description:
      "Learn how to evaluate, invest in, and track junior gold mining companies. Covers development stages, risk assessment, NI 43-101 reports, and investment strategies.",
    readTime: "15 min read",
    category: "Gold & Precious Metals",
    featured: true,
  },
  {
    title: "Critical Minerals Investment Guide 2026",
    slug: "critical-minerals-guide",
    description:
      "Comprehensive guide to investing in critical minerals including lithium, copper, rare earths, nickel, cobalt, and graphite. Understand supply chains, demand drivers, and top companies.",
    readTime: "18 min read",
    category: "Critical Minerals",
    featured: true,
  },
];

export default function GuidesPage() {
  return (
    <div className="min-h-screen bg-slate-900">
      <SiteHeader active="/guides" />
      {/* Header */}
      <header className="bg-slate-800/50 border-b border-slate-700">
        <div className="max-w-7xl mx-auto px-4 py-6">
          <Link
            href="/"
            className="text-gold-400 hover:text-gold-300 mb-4 inline-block"
          >
            ← Back to Home
          </Link>
          <h1 className="text-3xl sm:text-4xl font-bold text-white">
            Junior Mining Guides
          </h1>
          <p className="text-slate-300 mt-2 text-lg">
            How to read what juniors disclose: technical reports, resources,
            drill results and financings
          </p>
        </div>
      </header>

      {/* Main Content */}
      <main className="max-w-7xl mx-auto px-4 py-12">
        {/* Where to start: named links so the specific guide, not this
            hub, is what search shows for "how to invest / evaluate". */}
        <p className="text-slate-300 text-lg leading-relaxed max-w-3xl mb-12">
          New to the sector? Start with{" "}
          <Link
            href="/guides/how-to-invest-in-junior-mining-stocks"
            className="text-gold-400 hover:underline"
          >
            how to invest in junior mining stocks
          </Link>
          , then use the checklist in{" "}
          <Link
            href="/guides/how-to-evaluate-junior-mining-stocks"
            className="text-gold-400 hover:underline"
          >
            how to evaluate junior mining stocks
          </Link>{" "}
          on any company you are considering. The rest go deeper on one subject
          each: drill results, resource categories, technical reports and
          financings.
        </p>

        {/* Featured Guides */}
        <section className="mb-16">
          <h2 className="text-2xl font-bold text-gold-400 mb-8">
            Featured Guides
          </h2>
          <div className="grid md:grid-cols-2 gap-8">
            {guides
              .filter((g) => g.featured)
              .map((guide) => {
                const card = (
                  <>
                    <div className="flex items-center gap-3 mb-4">
                      {guide.isNew && (
                        <span className="bg-gold-500 text-slate-900 text-xs font-semibold uppercase tracking-wide px-2 py-0.5 rounded-full">
                          New
                        </span>
                      )}
                      <span className="bg-gold-500/20 text-gold-400 text-sm px-3 py-1 rounded-full">
                        {guide.category}
                      </span>
                      <span className="text-slate-400 text-sm">
                        {guide.readTime}
                      </span>
                    </div>
                    <h3 className="text-2xl font-bold text-white group-hover:text-gold-400 transition-colors mb-4">
                      {guide.title}
                    </h3>
                    <p className="text-slate-300 leading-relaxed">
                      {guide.description}
                    </p>
                    <div className="mt-6 text-gold-400 font-semibold group-hover:translate-x-2 transition-transform inline-flex items-center">
                      {guide.href ? (
                        <>
                          Read Guide ↗
                          <span className="sr-only"> (opens in a new tab)</span>
                        </>
                      ) : (
                        "Read Guide →"
                      )}
                    </div>
                  </>
                );
                const className =
                  "bg-slate-800/50 border border-slate-700 rounded-xl p-8 hover:border-gold-500 transition-all hover:shadow-lg hover:shadow-gold-500/10 group";
                return guide.href ? (
                  <a
                    key={guide.slug}
                    href={guide.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    className={className}
                  >
                    {card}
                  </a>
                ) : (
                  <Link
                    key={guide.slug}
                    href={`/guides/${guide.slug}`}
                    className={className}
                  >
                    {card}
                  </Link>
                );
              })}
          </div>
        </section>

        {/* Coming Soon */}
        <section>
          <h2 className="text-2xl font-bold text-slate-400 mb-8">
            More Guides Coming Soon
          </h2>
          <div className="grid md:grid-cols-3 gap-6">
            {[
              {
                title:
                  "Reserves vs Resources: Why Reserves Can Shrink at Lower Metal Prices",
                category: "Technical Analysis",
              },
            ].map((upcoming, idx) => (
              <div
                key={idx}
                className="bg-slate-800/30 border border-slate-700/50 rounded-xl p-6 opacity-60"
              >
                <span className="text-slate-500 text-sm">
                  {upcoming.category}
                </span>
                <h3 className="text-lg font-semibold text-slate-400 mt-2">
                  {upcoming.title}
                </h3>
                <span className="text-slate-500 text-sm mt-4 block">
                  Coming Soon
                </span>
              </div>
            ))}
          </div>
        </section>

        {/* CTA */}
        <section className="mt-16 bg-gradient-to-r from-gold-500/20 to-amber-500/20 border border-gold-500/30 rounded-xl p-8 text-center">
          <h2 className="text-2xl font-bold text-white mb-4">
            Start Researching Mining Companies
          </h2>
          <p className="text-slate-300 mb-6 max-w-2xl mx-auto">
            Use our AI-powered platform to analyze over 400 junior mining
            companies, access NI 43-101 reports, and track exploration progress
            lightning fast.
          </p>
          <div className="flex gap-4 justify-center">
            <Link
              href="/companies"
              className="bg-gold-500 hover:bg-gold-400 text-slate-900 font-bold px-6 py-3 rounded-lg transition-colors"
            >
              Explore Companies
            </Link>
            {/* "Try AI Chat" pointed at the home page until 2026-11-26:
                the assistant has a name and a page of its own. */}
            <Link
              href="/ask-socrates"
              className="bg-slate-700 hover:bg-slate-600 text-white font-semibold px-6 py-3 rounded-lg transition-colors"
            >
              Ask Socrates
            </Link>
          </div>
        </section>
      </main>

      {/* Footer */}
      <footer className="border-t border-slate-700 py-8 mt-16">
        <div className="max-w-7xl mx-auto px-4 text-center text-slate-400">
          <p>© 2026 Junior Mining Intelligence. All rights reserved.</p>
        </div>
      </footer>
    </div>
  );
}

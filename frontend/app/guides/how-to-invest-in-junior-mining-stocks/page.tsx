import type { Metadata } from "next";
import {
  routeModifiedIso,
  routeModifiedLong,
} from "@/lib/routeLastModified";
import type { ReactNode } from "react";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { AskSocratesBlock } from "@/components/guides/AskSocratesBlock";
import GuideAskRow from "@/components/guides/GuideAskRow";
import {
  RelatedResources,
  COMPANY_DATABASE,
  OPEN_FINANCINGS,
  WEEKLY_REPORT,
} from "@/components/guides/RelatedResources";
import { jsonLd } from "@/lib/jsonLd";

/**
 * Written 2026-11-17 from Search Console: "how to invest in junior mining
 * stocks" and its variants (strategy, beginners, portfolio, when to invest)
 * had ~190 impressions in 90 days at position 43+, shown for /guides and
 * the financing guide because no page answered them. This is the entry
 * guide; the evaluation checklist and the topic guides hang off it.
 */

const CANONICAL =
  "https://juniorminingintelligence.com/guides/how-to-invest-in-junior-mining-stocks";
const TITLE = "How to Invest in Junior Mining Stocks: A Beginner's Guide";
const DESCRIPTION =
  "How to invest in junior mining stocks: where they trade, four ways to get exposure, a discovery's life cycle, position sizing and beginners' mistakes.";

export const metadata: Metadata = {
  title: { absolute: TITLE },
  description: DESCRIPTION,
  alternates: { canonical: CANONICAL },
  openGraph: {
    title: TITLE,
    description: DESCRIPTION,
    type: "article",
    url: CANONICAL,
    siteName: "Junior Mining Intelligence",
    images: [{ url: "/og-image.png", width: 1200, height: 630, alt: TITLE }],
  },
  twitter: {
    card: "summary_large_image",
    title: TITLE,
    description: DESCRIPTION,
    images: ["/og-image.png"],
  },
};

const articleSchema = {
  "@context": "https://schema.org",
  "@type": "Article",
  headline: TITLE,
  description: DESCRIPTION,
  author: {
    "@type": "Organization",
    name: "Junior Mining Intelligence",
    url: "https://juniorminingintelligence.com",
  },
  publisher: {
    "@type": "Organization",
    name: "Junior Mining Intelligence",
    logo: {
      "@type": "ImageObject",
      url: "https://juniorminingintelligence.com/logo.png",
    },
  },
  datePublished: "2026-11-17",
  dateModified: routeModifiedIso("/guides/how-to-invest-in-junior-mining-stocks"),
  mainEntityOfPage: { "@type": "WebPage", "@id": CANONICAL },
  about: [
    { "@type": "Thing", name: "Junior mining" },
    { "@type": "Thing", name: "Mineral exploration" },
    { "@type": "Thing", name: "TSX Venture Exchange" },
  ],
};

const faqSchema = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: [
    {
      "@type": "Question",
      name: "What is a junior mining stock?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "A junior mining stock is a share in a small company that explores for or develops mineral deposits and usually has no producing mine. With no revenue, it pays for its work by selling new shares. Most are listed in Canada on the TSX Venture Exchange, the TSX or the CSE.",
      },
    },
    {
      "@type": "Question",
      name: "How do I buy junior mining stocks?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Through an ordinary brokerage account that can trade Canadian exchanges. Canadian discount brokers trade TSX, TSXV and CSE shares directly. Investors outside Canada either use a broker with Canadian market access or buy the company's over-the-counter (OTC) ticker where one exists. Use limit orders: many juniors trade thinly and the spread between bid and ask can be wide.",
      },
    },
    {
      "@type": "Question",
      name: "Are junior mining stocks risky?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Yes. Most exploration projects never become mines, juniors issue new shares repeatedly to fund their work, and share prices can fall by more than half in a weak market. A single junior can go to zero. Investors who hold them generally keep each position small and spread their money across several companies.",
      },
    },
    {
      "@type": "Question",
      name: "How many junior mining stocks should I own?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "There is no correct number, but the logic of the sector argues against one or two. Because individual outcomes are so uneven, many investors hold a basket of several companies across stages and commodities, sized so that no single failure does serious damage, and limit juniors as a whole to a modest share of their portfolio.",
      },
    },
    {
      "@type": "Question",
      name: "When is the best time to buy junior mining stocks?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Nobody can time the sector reliably. Two patterns are widely discussed: prices are often weakest late in the year, when Canadian investors sell losing positions for tax purposes, and a company's shares often drift after a discovery while the slow engineering work is done. Neither is a rule. A financing at a discount, a pending drill result and the metal price all move a junior more than the calendar does.",
      },
    },
    {
      "@type": "Question",
      name: "Can I buy a junior mining private placement?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "In Canada most private placements are sold under prospectus exemptions, most often to accredited investors, and the shares carry a four-month hold before they can be sold. Placements are usually sold as units of one share plus a warrant. Some offerings, such as those under the Listed Issuer Financing Exemption (LIFE), are open to any investor and are free-trading.",
      },
    },
  ],
};

const SOCRATES_PROMPTS = [
  {
    label: "Small gold explorers with a resource",
    prompt:
      "Which TSXV gold explorers with a market cap under C$50 million have a resource estimate on file?",
  },
  {
    label: "Insider buying this month",
    prompt:
      "Which junior miners have had the most open-market insider buying in the last 30 days?",
  },
  {
    label: "How the sector is doing",
    prompt:
      "How has the Junior Mining Index done this month, and which members moved most?",
  },
];

function H2({ id, children }: { id: string; children: ReactNode }) {
  return (
    <h2 id={id} className="text-3xl font-bold text-gold-400 mb-4 scroll-mt-24">
      {children}
    </h2>
  );
}
function P({ children }: { children: ReactNode }) {
  return <p className="text-slate-300 mb-4 leading-relaxed">{children}</p>;
}
function A({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link href={href} className="text-gold-400 hover:underline">
      {children}
    </Link>
  );
}
function B({ children }: { children: ReactNode }) {
  return <strong className="text-gold-400">{children}</strong>;
}

const TOC: [string, string][] = [
  ["what-they-are", "What a junior mining stock is"],
  ["why-and-why-not", "Why people buy them, and why most lose money"],
  ["how-to-buy", "Where they trade and how to buy them"],
  ["four-ways", "Four ways to get exposure"],
  ["life-cycle", "The life cycle of a discovery"],
  ["process", "A process for choosing companies"],
  ["sizing", "Position sizing and when to sell"],
  ["mistakes", "Seven common beginner mistakes"],
  ["faq", "Frequently asked questions"],
];

export default function HowToInvestGuide() {
  return (
    <>
      <SiteHeader active="/guides" />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(articleSchema) }}
      />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(faqSchema) }}
      />

      <div className="min-h-screen bg-slate-900">
        <div className="bg-gradient-to-b from-slate-800 to-slate-900 border-b border-slate-700">
          <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-12">
            <nav className="text-sm mb-6">
              <ol className="flex items-center space-x-2 text-slate-400">
                <li>
                  <Link href="/" className="hover:text-gold-400">
                    Home
                  </Link>
                </li>
                <li>/</li>
                <li>
                  <Link href="/guides" className="hover:text-gold-400">
                    Guides
                  </Link>
                </li>
                <li>/</li>
                <li className="text-slate-300">How to Invest</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              How to Invest in Junior Mining Stocks
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              Where junior miners trade, how to buy them, the four ways to get
              exposure, and a process that keeps one bad pick from doing real
              damage.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>Updated: {routeModifiedLong("/guides/how-to-invest-in-junior-mining-stocks")}</span>
              <span>9 min read</span>
            </div>
            <GuideAskRow
              guide="how-to-invest-in-junior-mining-stocks"
              topic="a junior miner"
            />
          </div>
        </div>

        <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
          <div className="bg-gradient-to-br from-gold-500/10 to-gold-500/5 border border-gold-500/30 rounded-lg p-6 mb-10">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              The 30-second answer
            </h2>
            <ul className="list-disc pl-6 space-y-1 text-slate-200">
              <li>
                Junior miners are small explorers and developers with no
                revenue. They pay for drilling by issuing shares.
              </li>
              <li>
                Most trade in Canada on the TSXV, TSX and CSE and can be bought
                through an ordinary brokerage account.
              </li>
              <li>
                A few discoveries pay for many failures, so investors hold
                several small positions rather than one large one.
              </li>
              <li>
                Before buying, check the people, the cash, the share count and
                the project, in that order.
              </li>
            </ul>
            <p className="text-slate-400 mt-3 mb-0 text-sm">
              This guide is education, not investment advice. Nothing here
              recommends buying or selling any security.
            </p>
          </div>

          <nav
            aria-label="Contents"
            className="bg-slate-800/50 border border-slate-700 rounded-lg p-6 mb-12"
          >
            <h2 className="text-lg font-bold text-slate-200 mb-3">Contents</h2>
            <ol className="list-decimal pl-6 space-y-1 text-slate-300">
              {TOC.map(([id, label]) => (
                <li key={id}>
                  <a href={`#${id}`} className="text-gold-400 hover:underline">
                    {label}
                  </a>
                </li>
              ))}
            </ol>
          </nav>

          <article className="prose prose-invert prose-slate max-w-none">
            <section className="mb-16">
              <H2 id="what-they-are">What a junior mining stock is</H2>
              <P>
                A junior mining company looks for mineral deposits or tries to
                turn one into a mine. It usually has no production and no
                revenue. What it owns is a set of mineral claims, the data from
                the work done on them, and whatever cash is left from its last
                financing.
              </P>
              <P>
                Juniors come in two broad kinds. <B>Explorers</B> are still
                drilling to find out whether a deposit exists and how big it is.{" "}
                <B>Developers</B> have a defined resource and are working
                through engineering studies and permits toward a construction
                decision. The rare junior that builds a mine becomes a producer
                and is valued on cash flow like any other business.
              </P>
              <P>
                Because there is no revenue, every drill program is paid for by
                selling new shares. That single fact explains most of how these
                stocks behave; the guide on{" "}
                <A href="/guides/how-junior-mining-companies-raise-money">
                  how junior mining companies raise money
                </A>{" "}
                covers it in full.
              </P>
            </section>

            <section className="mb-16">
              <H2 id="why-and-why-not">
                Why people buy them, and why most lose money
              </H2>
              <P>
                The attraction is leverage. A discovery can multiply the value
                of a company worth a few million dollars, and a rising metal
                price lifts the value of ounces or pounds in the ground faster
                than it lifts the metal itself. Larger miners also need to
                replace what they mine, and buying a junior with a proven
                deposit is one way they do it.
              </P>
              <P>The same features cut the other way:</P>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <B>Most projects fail.</B> Very few exploration properties
                  ever become mines. A drill program that finds nothing leaves
                  the company with less cash and the same claims.
                </li>
                <li>
                  <B>Dilution is constant.</B> Each financing adds shares, so
                  the company can grow while the value of each share does not.
                </li>
                <li>
                  <B>Liquidity is thin.</B> Many juniors trade a few thousand
                  dollars a day. Getting out of a position can take days and
                  move the price against you.
                </li>
                <li>
                  <B>Promotion is common.</B> Paid newsletters and sponsored
                  coverage are part of the sector. The guide to{" "}
                  <A href="/guides/junior-mining-newsletters">
                    junior mining newsletters
                  </A>{" "}
                  explains how to tell them apart.
                </li>
              </ul>
            </section>

            <AskSocratesBlock
              guide="how-to-invest-in-junior-mining-stocks"
              heading="Ask the record a first question"
              prompts={SOCRATES_PROMPTS}
            />

            <section className="mb-16">
              <H2 id="how-to-buy">Where they trade and how to buy them</H2>
              <P>
                Most of the world&apos;s junior miners are listed in Canada: on
                the <B>TSX Venture Exchange (TSXV)</B>, the senior <B>TSX</B>,
                and the <B>Canadian Securities Exchange (CSE)</B>. The guide to{" "}
                <A href="/guides/tsxv-mining-stocks">TSXV mining stocks</A>{" "}
                explains the tiers and what a listing does and does not tell
                you. Australia&apos;s ASX is the other large market for juniors.
              </P>
              <P>
                Buying them takes nothing more than a brokerage account with
                access to those exchanges. Canadian discount brokers trade all
                three directly. Investors elsewhere either use a broker that
                offers Canadian markets or buy the company&apos;s
                over-the-counter (OTC) ticker in the United States, where one
                exists; the OTC line is the same company, usually with less
                trading volume.
              </P>
              <P>
                Two habits matter from the first trade. Use <B>limit orders</B>,
                because the gap between the bid and the ask on a thinly traded
                junior can be several percent. And look at how many shares
                actually change hands in a day before deciding how many to buy:
                a position that is easy to enter can be hard to leave.
              </P>
            </section>

            <section className="mb-16">
              <H2 id="four-ways">Four ways to get exposure</H2>
              <ol className="list-decimal pl-6 space-y-3 text-slate-300 mb-4">
                <li>
                  <B>Individual stocks.</B> The most work and the widest range
                  of outcomes. This is what the rest of the guide is about.
                </li>
                <li>
                  <B>Funds and ETFs.</B> Junior-miner ETFs and specialist
                  resource funds hold baskets of companies. They remove
                  single-company risk, though the larger ETFs mostly own small
                  producers rather than early-stage explorers.
                </li>
                <li>
                  <B>Private placements.</B> Buying new shares from the company
                  itself, usually as units of a share plus a warrant and usually
                  with a four-month hold. See{" "}
                  <A href="/guides/private-placements-and-warrants">
                    private placements and warrants
                  </A>{" "}
                  and the list of <A href="/open-financings">open financings</A>
                  .
                </li>
                <li>
                  <B>Flow-through shares.</B> A Canadian structure that passes
                  the company&apos;s exploration expenses to the investor as a
                  tax deduction. See{" "}
                  <A href="/guides/flow-through-shares-explained">
                    flow-through shares explained
                  </A>
                  .
                </li>
              </ol>
              <P>
                To see how the group as a whole is doing before picking
                anything, the <A href="/indexes">JMI Junior Mining Indexes</A>{" "}
                track Canada&apos;s listed juniors as one number, with
                sub-indexes for gold, silver, copper and lithium.
              </P>
            </section>

            <section className="mb-16">
              <H2 id="life-cycle">The life cycle of a discovery</H2>
              <P>
                Mining investors often describe a junior&apos;s share price with
                the Lassonde curve, named for Pierre Lassonde, a co-founder of
                Franco-Nevada. It is a pattern, not a law, and it has three
                parts:
              </P>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <B>Discovery.</B> Drill results come in, the size of the
                  deposit is unknown, and speculation runs ahead of the facts.
                  This is where the largest gains and the largest
                  disappointments happen.
                </li>
                <li>
                  <B>The quiet middle.</B> Once a resource is defined, years of
                  studies, permitting and financing follow with little news.
                  Speculators leave and the price often drifts lower even as the
                  project is de-risked.
                </li>
                <li>
                  <B>Development.</B> As a construction decision and financing
                  approach, institutions that could not own an explorer start to
                  buy, and the shares are re-rated toward the value of a
                  producer.
                </li>
              </ul>
              <P>
                Knowing which stage a company is in tells you what kind of news
                can move it, and how long you may be waiting for it.
              </P>
            </section>

            <section className="mb-16">
              <H2 id="process">A process for choosing companies</H2>
              <ol className="list-decimal pl-6 space-y-3 text-slate-300 mb-4">
                <li>
                  <B>Decide what you want to own.</B> A commodity, a stage and a
                  region narrow several hundred companies to a few dozen. The{" "}
                  <A href="/companies">company database</A> can be browsed by
                  commodity.
                </li>
                <li>
                  <B>Run the checklist.</B> Management&apos;s record, share
                  structure, cash runway, jurisdiction and the quality of the
                  project. The full method is in{" "}
                  <A href="/guides/how-to-evaluate-junior-mining-stocks">
                    how to evaluate junior mining stocks
                  </A>
                  .
                </li>
                <li>
                  <B>Read the results yourself.</B> A headline grade means
                  little without the width and depth beside it. See{" "}
                  <A href="/guides/how-to-interpret-mining-drill-results">
                    how to read mining drill results
                  </A>{" "}
                  and{" "}
                  <A href="/guides/inferred-vs-indicated-vs-measured-resources">
                    inferred vs indicated vs measured resources
                  </A>
                  .
                </li>
                <li>
                  <B>Check who else is buying.</B> Officers and directors report
                  their trades. <A href="/insiders">Insider activity</A> shows
                  whether the people closest to the project are adding to their
                  own holdings.
                </li>
                <li>
                  <B>Know when the next financing is due.</B> A company with six
                  months of cash will be selling shares soon, usually at a
                  discount to the market price.
                </li>
              </ol>
            </section>

            <section className="mb-16">
              <H2 id="sizing">Position sizing and when to sell</H2>
              <P>
                Assume any single junior can lose most of its value, and size
                each position so that it would not matter much if it did. That
                usually means several small holdings rather than one or two
                large ones, and a ceiling on what juniors as a group make up of
                your portfolio.
              </P>
              <P>
                Decide in advance what would make you sell: a drill program that
                misses, a financing that changes the share structure, a
                management change, or simply a price that has run ahead of what
                the project can justify. Many investors take back their original
                stake after a large gain and let the rest ride. Averaging down
                on a company whose story has broken is how small losses become
                large ones.
              </P>
              <P>
                The sector also has a season that is widely discussed, though
                not guaranteed: selling of losing positions for tax purposes
                tends to weigh on Canadian juniors late in the year.
              </P>
            </section>

            <section className="mb-16">
              <H2 id="mistakes">Seven common beginner mistakes</H2>
              <ol className="list-decimal pl-6 space-y-2 text-slate-300 mb-4">
                <li>Putting too much into one company.</li>
                <li>
                  Buying on a headline grade without reading the interval.
                </li>
                <li>
                  Ignoring the share count: a low share price says nothing about
                  whether a company is cheap.
                </li>
                <li>Not checking how much cash is left.</li>
                <li>Treating sponsored coverage as independent research.</li>
                <li>
                  Using market orders in stocks that trade a few thousand shares
                  a day.
                </li>
                <li>
                  Holding through a broken story because the price is below what
                  was paid.
                </li>
              </ol>
            </section>

            <section id="faq" className="mb-16 scroll-mt-24">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Frequently Asked Questions
              </h2>
              {faqSchema.mainEntity.map((qa, i) => (
                <div
                  key={i}
                  className="mb-5 border-b border-slate-700/50 pb-5 last:border-b-0"
                >
                  <h3 className="text-xl font-semibold text-slate-200 mb-2">
                    {qa.name}
                  </h3>
                  <p className="text-slate-300 mb-0 leading-relaxed">
                    {qa.acceptedAnswer.text}
                  </p>
                </div>
              ))}
            </section>

            <AskSocratesBlock
              guide="how-to-invest-in-junior-mining-stocks"
              prompts={SOCRATES_PROMPTS}
              compact
            />

            <RelatedResources
              slugs={[
                "due-diligence",
                "liquidity-screener",
                "dilution-tracker",
              ]}
              extra={[COMPANY_DATABASE, OPEN_FINANCINGS, WEEKLY_REPORT]}
              intro="The checks in this guide, run against the companies in the database:"
            />
          </article>
        </div>
      </div>
    </>
  );
}

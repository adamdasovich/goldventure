import type { Metadata } from "next";
import { routeModifiedIso } from "@/lib/routeLastModified";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { AskSocratesBlock } from "@/components/guides/AskSocratesBlock";
import GuideAskRow from "@/components/guides/GuideAskRow";
import IndexContextCard from "@/components/indexes/IndexContextCard";
import {
  RelatedResources,
  COMPANY_DATABASE,
  WEEKLY_REPORT,
} from "@/components/guides/RelatedResources";
import { jsonLd } from "@/lib/jsonLd";

const CANONICAL =
  "https://juniorminingintelligence.com/guides/junior-mining-index";

export const metadata: Metadata = {
  title: {
    absolute: "The Junior Mining Index (JMI): What It Measures, How to Use It",
  },
  description:
    "The five JMI indexes of Canada's listed junior miners: what a level means, how members are chosen and capped, quarterly reviews, and using one to judge a stock.",
  keywords: [
    "junior mining index",
    "junior mining stocks index",
    "tsx venture mining index",
    "junior gold index",
    "junior mining sector performance",
    "gold junior index",
    "copper junior index",
    "lithium junior index",
    "how is the junior mining sector doing",
  ],
  openGraph: {
    title: "The Junior Mining Index (JMI): What It Measures and How to Use It",
    description:
      "One number for the junior mining sector, and one for each of gold, silver, copper and lithium. How the JMI indexes are built, and how to read them.",
    type: "article",
    url: CANONICAL,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "The Junior Mining Index",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "The Junior Mining Index (JMI)",
    description:
      "One number for the junior mining sector, and one for each of gold, silver, copper and lithium.",
    images: ["/og-image.png"],
  },
  alternates: {
    canonical: CANONICAL,
  },
};

const articleSchema = {
  "@context": "https://schema.org",
  "@type": "Article",
  headline: "The Junior Mining Index (JMI): What It Measures and How to Use It",
  description:
    "What the Junior Mining Index and its four commodity sub-indexes measure, how members are chosen, weighted and reviewed, and how an investor uses them.",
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
  datePublished: "2026-10-17",
  dateModified: routeModifiedIso("/guides/junior-mining-index"),
  mainEntityOfPage: { "@type": "WebPage", "@id": CANONICAL },
  about: [
    { "@type": "Thing", name: "Junior Mining Index" },
    { "@type": "Thing", name: "Junior Mining Stocks" },
  ],
};

const faqSchema = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: [
    {
      "@type": "Question",
      name: "What is the Junior Mining Index?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The Junior Mining Index (JMI) is a market-capitalisation-weighted price index of the junior mining companies listed on the TSX, the TSX Venture Exchange and the Canadian Securities Exchange that are covered on Junior Mining Intelligence. It was set to 1,000 on March 2, 2026. A level of 800 means the group's share prices, weighted by company size and capped so no single company dominates, are worth 20% less than they were on that day. Four sub-indexes do the same for gold, silver, copper and lithium juniors.",
      },
    },
    {
      "@type": "Question",
      name: "Which companies are in the index?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Public, active companies listed on the TSX, TSX-V or CSE with a ticker. To enter at a quarterly review a company needs a market capitalisation between C$5 million and C$500 million, a share price of at least five cents, sixty daily closes on record and a close on twenty of the last thirty trading days. Members already in the index are held to looser bands (C$3 million to C$625 million, three cents, ten of thirty days) so that a name is not dropped and re-added on small moves. Each company sits in the sub-index of its main commodity: its flagship project's metal, or the metal most of its projects target.",
      },
    },
    {
      "@type": "Question",
      name: "How are the companies weighted?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "By market capitalisation (share price times shares outstanding), with a cap: no company can be more than 10% of the master index or 15% of a sub-index at a review. Weight above the cap is spread across the other members. A sub-index with fewer than fifteen members is equal-weighted instead, and one with fewer than five is not calculated at all. A divisor absorbs every membership change, share-count change and correction, so the level moves only when prices move.",
      },
    },
    {
      "@type": "Question",
      name: "How often is the index reviewed?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Quarterly. The membership is proposed from the data as of the second Friday of March, June, September and December and applied after the close on the third Friday, so new members count from the following Monday. Nothing is added between reviews. A member that stops trading, is delisted or is taken over leaves when the event happens.",
      },
    },
    {
      "@type": "Question",
      name: "Can I invest in the Junior Mining Index?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "No. There is no fund, ETF or derivative on it, and it is not investment advice. It is a measuring stick: a way to tell whether a junior's move is its own story or the sector's, which commodity's juniors the market is paying for, and how the sector is doing over a week, a quarter or since the base date. It is a price index in Canadian dollars, so it does not include dividends (juniors rarely pay any) and it is not adjusted for currency.",
      },
    },
    {
      "@type": "Question",
      name: "Why does the history go back to March 2026 if the index launched in October?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The index went live on October 13, 2026. The values from March 2, 2026 to that date were reconstructed from the stored daily closes by running the same rules on each day, with today's share counts because no share-count history exists for most juniors. The reconstructed period is marked on the charts. From the go-live date every value is calculated on the day from that day's data and is never restated.",
      },
    },
  ],
};

/* Questions Socrates answers well from this guide's subject, written for
   the index tools (levels, members, a company against its index). */
const SOCRATES_PROMPTS = [
  {
    label: "How are gold juniors doing this month?",
    prompt:
      "How is the JMI Gold index doing this month, and which members moved it most?",
  },
  {
    label: "Is a company beating its index?",
    prompt:
      "How has 1911 Gold done against its JMI index over one, three and six months?",
  },
  {
    label: "Who is in JMI Copper?",
    prompt:
      "Which companies are in the JMI Copper index right now, and which carry the most weight?",
  },
];

export default function JuniorMiningIndexGuide() {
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
                <li className="text-slate-300">The Junior Mining Index</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              The Junior Mining Index (JMI): What It Measures and How to Use It
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              One number for the junior mining sector, and one each for gold,
              silver, copper and lithium juniors. What a level means, how the
              members are chosen and weighted, when the list changes, and what
              to do with it when you are looking at a single stock.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>Published: October 17, 2026</span>
              <span>9 min read</span>
            </div>
            <GuideAskRow guide="junior-mining-index" topic="the JMI indexes" />
          </div>
        </div>

        <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
          {/* 30-second answer */}
          <div className="bg-gradient-to-br from-gold-500/10 to-gold-500/5 border border-gold-500/30 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              The 30-second answer
            </h2>
            <p className="text-slate-200 mb-3">
              The <strong className="text-gold-400">Junior Mining Index</strong>{" "}
              tracks the share prices of the junior miners listed in Canada that
              this site covers, weighted by company size with a cap, from a base
              of 1,000 on March 2, 2026.
            </p>
            <ul className="list-disc pl-6 space-y-1 text-slate-200">
              <li>
                <strong>Five indexes:</strong> the master JMI and four
                sub-indexes, JMI Gold, JMI Silver, JMI Copper and JMI Lithium.
              </li>
              <li>
                <strong>Who is in:</strong> TSX, TSX-V and CSE juniors worth C$5
                million to C$500 million at review, trading at five cents or
                more, with sixty closes on record.
              </li>
              <li>
                <strong>Weighting:</strong> market value, capped at 10% of the
                master and 15% of a sub-index. Small sub-indexes are
                equal-weighted.
              </li>
              <li>
                <strong>Reviews:</strong> quarterly, applied after the third
                Friday of March, June, September and December.
              </li>
              <li>
                <strong>What it is for:</strong> telling a stock&apos;s own move
                from the sector&apos;s, and one commodity&apos;s juniors from
                another&apos;s. It is not investable and not advice.
              </li>
            </ul>
          </div>

          <IndexContextCard
            codes={[
              "jmi",
              "jmi-gold",
              "jmi-silver",
              "jmi-copper",
              "jmi-lithium",
            ]}
            placement="guide-junior-mining-index"
            heading="The five indexes today"
            intro="Live levels. Day and month are price changes; since base is the move from 1,000 on March 2, 2026. Members is how many companies are in each index right now."
            className="mb-12"
          />

          {/* Table of contents */}
          <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              In this guide
            </h2>
            <ol className="list-decimal pl-6 space-y-1 text-slate-300">
              <li>
                <a href="#what-a-level-means" className="hover:text-gold-400">
                  What a level means
                </a>
              </li>
              <li>
                <a href="#who-is-in" className="hover:text-gold-400">
                  Who is in, and who is not
                </a>
              </li>
              <li>
                <a href="#weighting" className="hover:text-gold-400">
                  Weighting, caps and the divisor
                </a>
              </li>
              <li>
                <a href="#sub-indexes" className="hover:text-gold-400">
                  The four commodity sub-indexes
                </a>
              </li>
              <li>
                <a href="#reviews" className="hover:text-gold-400">
                  Quarterly reviews and what changes between them
                </a>
              </li>
              <li>
                <a href="#how-to-use" className="hover:text-gold-400">
                  How to use it when you are looking at one stock
                </a>
              </li>
              <li>
                <a href="#what-it-is-not" className="hover:text-gold-400">
                  What it is not
                </a>
              </li>
              <li>
                <a href="#faq" className="hover:text-gold-400">
                  Frequently asked questions
                </a>
              </li>
            </ol>
          </div>

          <article className="prose prose-invert prose-slate max-w-none">
            <section id="what-a-level-means" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What a level means
              </h2>
              <p className="text-slate-300 mb-4">
                An index level is a ratio, not a price. On March 2, 2026 the JMI
                was set to 1,000. If the level reads 800 today, the
                members&apos; share prices, weighted the way the rules describe
                below, are worth 20% less than that day; at 1,200 they are worth
                20% more. The number on its own says nothing about any one
                company. It says what the group has done.
              </p>
              <p className="text-slate-300 mb-4">
                The four sub-indexes were set to 1,000 on the same day, so they
                are directly comparable: if JMI Gold reads 740 and JMI Copper
                860, copper juniors have held up better than gold juniors since
                March, whatever either metal&apos;s price has done. The{" "}
                <Link href="/indexes" className="text-gold-400 hover:underline">
                  index charts
                </Link>{" "}
                overlay the metal price so you can see when the shares and the
                commodity part company.
              </p>
              <p className="text-slate-300 mb-4">
                Three windows are reported on every index: the day, the month
                and since the base. A week&apos;s change appears in the{" "}
                <Link
                  href="/reports/weekly"
                  className="text-gold-400 hover:underline"
                >
                  weekly report
                </Link>{" "}
                with the best and worst member of the week named, which is
                usually the fastest way to learn what moved the number.
              </p>
            </section>

            <AskSocratesBlock
              guide="junior-mining-index"
              heading="Ask Socrates what the indexes say today"
              intro="Socrates can read the index levels, list the members and put any company beside its own index. Pick a question or write your own."
              prompts={SOCRATES_PROMPTS}
            />

            <section id="who-is-in" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Who is in, and who is not
              </h2>
              <p className="text-slate-300 mb-4">
                The universe is every public, active company in the{" "}
                <Link
                  href="/companies"
                  className="text-gold-400 hover:underline"
                >
                  company database
                </Link>{" "}
                with a listing on the TSX, the TSX Venture Exchange or the
                Canadian Securities Exchange and a ticker on record. Private
                companies, companies listed only abroad and companies that have
                been deactivated are out.
              </p>
              <p className="text-slate-300 mb-4">
                To enter at a review a company must pass four tests on the
                reference date:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-slate-100">Size.</strong> A market
                  capitalisation (last close times shares outstanding) between
                  C$5 million and C$500 million. The floor keeps out shells
                  whose price is noise; the ceiling keeps out the names that
                  have stopped being juniors.
                </li>
                <li>
                  <strong className="text-slate-100">Price.</strong> A close of
                  at least five cents. Below that a one-tick move is a 20% move,
                  and a cap-weighted index of such names measures spreads, not
                  value.
                </li>
                <li>
                  <strong className="text-slate-100">History.</strong> Sixty
                  daily closes on record, so a new listing has a quarter of
                  trading behind it before it can move the number.
                </li>
                <li>
                  <strong className="text-slate-100">Trading.</strong> A close
                  on twenty of the last thirty trading days. A name that does
                  not trade cannot be priced.
                </li>
              </ul>
              <p className="text-slate-300 mb-4">
                A member is held to looser bands to stay in: C$3 million to
                C$625 million, three cents, and ten of the last thirty days. The
                gap between the entry and the exit rules is deliberate. A
                company sitting on the C$500 million line would otherwise leave
                and re-enter every quarter, and each change costs the index a
                membership event.
              </p>
              <p className="text-slate-300 mb-4">
                A liquidity test (a median of at least C$10,000 traded a day
                over three months) is written into the rules and switches on for
                reviews from January 2027, when the site will hold enough volume
                history to apply it fairly.
              </p>
            </section>

            <section id="weighting" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Weighting, caps and the divisor
              </h2>
              <p className="text-slate-300 mb-4">
                Each member&apos;s weight is its market capitalisation as a
                share of the total, measured at the review. A C$300 million
                developer therefore counts thirty times a C$10 million explorer,
                which is how the market itself weighs them.
              </p>
              <p className="text-slate-300 mb-4">
                Uncapped, a handful of the largest names would be the whole
                index, so no company can exceed 10% of the master or 15% of a
                sub-index at a review. The weight above the cap is spread across
                the other members in proportion to their own capitalisations.
                Between reviews the weights drift with prices, as they do in
                every cap-weighted index, and are reset at the next review.
              </p>
              <p className="text-slate-300 mb-4">
                The level is the capped market value of the members divided by a
                number called the divisor. The divisor is the index&apos;s
                memory. Every time the membership changes, a share count is
                updated, a price is corrected or a stock is consolidated, the
                divisor is adjusted so that the level is the same the moment
                before and after the change. Only price moves change the level.
                Every divisor change is published as an event on the
                index&apos;s page.
              </p>
              <p className="text-slate-300 mb-4">
                Share counts come from the exchange&apos;s own figures,
                refreshed weekly, and a count that doubles or halves between
                refreshes is held for review rather than applied blindly. A
                price that jumps fivefold in a day is frozen at its last
                accepted value until it is explained, because in this sector
                such a print is more often a consolidation than a discovery.
              </p>
            </section>

            <section id="sub-indexes" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The four commodity sub-indexes
              </h2>
              <p className="text-slate-300 mb-4">
                Every member is assigned one commodity: the metal of its
                flagship project, or, with no flagship, the metal most of its
                projects target. Gold, silver, copper and lithium juniors form
                the four sub-indexes. Companies exploring for uranium, nickel,
                rare earths and the rest sit in the master index only, until one
                of those groups has enough eligible members to stand on its own.
              </p>
              <p className="text-slate-300 mb-4">
                A sub-index needs five members to be calculated and fifteen to
                be cap-weighted. Between five and fourteen it is equal-weighted,
                and the page says so, because with that few names one large
                company would otherwise be most of the number. JMI Lithium has
                been equal-weighted since launch for this reason.
              </p>
              <p className="text-slate-300 mb-4">
                The sub-indexes are the most useful part of the family when you
                are deciding where to look. If gold juniors have fallen 10% in a
                month while the gold price is flat, the market is selling the
                group, not the metal, and a gold junior&apos;s own decline over
                that month is mostly not about the company. If copper juniors
                are rising while the rest are not, that is the commodity the
                market is paying for.
              </p>
            </section>

            <section id="reviews" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Quarterly reviews and what changes between them
              </h2>
              <p className="text-slate-300 mb-4">
                The membership is reviewed four times a year. On the second
                Friday of March, June, September and December the rules are run
                on that day&apos;s data and a proposal is stored: who enters,
                who leaves, and whose commodity has changed. The proposal is
                applied after the close on the third Friday, and the new
                membership counts from the following Monday. The week between is
                the notice period.
              </p>
              <p className="text-slate-300 mb-4">
                Nothing is added between reviews. A company that lists in April
                waits for the June review, and then for the sixty-close rule.
                Members do leave between reviews when the reason is an event
                rather than a number: a delisting, a takeover that closes, a
                company that goes private or stops trading.
              </p>
              <p className="text-slate-300 mb-4">
                The next review dates and the stored proposal, once it exists,
                are on the{" "}
                <Link href="/indexes" className="text-gold-400 hover:underline">
                  indexes page
                </Link>
                . Every past change is listed under each index with its date and
                reason.
              </p>
            </section>

            <section id="how-to-use" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                How to use it when you are looking at one stock
              </h2>
              <p className="text-slate-300 mb-4">
                The index earns its keep on a company page. Every member&apos;s
                profile carries an <em>Against its index</em> table: the
                company&apos;s price return beside its own sub-index over one,
                three and six months and since the base date, with the
                difference. Read it before you read the news.
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-slate-100">
                    Stock down, index down the same:
                  </strong>{" "}
                  the sector is being sold. The company&apos;s story has not
                  changed; the price of exposure to it has. This is when the
                  checklist in{" "}
                  <Link
                    href="/guides/how-to-evaluate-junior-mining-stocks"
                    className="text-gold-400 hover:underline"
                  >
                    how to evaluate a junior mining stock
                  </Link>{" "}
                  matters most, because the names that survive a sector drawdown
                  are the ones with cash.
                </li>
                <li>
                  <strong className="text-slate-100">
                    Stock down, index flat or up:
                  </strong>{" "}
                  the move is the company&apos;s own. Look for the cause: a
                  financing at a discount, a drill result that disappointed,
                  insiders selling. The{" "}
                  <Link
                    href="/insiders"
                    className="text-gold-400 hover:underline"
                  >
                    insider activity
                  </Link>{" "}
                  board and the company&apos;s news archive usually hold it.
                </li>
                <li>
                  <strong className="text-slate-100">
                    Stock up, index down:
                  </strong>{" "}
                  the rarest and most interesting case. Either the market has
                  found something in the company or someone is promoting it.
                  Volume, who is buying and whether a release explains it tell
                  the two apart.
                </li>
              </ul>
              <p className="text-slate-300 mb-4">
                The weekly report names the best and worst member of each index
                for the week. A name on that list that you were not watching is
                worth ten minutes.
              </p>
            </section>

            <section id="what-it-is-not" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What it is not
              </h2>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-slate-100">Not investable.</strong>{" "}
                  There is no fund or product on it. It is a measuring stick.
                </li>
                <li>
                  <strong className="text-slate-100">Not advice.</strong> A
                  level, a change or a membership says nothing about whether any
                  company is worth buying.
                </li>
                <li>
                  <strong className="text-slate-100">
                    Not a total-return index.
                  </strong>{" "}
                  It tracks prices only. Juniors rarely pay dividends, so the
                  difference is small, but it exists.
                </li>
                <li>
                  <strong className="text-slate-100">
                    Not currency-adjusted.
                  </strong>{" "}
                  Everything is in Canadian dollars. A US investor&apos;s return
                  differs by the exchange rate.
                </li>
                <li>
                  <strong className="text-slate-100">
                    Not the whole sector.
                  </strong>{" "}
                  It covers the companies in this database, not every listing on
                  the three exchanges. Coverage grows as companies are added,
                  and additions wait for the next review.
                </li>
                <li>
                  <strong className="text-slate-100">Not restated.</strong> From
                  the go-live date of October 13, 2026 every published value
                  stands. Corrections are absorbed by the divisor from the day
                  they are made, not written back into history. The values
                  before that date were reconstructed and are marked as such on
                  the charts.
                </li>
              </ul>
              <p className="text-slate-300 mb-4">
                The full rule set, with every threshold, is on the{" "}
                <Link
                  href="/indexes/methodology"
                  className="text-gold-400 hover:underline"
                >
                  methodology page
                </Link>
                .
              </p>
            </section>

            <section id="faq" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Frequently asked questions
              </h2>
              {faqSchema.mainEntity.map((qa, i) => (
                <div key={i} className="mb-6">
                  <h3 className="text-xl font-semibold text-slate-100 mb-2">
                    {qa.name}
                  </h3>
                  <p className="text-slate-300">{qa.acceptedAnswer.text}</p>
                </div>
              ))}
            </section>

            <section className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">Related</h2>
              <ul className="space-y-3">
                <li>
                  <Link
                    href="/indexes"
                    className="text-gold-400 hover:underline"
                  >
                    The JMI indexes: charts, members and changes →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/indexes/methodology"
                    className="text-gold-400 hover:underline"
                  >
                    Index methodology: every rule and threshold →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/how-to-evaluate-junior-mining-stocks"
                    className="text-gold-400 hover:underline"
                  >
                    How to Evaluate a Junior Mining Stock →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/tsxv-mining-stocks"
                    className="text-gold-400 hover:underline"
                  >
                    TSXV Mining Stocks: How the Venture Exchange Works →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/metals"
                    className="text-gold-400 hover:underline"
                  >
                    Metal prices →
                  </Link>
                </li>
              </ul>
            </section>

            <AskSocratesBlock
              guide="junior-mining-index"
              prompts={SOCRATES_PROMPTS}
              compact
            />

            <RelatedResources
              slugs={["sector-pulse", "liquidity-screener"]}
              extra={[WEEKLY_REPORT, COMPANY_DATABASE]}
              intro="The index is the sector's number. These are where you take it apart:"
            />
          </article>
        </div>
      </div>
    </>
  );
}

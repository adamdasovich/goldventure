import type { Metadata } from "next";
import { routeModifiedIso, routeModifiedLong } from "@/lib/routeLastModified";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { AskSocratesBlock } from "@/components/guides/AskSocratesBlock";
import GuideAskRow from "@/components/guides/GuideAskRow";
import GuideFeed from "@/components/guides/GuideFeed";
import {
  RelatedResources,
  OPEN_FINANCINGS,
  COMPANY_DATABASE,
} from "@/components/guides/RelatedResources";
import { jsonLd } from "@/lib/jsonLd";
import { toolNameBothWays } from "@/app/investor-tools/tools";
import FlowThroughRecord from "@/components/guides/FlowThroughRecord";
import { FLOORS } from "@/lib/countFloors";

// The record section reads the financing table (FlowThroughRecord): six
// hours, FLOW_THROUGH_REVALIDATE. Next wants a literal here.
export const revalidate = 21600;

const CANONICAL =
  "https://juniorminingintelligence.com/guides/flow-through-shares-explained";

export const metadata: Metadata = {
  title: {
    absolute:
      "Flow-Through Shares in Canada: How They Work and Credits by Province",
  },
  description:
    "How flow-through shares work in Canada: the CEE deduction, the 15% and 30% federal credits, each province's credit, the premium and the four-month hold.",
  keywords: [
    "flow through shares canada",
    "what are flow-through shares in canada",
    "how flow-through shares work in canada",
    "what is flow through shares",
    "flow-through vs regular shares",
    "flow-through shares vs common shares",
    "when to choose flow-through shares",
    "where to buy flow-through shares",
    "flow-through vs traditional equity mining",
    "flow through investments",
    "mineral exploration tax credit",
    "critical mineral exploration tax credit",
    "canadian exploration expense",
    "ontario focused flow-through share tax credit",
    "bc mining flow-through share tax credit",
    "saskatchewan mineral exploration tax credit",
  ],
  openGraph: {
    title:
      "Flow-Through Shares in Canada: How They Work and Credits by Province",
    description:
      "The CEE deduction, the federal 15% and 30% credits and their dates, each province's credit, the premium and the four-month hold, with the rounds on file.",
    type: "article",
    url: CANONICAL,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Flow-Through Shares Explained",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title:
      "Flow-Through Shares in Canada: How They Work and Credits by Province",
    description:
      "CEE renunciation, the 15% METC and 30% CMETC, provincial credits, the premium, the hold period, and flow-through vs common shares.",
    images: ["/og-image.png"],
  },
  alternates: {
    canonical: CANONICAL,
  },
};

const articleSchema = {
  "@context": "https://schema.org",
  "@type": "Article",
  headline:
    "Flow-Through Shares in Canada: How They Work and Credits by Province",
  description:
    "What flow-through shares are, how Canadian Exploration Expense is renounced to investors, the federal 15% METC and 30% CMETC and their dates, the provincial credits, the premium and hold period, and the flow-through rounds on file.",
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
  datePublished: "2026-09-10",
  dateModified: routeModifiedIso("/guides/flow-through-shares-explained"),
  mainEntityOfPage: { "@type": "WebPage", "@id": CANONICAL },
  about: [
    { "@type": "Thing", name: "Flow-Through Shares" },
    { "@type": "Thing", name: "Mineral Exploration Tax Credit" },
    { "@type": "Thing", name: "Junior Mining Finance" },
  ],
  isPartOf: {
    "@type": "WebPage",
    "@id":
      "https://juniorminingintelligence.com/guides/how-junior-mining-companies-raise-money",
  },
};

const faqSchema = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: [
    {
      "@type": "Question",
      name: "What are flow-through shares in Canada?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Flow-through shares are common shares of a Canadian resource company sold under a special agreement that lets the company pass its exploration tax deductions to the investor. A junior explorer normally has no taxable income, so deductions for drilling and sampling are worthless to it. Under Canada's Income Tax Act it can instead 'renounce' those Canadian Exploration Expenses to the people who bought the shares, and they deduct the amount against their own income. Once the renunciation is done the shares are ordinary common shares in every other respect. Flow-through shares only exist in Canada and are the single largest source of grassroots exploration funding in the country.",
      },
    },
    {
      "@type": "Question",
      name: "How do flow-through shares work in Canada?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The company sells shares under a flow-through subscription agreement, usually at a premium to the market price. It commits to spend the proceeds on eligible Canadian exploration within the required window and to renounce those expenses to subscribers, which it reports on a T101 slip. The investor deducts the renounced CEE against income and, if the work qualifies, claims a federal credit of 15% under the Mineral Exploration Tax Credit or 30% under the Critical Mineral Exploration Tax Credit, plus any provincial credit. In exchange the adjusted cost base of the shares is deemed to be zero, so the full sale proceeds are a capital gain when the shares are eventually sold.",
      },
    },
    {
      "@type": "Question",
      name: "What is the difference between flow-through shares and common shares?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Once issued, a flow-through share is a common share. The difference is what happened at purchase. A common share bought on the exchange or in a hard-dollar placement is bought at or near market, carries a cost base equal to what you paid, and gives you no deduction. A flow-through share is bought at a premium, comes with a deduction and possibly a tax credit, and carries a cost base of zero. For the company, flow-through is cheaper capital because it raises more money per share issued. For the investor, it converts a fully deductible outlay into a future capital gain taxed at the lower inclusion rate.",
      },
    },
    {
      "@type": "Question",
      name: "When should you choose flow-through shares over regular shares?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Flow-through shares suit Canadian taxpayers in a high marginal bracket who already want exposure to a particular explorer and can hold through the four-month restricted period and the selling pressure that follows it. The deduction and credits are only valuable if you have enough Canadian taxable income to absorb them in the year of renunciation. If you are a non-resident, hold your investments inside an RRSP or TFSA, have a low income, or plan to trade the stock rather than hold it, the premium you pay over market is a cost with no offsetting benefit, and buying the common shares directly is usually the better choice.",
      },
    },
    {
      "@type": "Question",
      name: "Where can you buy flow-through shares?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "There are three routes. The first is participating in a company's private placement through a full-service broker or directly with the issuer, which usually requires you to qualify under a prospectus exemption such as accredited investor status. The second is a flow-through limited partnership or fund, which pools subscribers and buys flow-through shares across a basket of explorers; these are sold by brokers and typically have minimums in the low thousands of dollars. The third is responding to a company's financing announcement yourself. Our Open Financings page lists every junior mining raise currently accepting subscriptions, including the flow-through tranches.",
      },
    },
    {
      "@type": "Question",
      name: "Why do flow-through shares sell off after the four-month hold?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Many flow-through buyers, and nearly all flow-through limited partnerships, capture their return through the tax deduction rather than the stock. Once the four-month-and-a-day restricted period under Canadian securities rules expires, they are free to sell, and because their cost base is zero they are largely indifferent to the share price. That creates a predictable wave of supply in the weeks after the legend comes off, which is why the stock of a junior that raised heavily on flow-through often drifts lower four to six months later. Experienced investors call this the liquidity discount and time their own entries around it.",
      },
    },
    {
      "@type": "Question",
      name: "What is the Critical Mineral Exploration Tax Credit?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The Critical Mineral Exploration Tax Credit (CMETC) is a federal 30% non-refundable credit on eligible exploration expenses renounced to individual investors through flow-through shares, where the exploration targets minerals on Canada's specified critical minerals list. It is double the 15% Mineral Exploration Tax Credit that applies to other minerals such as gold, and it requires a qualified person to certify that the project is primarily targeting critical minerals. The two credits cannot be stacked on the same expense. Both apply to flow-through share agreements entered into on or before March 31, 2027, and the federal budget of November 5, 2026 proposes extending both to agreements entered into on or before March 31, 2032.",
      },
    },
    {
      "@type": "Question",
      name: "Which provinces add a flow-through tax credit?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Four provinces add a credit for flow-through money spent on exploration inside their borders, claimed by their own residents: British Columbia 20% (non-refundable), Saskatchewan 30% (non-refundable, raised from 10% on January 1, 2023), Manitoba 30% (non-refundable) and Ontario 5% (refundable, the Ontario Focused Flow-Through Share Tax Credit). Quebec's two additional 10% deductions, which let a Quebec investor deduct 120% of qualifying Quebec exploration, ended for flow-through shares issued after March 25, 2025. A provincial credit stacks on the federal deduction and the federal 15% or 30% credit.",
      },
    },
    {
      "@type": "Question",
      name: "How much more do flow-through shares cost than regular shares?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The premium is set by each deal, not by the tax code. In the rounds this site has on file that sold flow-through shares beside hard-dollar shares, or flow-through units beside hard-dollar units, over the 12 months to December 2026, the flow-through price was a median 20% above the hard-dollar price, and half of those rounds sat between about 12% and 40%. A few charged no premium at all. The guide's record section updates the figures from the financing table.",
      },
    },
  ],
};

/* Questions Socrates answers well from this guide's subject, written for
   the consolidated tools (one company's dossier, the screener, a release). */
const SOCRATES_PROMPTS = [
  {
    label: "Flow-through raises closed this month",
    prompt:
      "Which junior miners closed flow-through financings in the last 30 days, and at what price?",
  },
  {
    label: "Open financings with a flow-through tranche",
    prompt: "Which open financings right now include a flow-through tranche?",
  },
  {
    label: "Flow-through units with warrants",
    prompt:
      "Show me recent flow-through private placements that came with warrants, with the exercise price and term.",
  },
];

export default function FlowThroughSharesExplainedGuide() {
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
                <li className="text-slate-300">
                  Flow-Through Shares Explained
                </li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              Flow-Through Shares in Canada, Explained
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              How Canada&apos;s exploration tax incentive works for investors.
              What is renounced, what the 15% and 30% federal credits and each
              province&apos;s credit do, why you pay a premium, and what happens
              when the four-month hold ends.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>
                Updated:{" "}
                {routeModifiedLong("/guides/flow-through-shares-explained")}
              </span>
              <span>18 min read</span>
              <span>4,800 words</span>
            </div>
            <GuideAskRow
              guide="flow-through-shares-explained"
              topic="flow-through shares"
            />
          </div>
        </div>

        <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
          {/* 30-second answer */}
          <div className="bg-gradient-to-br from-gold-500/10 to-gold-500/5 border border-gold-500/30 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              The 30-second answer
            </h2>
            <p className="text-slate-200 mb-3">
              A flow-through share is a common share of a Canadian exploration
              company sold with a tax feature attached: the company{" "}
              <strong className="text-gold-400">
                renounces its exploration deductions to you
              </strong>
              , and you deduct them against your own income.
            </p>
            <ul className="list-disc pl-6 space-y-1 text-slate-200">
              <li>
                <strong>You get:</strong> a deduction for the full amount
                invested, plus a federal credit of 15% (most minerals) or 30%
                (critical minerals) on agreements signed by March 31, 2027 (the
                November 2026 budget proposes 2032), plus a provincial credit of
                20% to 30% in British Columbia, Saskatchewan and Manitoba, or 5%
                in Ontario.
              </li>
              <li>
                <strong>You give up:</strong> you pay a premium over market,
                hold for four months, and your cost base becomes zero, so the
                entire sale price is a capital gain later.
              </li>
              <li>
                <strong>The company gets:</strong> more money per share issued
                than a regular placement, which is why juniors lean on it.
              </li>
            </ul>
            <p className="text-slate-300 mt-3 mb-0 text-sm">
              Best suited to high-income Canadian taxpayers who already want the
              stock. Of little or no use to non-residents, registered accounts,
              or low-income investors. This guide is general information, not
              tax advice; rates and dates are as of December 2026 and change, so
              check current CRA and provincial rules before you subscribe.
            </p>
          </div>

          <p className="text-slate-300 mb-8 leading-relaxed">
            This piece is a focused deep-dive on flow-through. For the wider
            picture of the financing ladder a junior climbs, from seed rounds to
            bought deals and streaming, see our pillar guide on{" "}
            <Link
              href="/guides/how-junior-mining-companies-raise-money"
              className="text-gold-400 hover:underline"
            >
              How Junior Mining Companies Raise Money
            </Link>
            . For the mechanics of the placement itself, and the warrants that
            usually ride along with the hard-dollar tranche, see{" "}
            <Link
              href="/guides/private-placements-and-warrants"
              className="text-gold-400 hover:underline"
            >
              Private Placements and Warrants
            </Link>
            .
          </p>

          {/* Table of contents */}
          <div className="bg-slate-800 border border-slate-700 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              In this guide
            </h2>
            <ol className="list-decimal pl-6 space-y-1 text-slate-300">
              <li>
                <a
                  href="#what-are-flow-through-shares"
                  className="hover:text-gold-400"
                >
                  What are flow-through shares in Canada?
                </a>
              </li>
              <li>
                <a
                  href="#how-flow-through-shares-work"
                  className="hover:text-gold-400"
                >
                  How flow-through shares work in Canada
                </a>
              </li>
              <li>
                <a href="#cee-vs-cde" className="hover:text-gold-400">
                  CEE vs CDE in plain terms
                </a>
              </li>
              <li>
                <a href="#tax-credits" className="hover:text-gold-400">
                  The 15% METC, the 30% CMETC, and the credits province by
                  province
                </a>
              </li>
              <li>
                <a href="#premium-and-hold" className="hover:text-gold-400">
                  The premium and the four-month hold
                </a>
              </li>
              <li>
                <a href="#in-the-record" className="hover:text-gold-400">
                  Flow-through in the record: the last 12 months
                </a>
              </li>
              <li>
                <a href="#liquidity-discount" className="hover:text-gold-400">
                  The liquidity discount
                </a>
              </li>
              <li>
                <a
                  href="#flow-through-vs-common-shares"
                  className="hover:text-gold-400"
                >
                  Flow-through vs common shares
                </a>
              </li>
              <li>
                <a href="#when-to-choose" className="hover:text-gold-400">
                  When to choose flow-through shares, and when not to
                </a>
              </li>
              <li>
                <a href="#charity-flow-through" className="hover:text-gold-400">
                  Charity flow-through structures
                </a>
              </li>
              <li>
                <a href="#where-to-buy" className="hover:text-gold-400">
                  Where to buy flow-through shares
                </a>
              </li>
              <li>
                <a
                  href="#reading-an-announcement"
                  className="hover:text-gold-400"
                >
                  How to read a flow-through announcement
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
            {/* Section 1 */}
            <section id="what-are-flow-through-shares" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What are flow-through shares in Canada?
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Start with the problem the mechanism solves. A junior
                exploration company spends money on geologists, drills, assays
                and helicopters, and earns nothing. Every dollar it spends on
                exploration is a legitimate business expense that Canada&apos;s
                tax code lets it deduct, but a deduction is only worth something
                to a taxpayer with income to shelter. A company with no revenue
                simply accumulates tax pools it may never use. Meanwhile the
                people funding that company, its shareholders, often do have
                income they would like to shelter.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A{" "}
                <Link
                  href="/glossary/flow-through-shares"
                  className="text-gold-400 hover:underline"
                >
                  flow-through share
                </Link>{" "}
                moves the deduction from the party that cannot use it to the
                party that can. Under the Income Tax Act, a &quot;principal
                business corporation&quot; engaged in mining, oil and gas, or
                certain renewable projects can sell shares under a flow-through
                share agreement. The company agrees to spend the money on
                eligible exploration and then to <em>renounce</em> those
                expenses to the subscriber. Renouncing means the company gives
                up its right to deduct the expense, and the investor acquires
                that right instead, as if they had drilled the holes themselves.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                So what is a flow-through share, mechanically? It is an ordinary
                common share. There is no separate class, no different voting
                right, no preference on liquidation. The only thing that
                distinguishes it from the share trading on the exchange is the
                contract under which it was sold and the tax consequences that
                contract triggers. Once the renunciation is filed and the resale
                restriction expires, a flow-through share is indistinguishable
                from any other share in the float.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The policy goal is straightforward. Canada wants grassroots
                exploration to happen on Canadian ground, exploration is the
                riskiest and least fundable stage of the mining cycle, and the
                government is willing to forgo tax revenue to keep drills
                turning. The mechanism has existed in one form or another since
                the 1950s and, together with the credits described below, is the
                reason a large share of the exploration dollars raised on the
                TSX Venture Exchange every year are flow-through dollars.
              </p>
            </section>

            <AskSocratesBlock
              guide="flow-through-shares-explained"
              feed={<GuideFeed kind="flow_through" />}
              heading="See flow-through deals in the record"
              prompts={SOCRATES_PROMPTS}
            />

            {/* Section 2 */}
            <section id="how-flow-through-shares-work" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                How flow-through shares work in Canada, step by step
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The sequence runs the same way for a $500,000 raise by a
                two-person explorer and a $20 million raise by a well-followed
                developer.
              </p>
              <ol className="list-decimal pl-6 space-y-3 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    The company announces a placement.
                  </strong>{" "}
                  It may be entirely flow-through or, more often, a mix of
                  flow-through shares and &quot;hard-dollar&quot; units. The
                  announcement states the price of each, how many are being
                  sold, and what the flow-through proceeds will be spent on.
                </li>
                <li>
                  <strong className="text-gold-400">
                    You sign a flow-through subscription agreement.
                  </strong>{" "}
                  This is a longer document than a standard one because it
                  contains the company&apos;s covenant to incur and renounce
                  eligible expenses by a set date, and usually an indemnity if
                  it fails. Our{" "}
                  <Link
                    href="/financial-hub/subscription-agreements-guide"
                    className="text-gold-400 hover:underline"
                  >
                    subscription agreements guide
                  </Link>{" "}
                  walks through the clauses.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The company spends the money on eligible exploration.
                  </strong>{" "}
                  The rules allow a &quot;look-back&quot;: under the general
                  rule the company can renounce expenses effective December 31
                  of the year the agreement was signed as long as the money is
                  spent by the end of the following calendar year. That is why
                  so many flow-through raises close in the fourth quarter.
                  Investors want the deduction in the current tax year; the
                  company gets a year to do the work.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The company renounces the expenses and files with CRA.
                  </strong>{" "}
                  You receive a T101 slip (or, for a limited partnership, a
                  T5013) showing the amount of Canadian Exploration Expense
                  renounced to you and the portion eligible for the federal
                  credit.
                </li>
                <li>
                  <strong className="text-gold-400">
                    You claim the deduction and the credits on your return.
                  </strong>{" "}
                  The CEE is deducted from income. The credit, if the work
                  qualifies, reduces tax payable. Your adjusted cost base in the
                  shares is deemed to be nil.
                </li>
                <li>
                  <strong className="text-gold-400">
                    You hold four months, then decide.
                  </strong>{" "}
                  The shares carry a resale legend for four months and a day.
                  After that they are free trading and, if you sell, the whole
                  proceeds are a capital gain because your cost base is zero.
                </li>
              </ol>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Two details deserve emphasis. First, the deduction is only as
                good as the company&apos;s compliance. If it fails to spend the
                money on eligible work, or spends it late, CRA can deny or
                reduce the renunciation, and the company faces penalty tax under
                Part XII.6 of the Act. The indemnity in the subscription
                agreement exists for that reason, though an indemnity from a
                company that ran out of money is of limited comfort. Second, the
                look-back rule means you deduct in one year money that is spent
                in the next. It is the timing feature, more than the deduction
                itself, that makes December flow-through financings a fixture of
                the junior calendar.
              </p>
            </section>

            {/* Section 3 */}
            <section id="cee-vs-cde" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                CEE vs CDE in plain terms
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The Act sorts resource spending into pools, and two of them
                matter here.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                <strong className="text-gold-400">
                  Canadian Exploration Expense (CEE)
                </strong>{" "}
                is money spent to find out whether a mineral resource exists:
                prospecting, geological and geophysical surveys, geochemical
                sampling, trenching, and drilling before a decision to build a
                mine. CEE is deductible at 100% in the year incurred. This is
                the pool that flow-through shares are built around, and it is
                the only pool that can earn the federal exploration credits.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                <strong className="text-gold-400">
                  Canadian Development Expense (CDE)
                </strong>{" "}
                is money spent to bring a known resource toward production:
                sinking a shaft, driving a decline, acquiring a mineral
                property, and, since the rules were tightened in the last
                decade, most pre-production mine development that used to be
                treated as CEE. CDE is deductible on a declining-balance basis,
                30% a year, rather than all at once. CDE can also be renounced
                through flow-through shares, but it cannot earn the exploration
                credits, and because the deduction is spread over years it is
                worth considerably less to an investor.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The practical point for a reader of financing announcements: a
                flow-through raise by a grassroots explorer is almost always CEE
                and is often eligible for a credit. A flow-through raise by a
                company that is building a mine may be renouncing CDE, with a
                slower deduction and no credit. The announcement should say
                which, and the difference changes the after-tax math materially.
                Where the announcement is vague, the expense type is the first
                question to ask the company.
              </p>
            </section>

            {/* Section 4 */}
            <section id="tax-credits" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The 15% METC, the 30% CMETC, and the credits province by
                province
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The deduction alone would make flow-through attractive. The
                credits layered on top are what make it the most tax-efficient
                equity purchase available to a Canadian individual.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                The federal Mineral Exploration Tax Credit (15%)
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The METC is a non-refundable federal credit equal to 15% of
                eligible &quot;flow-through mining expenditures&quot; renounced
                to an individual. Eligible spending is, broadly, grassroots
                surface exploration in Canada: work to determine the existence,
                location, extent or quality of a mineral resource, as opposed to
                work on an existing mine. It is available to individuals and to
                individuals investing through partnerships, not to corporations.
                Introduced as a temporary measure in 2000, it has been extended
                repeatedly, usually a year or two at a time, and each extension
                comes with a new expiry date for the agreements that qualify.
                The federal budget of November 2025 renewed it for flow-through
                share agreements entered into on or before March 31, 2027, and
                the budget of November 5, 2026 proposes a five-year extension,
                to agreements entered into on or before March 31, 2032.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                The Critical Mineral Exploration Tax Credit (30%)
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Introduced in the 2022 federal budget, the CMETC doubles the
                rate to 30% for exploration that primarily targets minerals on
                Canada&apos;s specified list: copper, nickel, lithium (lithium
                from brines since 2023), cobalt, graphite, rare earth elements,
                scandium, titanium, gallium, vanadium, tellurium, magnesium,
                zinc, the platinum group metals and uranium. The November 2025
                budget added bismuth, cesium, chromium, fluorspar, germanium,
                indium, manganese, molybdenum, niobium, tantalum, tin and
                tungsten for agreements entered into after November 4, 2025, and
                the November 2026 budget proposes antimony. Gold and silver are
                not on the list, so a gold explorer&apos;s flow-through earns
                the 15% METC. To qualify, a qualified person under NI 43-101
                must certify that the project is reasonably expected to be
                primarily a{" "}
                <Link
                  href="/glossary/critical-minerals"
                  className="text-gold-400 hover:underline"
                >
                  critical minerals
                </Link>{" "}
                project. An investor cannot claim both the METC and the CMETC on
                the same dollar of expense. The CMETC runs to the same date as
                the METC, agreements entered into on or before March 31, 2027,
                and the November 2026 budget proposes the same extension to
                March 31, 2032. If you want to see which explorers are
                positioned for the higher credit, our{" "}
                <Link
                  href="/companies/commodity/critical-minerals"
                  className="text-gold-400 hover:underline"
                >
                  critical minerals company list
                </Link>{" "}
                is the place to start.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                Provincial credits, province by province
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Four provinces add a credit of their own for flow-through money
                spent on exploration inside their borders, claimed by their own
                residents on top of the federal deduction and credit. The work
                has to be in the province, and the investor generally has to
                live there at the end of the year. As of December 2026:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    British Columbia, 20%, non-refundable.
                  </strong>{" "}
                  The B.C. mining flow-through share tax credit, on B.C.
                  flow-through mining expenditures renounced to a B.C. resident.
                  Made permanent in 2019, after years of annual renewals.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Saskatchewan, 30%, non-refundable.
                  </strong>{" "}
                  The Saskatchewan Mineral Exploration Tax Credit, raised from
                  10% to 30% on January 1, 2023. With the federal credit, a
                  Saskatchewan investor&apos;s credits come to 45% (METC) or 60%
                  (CMETC) of the amount renounced, before the deduction.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Manitoba, 30%, non-refundable.
                  </strong>{" "}
                  The Manitoba Mineral Exploration Tax Credit, on exploration in
                  Manitoba; the province has made it permanent.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Ontario, 5%, refundable.
                  </strong>{" "}
                  The Ontario Focused Flow-Through Share Tax Credit, on eligible
                  Ontario exploration expenses: C$50 on each C$1,000 renounced.
                  Small, but refundable, so it is paid even to an investor with
                  no Ontario tax left to pay.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Quebec: the extra deductions have ended.
                  </strong>{" "}
                  Quebec had let its residents deduct up to 120% of qualifying
                  Quebec exploration through two additional 10% deductions. The
                  2025-26 Quebec budget ended both for flow-through shares
                  issued after March 25, 2025, with transitional rules for
                  offerings already under way.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Other provinces and the territories add no credit of their own:
                a resident there gets the federal deduction and credit only,
                wherever the work is done. The definition of eligible spending
                is not always identical to the federal one, and the rates and
                end dates above are the provinces&apos; to change.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Because the federal and provincial credits are combined with a
                deduction at a high marginal rate, the after-tax cost of a
                flow-through subscription to a top-bracket investor in a
                generous province can fall well below half of the cash invested,
                and in the best combinations lower still. Precisely how far
                depends on the province, the mineral, the year and the
                investor&apos;s own bracket, and every one of those inputs
                moves. Check the current federal rules on the CRA website and
                the relevant provincial ministry before assuming any rate, and
                keep in mind that a credit received reduces the cost base of the
                shares to nil and that alternative minimum tax can claw some of
                the benefit back in the year of the claim.
              </p>
              <div className="bg-slate-800 border-l-4 border-gold-500 p-5 my-6">
                <h3 className="text-base font-bold text-gold-400 mb-2">
                  Worked illustration
                </h3>
                <p className="text-slate-300 mb-0 text-sm">
                  An investor in a 50% combined marginal bracket subscribes
                  $10,000 to a gold explorer&apos;s flow-through tranche. The
                  CEE deduction is worth roughly $5,000. The 15% METC is worth
                  $1,500 and, being a credit that is itself brought back into
                  income the following year, nets somewhat less. Before any
                  provincial credit, the after-tax cost of the $10,000 position
                  is in the region of $3,500 to $4,000. Had the project been a
                  qualifying critical minerals target, the 30% CMETC would take
                  a further $1,500 off. These figures are illustrative only and
                  ignore AMT, the eventual capital gain, and the premium paid
                  over market.
                </p>
              </div>
            </section>

            {/* Section 5 */}
            <section id="premium-and-hold" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The premium and the four-month hold
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Nothing in the tax code requires flow-through shares to be
                priced above market. The market does that on its own. Because
                the buyer receives a deduction the company does not value and a
                credit the company cannot use, the buyer is willing to pay more
                per share than a hard-dollar buyer would, and the company
                captures part of that willingness as a higher issue price. The
                gap is the <strong className="text-gold-400">premium</strong>.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Premiums vary with the tax environment and the company. A junior
                with a hot drill program and critical minerals eligibility can
                command a premium of 30% or more over the market price,
                sometimes with no warrant attached. A junior raising in a weak
                tape may sell flow-through at a premium of 10% or less and still
                have to include a half warrant. The same raise will often price
                the hard-dollar units at a discount to market. The distance
                between the two prices is a direct read on how much of the tax
                benefit the company was able to capture for itself, and it is
                one of the more useful signals in a financing announcement.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The second cost is time. Securities sold by private placement in
                Canada are subject to a restricted period under National
                Instrument 45-102 of four months plus one day from the closing
                date, during which the shares cannot be resold on the exchange.
                That is the same hold that applies to a hard-dollar{" "}
                <Link
                  href="/glossary/private-placement"
                  className="text-gold-400 hover:underline"
                >
                  private placement
                </Link>
                , but it matters more for flow-through because the buyer has
                already paid up and often has no warrant to soften a decline.
                Four months is long enough for a junior to release two sets of
                assays, run out of money, or both. The premium you paid in
                October can look very different by the time the legend comes off
                in February.
              </p>
            </section>

            <FlowThroughRecord />

            {/* Section 6 */}
            <section id="liquidity-discount" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The liquidity discount: why flow-through paper sells off after
                the hold
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                If you have watched a junior drift lower for no visible reason
                in the fourth or fifth month after a large financing, you have
                seen the liquidity discount at work. It is the least understood
                part of flow-through and the one that most often costs new
                investors money.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Consider who buys flow-through. A meaningful share of the money
                comes from flow-through limited partnerships whose business
                model is to deliver the tax deduction to their unitholders,
                collect a fee, and convert the portfolio to cash or to a mutual
                fund on a fixed schedule. Another share comes from individuals
                who wanted the deduction more than they wanted the stock. Both
                groups have a cost base of zero, both have already banked most
                of their return through the tax system, and both are free to
                sell the day the four-month legend expires. A partnership that
                bought at a 25% premium and can sell at a 25% discount to that
                price has still done well for its investors on an after-tax
                basis. The stock price is almost incidental to it.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The result is a predictable overhang. Shares that were issued at
                a premium reach the market en masse with holders who are
                indifferent to price, and the stock trades down until enough
                fundamental buyers absorb the supply. Investors who follow
                juniors closely track the closing dates of flow-through raises
                for exactly this reason. Our{" "}
                <Link
                  href="/investor-tools/dilution-tracker"
                  className="text-gold-400 hover:underline"
                >
                  dilution tracker
                </Link>{" "}
                shows when each company&apos;s recent placements were issued and
                therefore when their restricted periods end, and the{" "}
                <Link
                  href="/closed-financings"
                  className="text-gold-400 hover:underline"
                >
                  closed financings database
                </Link>{" "}
                records the size, price and structure of every completed raise
                so that you can judge how large the overhang will be.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Two things follow. If you are a flow-through subscriber, do not
                assume you will be able to exit at your entry price after four
                months; plan to hold through the overhang or to accept the
                discount as part of the cost. If you are a common shareholder,
                or a prospective one, the window after a large flow-through
                raise frees up is frequently the cheapest entry a junior will
                offer between discoveries.
              </p>
            </section>

            {/* Section 7 */}
            <section id="flow-through-vs-common-shares" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Flow-through vs common shares: both sides of the trade
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                &quot;Flow-through vs regular shares&quot; is the question most
                readers arrive with, and the honest answer is that it depends on
                which side of the transaction you are on. The same feature that
                is an advantage to the issuer is a cost to a certain kind of
                buyer.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                From the company&apos;s side
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Juniors love flow-through because it is cheaper capital. Every
                share issued dilutes existing holders, and flow-through raises
                more money per share issued than a hard-dollar placement at a
                discount. A company selling one million flow-through shares at a
                25% premium raises roughly 40% more than it would selling the
                same million hard-dollar shares at a 10% discount, and it can
                often do so without attaching a warrant that would dilute
                holders again later. The company gives up nothing it values,
                since its own tax pools are unusable, and in a weak market
                flow-through is frequently the only tranche that fills. The only
                real constraints are that the money must be spent on eligible
                Canadian exploration, not on salaries, marketing or foreign
                projects, and that the spending clock is running.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                From the investor&apos;s side
              </h3>
              <div className="overflow-x-auto mb-6">
                <table className="w-full border border-slate-700 text-slate-300 text-sm">
                  <thead className="bg-slate-800">
                    <tr>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Feature
                      </th>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Flow-through shares
                      </th>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Common shares (market or hard-dollar placement)
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        Purchase price
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Premium to market, often 10-30%+
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        At market, or at a discount in a placement
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        Tax deduction
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        100% of CEE renounced, deductible against income
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        None
                      </td>
                    </tr>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        Federal credit
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        15% METC or 30% CMETC on eligible spending
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        None
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        Adjusted cost base
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Deemed nil; entire sale proceeds are a capital gain
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        What you paid; only the gain above cost is taxed
                      </td>
                    </tr>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        Warrants
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Often none, or a half warrant
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Placement units usually carry a full or half warrant
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        Hold period
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Four months and a day
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        None on the exchange; four months and a day in a
                        placement
                      </td>
                    </tr>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        Who benefits most
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        High-bracket Canadian taxpayers in taxable accounts
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Everyone else, including registered accounts and
                        non-residents
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The deemed-nil cost base is the part that surprises people. With
                a common share you are taxed only on the increase in value. With
                a flow-through share you have already deducted the purchase
                price, so the government treats every dollar you get back as
                profit. Because capital gains are included in income at a
                fraction of their value, half at the time of writing, while the
                deduction came off income in full, you still come out well
                ahead. You are converting a fully deductible outlay into a
                partially taxable gain, and deferring the tax on that gain until
                you choose to sell. That conversion, not the credit, is the core
                of the flow-through vs traditional equity comparison in mining.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The trade-off is the premium and the absence of a warrant. A
                hard-dollar unit bought at a discount with a full{" "}
                <Link
                  href="/glossary/warrant"
                  className="text-gold-400 hover:underline"
                >
                  warrant
                </Link>{" "}
                gives you a cheaper entry and a second bite if the stock runs. A
                flow-through share gives you a tax result that is largely locked
                in on the day you subscribe, regardless of what the stock does
                afterwards. Which is better depends on your bracket and your
                conviction in the company, which is the subject of the next
                section.
              </p>
            </section>

            {/* Section 8 */}
            <section id="when-to-choose" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                When to choose flow-through shares, and when not to
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Flow-through is a tool for a specific investor. It suits you if
                most of the following are true.
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    You are a Canadian resident paying tax at a high marginal
                    rate.
                  </strong>{" "}
                  The deduction is worth your marginal rate times the amount
                  invested. At the top bracket in most provinces that is over
                  half. At a low bracket it may not cover the premium.
                </li>
                <li>
                  <strong className="text-gold-400">
                    You are investing from a taxable account.
                  </strong>{" "}
                  Flow-through shares held in an RRSP, TFSA or other registered
                  plan produce no deduction, because the plan does not pay tax.
                  You would be paying a premium for nothing.
                </li>
                <li>
                  <strong className="text-gold-400">
                    You already want to own the company.
                  </strong>{" "}
                  The tax benefit reduces the cost of a position; it does not
                  make a bad explorer a good one. Run the company through the
                  same process you would use for any junior, and let the tax
                  outcome be the bonus rather than the thesis.
                </li>
                <li>
                  <strong className="text-gold-400">
                    You can hold through the four-month legend and the selling
                    that follows.
                  </strong>{" "}
                  If you need the money back in six months, the liquidity
                  discount is likely to eat a large part of the benefit.
                </li>
                <li>
                  <strong className="text-gold-400">
                    You have income this year that you want to shelter.
                  </strong>{" "}
                  A bonus, a business sale, a large capital gain elsewhere. The
                  look-back rule lets you deduct in the current year money the
                  company spends next year, which is why so much flow-through is
                  bought in December.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                It does not suit you, and you should buy the common shares
                instead or not at all, if you are a non-resident of Canada with
                no Canadian taxable income, if the investment would sit inside a
                registered account, if your income is low enough that the
                deduction is worth less than the premium, or if you intend to
                trade the position rather than hold it. Corporations can
                subscribe for flow-through shares and receive the CEE deduction
                but cannot claim the METC or CMETC, which removes a large part
                of the appeal. Anyone near the threshold for alternative minimum
                tax should model the year before subscribing, since a large
                flow-through deduction is exactly the kind of preference item
                AMT is designed to catch.
              </p>
            </section>

            {/* Section 9 */}
            <section id="charity-flow-through" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Charity flow-through structures
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A large part of the flow-through market is now sold through what
                the industry calls charity or donation flow-through. The
                structure has three parties. A donor subscribes for flow-through
                shares and receives the CEE deduction and credits in the usual
                way. The donor then immediately donates the shares to a
                registered charity and receives a donation tax credit for their
                fair market value. The charity, which has no use for illiquid
                junior mining paper, sells the shares the same day to a
                pre-arranged liquidity provider at a discount, and keeps the
                cash.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Stacked together, the exploration deduction, the federal and
                provincial credits and the donation credit can bring the
                donor&apos;s after-tax cost of a gift down to a small fraction
                of the amount the charity receives. The rules were tightened in
                2011 so that the capital gain exemption on donated shares does
                not apply to the portion of the gain below the donor&apos;s
                original cost, which reduced but did not eliminate the benefit.
                The structure is arranged by specialist firms, involves several
                agreements signed in sequence, and is used by high-net-worth
                Canadians who would be making the donation anyway. From the
                explorer&apos;s point of view it is simply a flow-through
                financing with a very reliable buyer; from the market&apos;s
                point of view, the liquidity provider is a seller from day one
                of the free-trading period, which adds to the overhang described
                above.
              </p>
            </section>

            {/* Section 10 */}
            <section id="where-to-buy" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Where to buy flow-through shares
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                You cannot buy flow-through shares on the exchange. Once a share
                is trading it is a common share, and the deduction went to
                whoever subscribed for it. Flow-through is bought at issue, and
                there are three routes in.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                1. Private placement participation through a broker
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Full-service brokerages that work in the resource space are
                offered allocations in placements by the issuer or the agent
                running the deal, and pass them on to clients who qualify.
                Qualifying usually means meeting a prospectus exemption under
                National Instrument 45-106, of which the most common is{" "}
                <Link
                  href="/glossary/accredited-investor"
                  className="text-gold-400 hover:underline"
                >
                  accredited investor
                </Link>{" "}
                status: broadly, an individual with net financial assets above
                $1 million, net assets above $5 million, or income above
                $200,000 (or $300,000 with a spouse) in each of the last two
                years with a reasonable expectation of the same this year. Other
                exemptions exist, including a minimum-investment exemption, the
                offering memorandum exemption, and the{" "}
                <Link
                  href="/guides/life-offerings-explained"
                  className="text-gold-400 hover:underline"
                >
                  listed issuer financing exemption
                </Link>{" "}
                introduced in 2022 that lets eligible listed companies sell
                freely tradeable shares to retail investors under a short
                disclosure document. Whether a given flow-through tranche is
                available under one of those routes is up to the issuer and the
                agent.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                2. Flow-through limited partnerships and funds
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A flow-through limited partnership raises money from
                individuals, typically with a minimum in the low thousands of
                dollars and sold through advisors under a prospectus, and
                subscribes for flow-through shares across a basket of explorers.
                The deduction and credits flow to unitholders on a T5013 slip.
                After a set period, commonly one to two years, the partnership
                rolls into a mutual fund on a tax-deferred basis or liquidates.
                The advantage is diversification and no need for accredited
                status; the disadvantages are fees, no control over which
                companies are bought, and the partnership&apos;s own selling
                schedule, which is a large part of the liquidity discount
                discussed above. Flow through investments of this kind are the
                way most Canadians who own flow-through own it.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                3. Directly from the company
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Every financing begins with a news release, and smaller
                placements are frequently filled by the company&apos;s own
                shareholders and contacts without a broker in the middle.
                Reading the release, contacting investor relations and signing a
                subscription agreement is a normal way to participate, provided
                you qualify under an exemption. Our{" "}
                <Link
                  href="/open-financings"
                  className="text-gold-400 hover:underline"
                >
                  open financings page
                </Link>{" "}
                lists every junior mining raise currently accepting
                subscriptions, flags which tranches are flow-through, and lets
                you register the amount you want through the company&apos;s
                profile. The{" "}
                <Link
                  href="/reports/financings"
                  className="text-gold-400 hover:underline"
                >
                  financings report
                </Link>{" "}
                tracks what has been announced and closed across the sector week
                by week, and the{" "}
                <Link
                  href="/investor-tools/financing-flow"
                  className="text-gold-400 hover:underline"
                >
                  financing flow tool
                </Link>{" "}
                shows where flow-through money has been concentrating by
                commodity and by province, which is a reasonable proxy for where
                the credits are most generous.
              </p>
            </section>

            {/* Section 11 */}
            <section id="reading-an-announcement" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                How to read a flow-through announcement
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A typical release reads something like: &quot;The Company
                announces a non-brokered private placement of up to 4,000,000
                flow-through shares at $0.30 per share and up to 5,000,000 units
                at $0.22 per unit, each unit consisting of one common share and
                one-half of one warrant exercisable at $0.35 for 24 months, for
                aggregate gross proceeds of up to $2,300,000. The gross proceeds
                from the flow-through shares will be used for Canadian
                Exploration Expenses that qualify as flow-through mining
                expenditures on the Company&apos;s properties in Ontario.&quot;
                Here is what to pull out of it.
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    Flow-through price vs hard-dollar price.
                  </strong>{" "}
                  Here $0.30 against $0.22, a 36% premium of the flow-through
                  over the unit price. Compare both with the closing price
                  before the announcement. A wide gap tells you the company was
                  able to charge fully for the tax benefit; a narrow one tells
                  you it could not.
                </li>
                <li>
                  <strong className="text-gold-400">Warrants.</strong> The units
                  carry a half warrant; the flow-through shares carry none. That
                  is normal, and it is a real difference in what each buyer gets
                  for the money.
                </li>
                <li>
                  <strong className="text-gold-400">
                    &quot;Flow-through mining expenditures.&quot;
                  </strong>{" "}
                  That phrase, rather than plain CEE, signals the spending is
                  intended to qualify for the METC. If the release says
                  &quot;critical mineral flow-through shares&quot; or cites the
                  CMETC, the company is asserting the 30% rate; ask whether the
                  qualified person&apos;s certification is in hand.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Province and property.
                  </strong>{" "}
                  Determines which provincial credit, if any, stacks on top.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Size relative to the float.
                  </strong>{" "}
                  Nine million new shares against, say, 60 million outstanding
                  is 15% dilution, and four million of those will arrive on the
                  market in a single block four months after closing. Our{" "}
                  <Link
                    href="/investor-tools/dilution-tracker"
                    className="text-gold-400 hover:underline"
                  >
                    dilution tracker
                  </Link>{" "}
                  does the arithmetic across every placement a company has done.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Finder&apos;s fees and insider participation.
                  </strong>{" "}
                  Usually further down. Insiders buying the flow-through tranche
                  is a mild positive; insiders confined to the cheaper unit
                  tranche while outsiders take the premium paper is worth
                  noticing.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                None of this replaces the fundamental work. A flow-through
                subscription is still a bet on a drill program, a management
                team and a jurisdiction, and the tax result only improves the
                odds; it does not change what is in the ground. Use the same
                checklist you would apply to any explorer, and browse the
                financing history on any profile in our{" "}
                <Link
                  href="/companies"
                  className="text-gold-400 hover:underline"
                >
                  company database
                </Link>{" "}
                to see how a company has treated its flow-through subscribers in
                previous rounds. Nothing on this page is tax advice; before
                subscribing, confirm the current credit rates, sunset dates and
                eligibility rules with the CRA, the relevant province, and your
                own accountant.
              </p>
            </section>

            {/* CTA */}
            <section className="mb-16">
              <div className="bg-gradient-to-br from-gold-500/10 to-amber-500/10 border border-gold-500/30 rounded-xl p-8">
                <h2 className="text-2xl font-bold text-gold-400 mb-3">
                  Keep going
                </h2>
                <p className="text-slate-300 mb-4">
                  Flow-through is one rung on the financing ladder. Seed rounds,
                  brokered and non-brokered placements, bought deals, royalties
                  and streams each carry their own dilution and their own signal
                  about what management expects next. The pillar guide covers
                  the whole ladder.
                </p>
                <Link
                  href="/guides/how-junior-mining-companies-raise-money"
                  className="inline-flex items-center gap-2 bg-gold-500 hover:bg-gold-400 text-slate-900 font-bold px-6 py-3 rounded-lg transition-colors"
                >
                  Read: How Junior Mining Companies Raise Money →
                </Link>
              </div>
            </section>

            {/* FAQ */}
            <section id="faq" className="mb-16">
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

            {/* Related */}
            <section className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">Related</h2>
              <ul className="space-y-3">
                <li>
                  <Link
                    href="/guides/how-to-evaluate-junior-mining-stocks"
                    className="text-gold-400 hover:underline"
                  >
                    How to Evaluate a Junior Mining Stock: a 10-point checklist
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/how-junior-mining-companies-raise-money"
                    className="text-gold-400 hover:underline"
                  >
                    How Junior Mining Companies Raise Money (Pillar Guide) →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/private-placements-and-warrants"
                    className="text-gold-400 hover:underline"
                  >
                    Private Placements and Warrants →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/financial-hub/subscription-agreements-guide"
                    className="text-gold-400 hover:underline"
                  >
                    Subscription Agreements Guide →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/companies/commodity/critical-minerals"
                    className="text-gold-400 hover:underline"
                  >
                    Critical Minerals Companies (30% CMETC candidates) →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/glossary/flow-through-shares"
                    className="text-gold-400 hover:underline"
                  >
                    Glossary: Flow-Through Shares →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/investor-tools/financing-flow"
                    className="text-gold-400 hover:underline"
                  >
                    {toolNameBothWays("financing-flow")} →
                  </Link>
                </li>
              </ul>
            </section>

            <AskSocratesBlock
              guide="flow-through-shares-explained"
              prompts={SOCRATES_PROMPTS}
              compact
            />

            <RelatedResources
              slugs={["financing-flow", "dilution-tracker", "warrant-radar"]}
              extra={[OPEN_FINANCINGS, COMPANY_DATABASE]}
              intro={`The tax result is set on the day you subscribe; the stock result depends on the deal terms and the overhang that follows. These track both across the same ${FLOORS.companies} company dataset:`}
            />
          </article>
        </div>
      </div>
    </>
  );
}

import type { Metadata } from "next";
import { routeModifiedIso, routeModifiedLong } from "@/lib/routeLastModified";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { AskSocratesBlock } from "@/components/guides/AskSocratesBlock";
import GuideAskRow from "@/components/guides/GuideAskRow";
import IndexContextCard from "@/components/indexes/IndexContextCard";
import {
  RelatedResources,
  OPEN_FINANCINGS,
  COMPANY_DATABASE,
} from "@/components/guides/RelatedResources";
import { jsonLd } from "@/lib/jsonLd";
import { FLOORS } from "@/lib/countFloors";

const CANONICAL =
  "https://juniorminingintelligence.com/guides/tsxv-mining-stocks";

export const metadata: Metadata = {
  title: { absolute: "TSXV Mining Stocks: How the TSX Venture Exchange Works" },
  description:
    "What the TSX Venture Exchange is, why junior miners list in Canada, Tier 1 vs Tier 2, CPCs, the .V ticker, OTC access, and how to build a junior miners list.",
  keywords: [
    "tsx venture exchange mining companies",
    "what is tsx venture exchange",
    "what is tsxv",
    "what is tsxv exchange",
    "tsx venture mining stocks",
    "junior mining companies list",
    "tsx venture exchange",
    "canadian gold junior stocks",
    "united states junior mining companies",
    "tsxv mining stocks",
  ],
  openGraph: {
    title: "TSXV Mining Stocks: How the TSX Venture Exchange Works",
    description:
      "The junior board explained: tiers, Capital Pool Companies, graduation to the TSX, the .V ticker, OTC listings for US investors, and the trading realities of junior miners.",
    type: "article",
    url: CANONICAL,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "TSXV Mining Stocks",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "TSXV Mining Stocks — How the TSX Venture Exchange Works",
    description:
      "Tiers, CPCs, graduation to the TSX, the .V ticker, OTC listings, and the trading realities of junior miners.",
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
    "TSXV Mining Stocks: How the TSX Venture Exchange Works for Junior Miners",
  description:
    "What the TSX Venture Exchange is, how it relates to the TSX and the CSE, why the world's junior miners list in Canada, Tier 1 vs Tier 2, Capital Pool Companies, graduation, the NEX board, the .V ticker and OTC listings, and how to build a junior mining companies list.",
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
  dateModified: routeModifiedIso("/guides/tsxv-mining-stocks"),
  mainEntityOfPage: { "@type": "WebPage", "@id": CANONICAL },
  about: [
    { "@type": "Thing", name: "TSX Venture Exchange" },
    { "@type": "Thing", name: "Junior Mining Stocks" },
  ],
};

const faqSchema = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: [
    {
      "@type": "Question",
      name: "What is the TSX Venture Exchange?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The TSX Venture Exchange (TSXV) is the junior public market operated by TMX Group, the same company that runs the Toronto Stock Exchange. It exists for early-stage companies that are too small or too speculative for the senior TSX, and it is the world's largest listing venue for exploration-stage mining companies. Where the TSX hosts producers and large developers, the TSXV hosts the explorers, developers and shells that make up the junior mining sector. It is a regulated exchange with its own listing tiers, continuous disclosure rules and enforcement powers, and its policy manual is the authoritative source for current requirements.",
      },
    },
    {
      "@type": "Question",
      name: "What is the difference between the TSXV, the TSX and the CSE?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The TSX is Canada's senior exchange for established companies. The TSXV is its junior board, run by the same parent, TMX Group, with lower entry requirements designed for early-stage businesses. A TSXV company that grows large enough can graduate to the TSX. The Canadian Securities Exchange (CSE) is a separate, competing exchange with no corporate link to TMX Group. It positions itself as a lower-cost, faster-to-list alternative and hosts many small explorers of its own. All three are recognised Canadian exchanges and all listed mining companies must comply with NI 43-101 for technical disclosure, but the tier structure, graduation path and policy manual described in this guide are specific to the TSXV.",
      },
    },
    {
      "@type": "Question",
      name: "Why do so many junior mining companies list in Canada instead of the United States?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Canada built a purpose-made ecosystem for exploration finance over more than a century. The TSXV offers a listing tier that accepts pre-revenue explorers, NI 43-101 gives investors a standardised way to read technical results, flow-through shares let Canadian investors fund exploration with a tax incentive, and Vancouver and Toronto hold a dense pool of geologists, brokers, analysts and funds who understand exploration risk. The United States has no equivalent junior board: its exchanges require revenue and profitability that explorers cannot show, so United States junior mining companies typically list on the TSXV or CSE and add an OTC quotation for American investors rather than the other way round.",
      },
    },
    {
      "@type": "Question",
      name: "What does the .V ticker suffix mean?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The .V suffix identifies a TSX Venture Exchange listing on most quote services and brokerage platforms. A ticker such as ABC.V is the TSXV listing of ABC, whereas ABC.TO would be a Toronto Stock Exchange listing and ABC.CN a Canadian Securities Exchange listing. Some services use a prefix instead, such as TSXV:ABC or CVE:ABC, but they all point to the same listing. The same company may also carry a five-letter OTC symbol ending in F for its US quotation. When you look up a junior miner, check which venue you are pricing, because the Canadian dollar listing and the US dollar OTC quotation trade at different prices and volumes.",
      },
    },
    {
      "@type": "Question",
      name: "Can a US investor buy TSXV mining stocks?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Yes. Most large US brokerages can route orders directly to the TSX Venture Exchange, usually with a foreign-market commission and settlement in Canadian dollars, and many TSXV miners also maintain an OTCQB or OTCQX quotation that trades in US dollars under a five-letter symbol. Buying through the OTC quotation is simpler but the volume is often thinner than in Canada and the spread can be wider. Note that the Canadian four-month hold on private placement shares applies to the shares themselves, and some US brokers will not accept certificated or legended stock. Check your broker's foreign-market and OTC policies before assuming either route is available to you.",
      },
    },
    {
      "@type": "Question",
      name: "What is a Capital Pool Company (CPC)?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "A Capital Pool Company is a shell that lists on the TSXV with no business and a small amount of seed capital, for the sole purpose of finding an operating business to acquire. Under the exchange's CPC program the shell has a fixed window to complete a Qualifying Transaction. In mining that transaction is usually the acquisition of a property, or of a private exploration company, in exchange for shares. Once the exchange accepts the Qualifying Transaction the shell becomes an ordinary listed miner. The program lets a mining team go public without a full initial public offering, which is why a large share of TSXV explorers began their listed lives as a CPC.",
      },
    },
    {
      "@type": "Question",
      name: "What is a cease trade order?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "A cease trade order (CTO) is an order from a provincial securities regulator, most often the British Columbia or Ontario Securities Commission, that prohibits all trading in a company's securities. The commonest reason is a failure to file financial statements on time, but it is also used when a company's disclosure is found to be misleading. While a CTO is in force the stock cannot trade on the TSXV, on the OTC or privately, so shareholders are locked in until the deficiency is cured and the order is revoked. A CTO history is a red flag worth checking before you buy any junior, and the exchange's own bulletins and the regulators' CTO databases are public.",
      },
    },
  ],
};

/* Questions Socrates answers well from this guide's subject, written for
   the consolidated tools (one company's dossier, the screener, a release). */
const SOCRATES_PROMPTS = [
  {
    label: "The JMI over three months",
    prompt:
      "How has the JMI Junior Mining Index moved over the last three months?",
  },
  {
    label: "Who graduated to the TSX this year?",
    prompt:
      "Which junior miners announced a graduation from the TSX Venture Exchange to the TSX this year?",
  },
  {
    label: "How thinly does a junior trade?",
    prompt:
      "How much of 55 North Mining trades each day, and how long would a C$25,000 position take to sell?",
  },
];

export default function TsxvMiningStocksGuide() {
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
                <li className="text-slate-300">TSXV Mining Stocks</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              TSXV Mining Stocks: How the TSX Venture Exchange Works for Junior
              Miners
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              What the TSX Venture Exchange is, why the world&apos;s explorers
              list on it, what the tiers and the .V suffix mean, how a shell
              becomes a mining company, and what a US investor needs to know
              before buying a TSX Venture mining stock.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>
                Updated: {routeModifiedLong("/guides/tsxv-mining-stocks")}
              </span>
              <span>17 min read</span>
              <span>4,400 words</span>
            </div>
            <GuideAskRow guide="tsxv-mining-stocks" topic="a TSX-V junior" />
          </div>
        </div>

        <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
          {/* 30-second answer */}
          <div className="bg-gradient-to-br from-gold-500/10 to-gold-500/5 border border-gold-500/30 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              The 30-second answer
            </h2>
            <p className="text-slate-200 mb-3">
              The{" "}
              <strong className="text-gold-400">TSX Venture Exchange</strong>{" "}
              (TSXV) is the junior board of TMX Group, the operator of the
              Toronto Stock Exchange. It is where most of the world&apos;s
              exploration-stage mining companies are listed.
            </p>
            <ul className="list-disc pl-6 space-y-1 text-slate-200">
              <li>
                <strong>Two tiers:</strong> Tier 1 for more advanced companies,
                Tier 2 for the rest. Most explorers are Tier 2.
              </li>
              <li>
                <strong>Ticker suffix:</strong> ABC.V is a TSXV listing; many
                also trade in the US on the OTCQB or OTCQX.
              </li>
              <li>
                <strong>Graduation:</strong> companies that grow large enough
                move up to the TSX, where index funds and institutions can own
                them.
              </li>
              <li>
                <strong>Trading reality:</strong> thin volume, wide spreads,
                halts around news, and a four-month hold on placement shares.
              </li>
            </ul>
            <p className="text-slate-300 mt-3 mb-0 text-sm">
              Nothing on this page is investment advice. The exchange&apos;s own
              Corporate Finance Manual is the source for current listing
              requirements, which change from time to time.
            </p>
          </div>

          {/* Table of contents */}
          <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              In this guide
            </h2>
            <ol className="list-decimal pl-6 space-y-1 text-slate-300">
              <li>
                <a href="#what-is-tsxv" className="hover:text-gold-400">
                  What is the TSX Venture Exchange?
                </a>
              </li>
              <li>
                <a href="#why-canada" className="hover:text-gold-400">
                  Why the world&apos;s junior miners list in Canada
                </a>
              </li>
              <li>
                <a href="#tiers" className="hover:text-gold-400">
                  Tier 1 versus Tier 2
                </a>
              </li>
              <li>
                <a
                  href="#capital-pool-companies"
                  className="hover:text-gold-400"
                >
                  Capital Pool Companies: how a shell becomes a miner
                </a>
              </li>
              <li>
                <a href="#graduation" className="hover:text-gold-400">
                  Graduating to the TSX
                </a>
              </li>
              <li>
                <a href="#nex-board" className="hover:text-gold-400">
                  The NEX board
                </a>
              </li>
              <li>
                <a href="#tickers-and-otc" className="hover:text-gold-400">
                  The .V suffix, OTC listings and US investors
                </a>
              </li>
              <li>
                <a href="#venture-50" className="hover:text-gold-400">
                  The TSX Venture 50
                </a>
              </li>
              <li>
                <a href="#trading-realities" className="hover:text-gold-400">
                  Trading realities
                </a>
              </li>
              <li>
                <a
                  href="#promotion-and-enforcement"
                  className="hover:text-gold-400"
                >
                  Promotion, halts and cease trade orders
                </a>
              </li>
              <li>
                <a href="#building-a-list" className="hover:text-gold-400">
                  Building a junior mining companies list
                </a>
              </li>
              <li>
                <a href="#faq" className="hover:text-gold-400">
                  Frequently asked questions
                </a>
              </li>
            </ol>
          </div>

          <IndexContextCard
            codes={["jmi"]}
            placement="guide-tsxv-mining-stocks"
            intro="The Venture board's juniors, as one number: the JMI Junior Mining Index tracks their share prices, capped by market value, from 1,000 on March 2, 2026."
            className="mb-12"
          />

          <article className="prose prose-invert prose-slate max-w-none">
            {/* Section 1 — What is the TSXV */}
            <section id="what-is-tsxv" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What is the TSX Venture Exchange?
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                If you have ever asked &quot;what is TSXV?&quot; after seeing a
                .V ticker in a press release, the short answer is that it is
                Canada&apos;s public market for early-stage companies. The{" "}
                <Link
                  href="/glossary/tsxv-tsx-venture-exchange"
                  className="text-gold-400 hover:underline"
                >
                  TSX Venture Exchange
                </Link>{" "}
                is owned and operated by TMX Group, the same company that runs
                the Toronto Stock Exchange. The two exchanges are a pair: the
                TSX is the senior board for established businesses, and the TSXV
                is the junior board for companies that are too small, too young
                or too speculative to meet the senior listing standards.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The exchange was formed in 1999 when the Vancouver and Alberta
                stock exchanges merged into the Canadian Venture Exchange, which
                TMX Group acquired and renamed a few years later. That heritage
                matters: the Vancouver Stock Exchange had been the world&apos;s
                main market for mining speculation for decades, and the TSXV
                inherited both its listings and its culture. Today the exchange
                hosts companies across technology, energy, life sciences and
                real estate, but mining remains the single largest sector by
                number of issuers, and TSX Venture Exchange mining companies are
                what most investors mean when they talk about the junior board.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                There is a third exchange to be aware of. The Canadian
                Securities Exchange (CSE) is a separate, competing venue with no
                corporate link to TMX Group. It markets itself as a faster and
                cheaper place to list and hosts a large number of small
                explorers of its own. The three are easy to confuse because the
                same company can move between them, and because all listed
                Canadian miners follow the same disclosure standard, National
                Instrument 43-101, regardless of venue. The tier structure, the
                Capital Pool Company program and the graduation path described
                below are specific to the TSXV.
              </p>
              <div className="overflow-x-auto mb-6">
                <table className="w-full border border-slate-700 text-slate-300 text-sm">
                  <thead className="bg-slate-800">
                    <tr>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Exchange
                      </th>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Operator
                      </th>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Typical mining issuer
                      </th>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Ticker suffix
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        TSX
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        TMX Group
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Producers, royalty companies, large developers
                      </td>
                      <td className="border border-slate-700 px-3 py-2 font-mono">
                        .TO
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        TSX Venture
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        TMX Group
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Explorers, developers, Capital Pool Companies
                      </td>
                      <td className="border border-slate-700 px-3 py-2 font-mono">
                        .V
                      </td>
                    </tr>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        CSE
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        CNSX Markets (independent)
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Early-stage explorers, recently listed shells
                      </td>
                      <td className="border border-slate-700 px-3 py-2 font-mono">
                        .CN
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </section>

            <AskSocratesBlock
              guide="tsxv-mining-stocks"
              heading="Ask Socrates about the Venture board"
              prompts={SOCRATES_PROMPTS}
            />

            {/* Section 2 — Why Canada */}
            <section id="why-canada" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Why the world&apos;s junior miners list in Canada
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A company exploring for copper in Chile, gold in Nevada or
                lithium in Argentina will, more often than not, be listed in
                Toronto or Vancouver rather than in its home country. The
                concentration is not an accident. Four things combine to make
                Canada the natural home of the{" "}
                <Link
                  href="/glossary/junior-mining-company"
                  className="text-gold-400 hover:underline"
                >
                  junior mining company
                </Link>
                , and none of them exist in the same combination anywhere else.
              </p>
              <ol className="list-decimal pl-6 space-y-3 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    A disclosure standard built for exploration.
                  </strong>{" "}
                  <Link
                    href="/glossary/ni-43-101"
                    className="text-gold-400 hover:underline"
                  >
                    NI 43-101
                  </Link>{" "}
                  requires that every technical claim a listed miner makes be
                  signed off by a Qualified Person and that resource estimates
                  follow defined categories. Investors can compare one
                  company&apos;s drill results and resources with another&apos;s
                  because the rules force a common format. Our guide on{" "}
                  <Link
                    href="/guides/how-to-read-ni-43-101-report"
                    className="text-gold-400 hover:underline"
                  >
                    how to read an NI 43-101 report
                  </Link>{" "}
                  walks through what that looks like in practice.
                </li>
                <li>
                  <strong className="text-gold-400">
                    A deep pool of resource-literate capital.
                  </strong>{" "}
                  Vancouver and Toronto hold a critical mass of geologists,
                  mining engineers, brokers, analysts, resource funds and
                  high-net-worth investors who understand exploration risk and
                  are willing to fund it. A team with a good property can raise
                  a few million dollars in a week through a{" "}
                  <Link
                    href="/glossary/private-placement"
                    className="text-gold-400 hover:underline"
                  >
                    private placement
                  </Link>{" "}
                  without a roadshow, because the buyers already know what a
                  soil anomaly is.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Flow-through shares.
                  </strong>{" "}
                  Canada&apos;s tax code lets an exploration company renounce
                  its Canadian exploration expenses to investors, who deduct
                  them personally. That turns a speculative share purchase into
                  a tax-advantaged one for Canadian buyers and gives explorers a
                  source of funding no other country offers in the same form.
                  Our{" "}
                  <Link
                    href="/guides/flow-through-shares-explained"
                    className="text-gold-400 hover:underline"
                  >
                    flow-through shares guide
                  </Link>{" "}
                  covers the mechanics and the premium those shares usually
                  command.
                </li>
                <li>
                  <strong className="text-gold-400">
                    A century of institutional memory.
                  </strong>{" "}
                  Mining finance has been concentrated in Toronto and Vancouver
                  since the Cobalt silver rush and the Klondike. The law firms,
                  auditors, transfer agents and exchange staff who deal with
                  junior miners have done it thousands of times. That
                  familiarity lowers the cost and the time it takes to list,
                  raise and comply.
                </li>
              </ol>
              <h3 className="text-xl font-semibold text-slate-200 mb-3">
                Why there are so few United States junior mining companies
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Investors searching for United States junior mining companies
                often notice that most of them are Canadian-listed even when the
                project, the office and the management are American. The reason
                is structural. The NYSE and Nasdaq have listing standards built
                around revenue, earnings and market capitalisation that a
                pre-revenue explorer cannot meet, and there is no US junior
                board equivalent to the TSXV. A US-based exploration company
                therefore typically incorporates or lists in Canada, files NI
                43-101 reports, and adds an OTC quotation so that American
                investors can buy the stock in US dollars. The few US-listed
                juniors that exist are usually further along, with a defined
                resource and a path to production, and many of them are still
                dual-listed on the TSX or TSXV.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The same logic applies to Canadian gold junior stocks with
                projects in Australia, Mexico, West Africa or Scandinavia. The
                listing follows the capital, and the capital is in Canada.
              </p>
            </section>

            {/* Section 3 — Tiers */}
            <section id="tiers" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Tier 1 versus Tier 2: what the listing tier signals
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The TSXV divides its issuers into two tiers. Tier 1 is for
                companies with more substantial assets, working capital and, in
                the case of miners, a more advanced property. Tier 2 is the
                entry tier and is where the great majority of exploration
                companies sit. The tier appears on the exchange&apos;s listing
                page for each company and in the exchange bulletins that
                announce a change.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The practical differences are about oversight rather than
                prestige. Tier 1 issuers face lighter escrow terms on shares
                issued to insiders, somewhat fewer transactions that require
                prior exchange review, and less onerous conditions when they
                raise money. Tier 2 issuers pay for their higher risk profile
                with closer supervision: longer escrow release schedules, more
                filings that need the exchange&apos;s acceptance before they
                take effect, and a minimum requirement to maintain a property
                and keep spending on it. The specific thresholds are set out in
                the exchange&apos;s Corporate Finance Manual and are revised
                periodically, so treat the manual, not this page, as the source
                for current numbers.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                For an investor, the tier is a weak but useful signal. A Tier 1
                miner has demonstrated to the exchange that it has a real
                property with a meaningful work program behind it and the cash
                to keep going. A Tier 2 miner may be exactly the same quality
                and simply too small to qualify, or it may be a shell with a
                single grassroots claim. The tier tells you where to start
                looking, not what you will find. The framework in our guide on{" "}
                <Link
                  href="/guides/how-to-evaluate-junior-mining-stocks"
                  className="text-gold-400 hover:underline"
                >
                  how to evaluate junior mining stocks
                </Link>{" "}
                does the rest of the work.
              </p>
            </section>

            {/* Section 4 — CPCs */}
            <section id="capital-pool-companies" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Capital Pool Companies: how a shell becomes a mining company
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                One of the TSXV&apos;s distinctive features is the Capital Pool
                Company (CPC) program. A CPC is a shell with no business, a
                board of experienced directors and a small pot of seed money,
                listed on the exchange for the sole purpose of finding a
                business to acquire. The program gives private companies a way
                to go public without a full initial public offering, and in
                mining it is one of the commonest routes to a listing.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The sequence runs like this. A group of founders forms the
                shell, raises seed capital and completes a small IPO to list the
                CPC on the TSXV. The shell then has a fixed window under
                exchange policy to identify and complete a Qualifying
                Transaction. In mining that transaction is usually one of two
                things: the shell acquires a mineral property directly,
                supported by an NI 43-101 technical report, or it acquires a
                private exploration company in exchange for shares. The exchange
                reviews the transaction, the shell typically raises additional
                money alongside it, and once the exchange accepts the deal the
                CPC emerges as an ordinary Tier 2 mining issuer, often under a
                new name and ticker.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A related route is the reverse takeover (RTO), where a private
                company takes control of an existing listed company that has run
                out of business but still has its listing. Both routes produce
                the same thing: a mining company whose share structure, escrowed
                insider shares and early shareholders were set up before the
                property arrived. When you research a junior, it is worth
                knowing whether it began life as a CPC or an RTO, because the
                shell&apos;s original shareholders often hold cheap stock that
                will come out of escrow on a schedule the exchange publishes.
                Our guide on{" "}
                <Link
                  href="/guides/how-junior-mining-companies-raise-money"
                  className="text-gold-400 hover:underline"
                >
                  how junior mining companies raise money
                </Link>{" "}
                explains how those early rounds feed into later financings.
              </p>
            </section>

            {/* Section 5 — Graduation */}
            <section id="graduation" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Graduating to the TSX
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The TSXV is designed to be left. A company that grows a
                resource, completes a feasibility study or moves into production
                will usually apply to graduate to the Toronto Stock Exchange,
                and the exchange publishes the graduates each year as evidence
                that the junior board works. The senior listing requirements
                again live in the TSX&apos;s own manual, but the broad picture
                is that a graduating miner needs a more substantial balance
                sheet, a bigger public float and, for exploration and
                development companies, a defined resource with a work program
                and the cash to fund it.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Graduation matters to shareholders for three reasons. First,
                index inclusion: the S&amp;P/TSX Composite and the S&amp;P/TSX
                Global Mining and Global Gold indices draw from the TSX, not the
                TSXV, so a graduate becomes eligible for passive buying it could
                not attract before. Second, institutional mandates: many pension
                funds, mutual funds and bank-owned wealth platforms either
                cannot hold TSXV stocks at all or cap them at a small fraction
                of a portfolio, and those restrictions fall away with a senior
                listing. Third, visibility: TSX companies are covered by more
                analysts and appear on more screens. The typical result is a
                broader, more stable shareholder base, and in many cases a lower
                cost of capital for the next raise.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The reverse happens too. A TSX-listed company that shrinks below
                the senior continued-listing standards can be moved down to the
                TSXV, and a TSXV company that stops meeting its own tier
                requirements can be moved to the NEX board described next. The
                exchange bulletins announcing these moves are public and are one
                of the more reliable tells that something has changed.
              </p>
            </section>

            {/* Section 6 — NEX */}
            <section id="nex-board" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The NEX board: where inactive companies go
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                NEX is a separate board within the TSXV for companies that have
                fallen below the exchange&apos;s continued-listing standards,
                most often because they no longer have an active business. A
                miner that has let its last property lapse, run out of cash for
                a work program, or simply gone dormant while management looks
                for a new deal will be transferred to NEX. Its ticker gains an
                .H suffix and it keeps trading, but with reduced obligations and
                a clear label that tells the market it is, for the moment, a
                shell.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                NEX companies are not necessarily dead. Many are clean shells
                with a listing, a shareholder base and some tax losses, which
                makes them attractive vehicles for a reverse takeover by a
                private company that wants to go public. A NEX shell that
                announces a mining acquisition will usually reactivate onto Tier
                2 as part of the deal. For an investor the .H suffix is a
                warning that the price reflects optionality on a future
                transaction rather than any asset the company currently holds.
              </p>
            </section>

            {/* Section 7 — Tickers and OTC */}
            <section id="tickers-and-otc" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The .V suffix, OTC listings and what US investors should know
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                On most quote services, a TSX Venture listing carries a .V
                suffix: ABC.V. Some platforms use a prefix instead, such as
                TSXV:ABC or CVE:ABC, and the exchange&apos;s own site uses the
                bare symbol with the exchange named separately. They all refer
                to the same listing. Related suffixes you will meet are .TO for
                the TSX, .CN for the CSE and .H for NEX. Getting the suffix
                right is not pedantry: a company can have the same root symbol
                as an unrelated company on another exchange, and the Canadian
                listing and the US quotation of the same company trade at
                different prices in different currencies.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Most TSXV miners with any American following also maintain an
                over-the-counter quotation in the United States. These are not
                listings in the exchange sense; they are quotations on the OTC
                Markets tiers, and the company itself controls whether it has
                one. The two tiers that matter are OTCQB, the venture tier that
                requires current reporting and an annual verification, and
                OTCQX, the top tier with higher financial and governance
                standards. A miner on the Pink tier, or with no OTC symbol at
                all, is harder for US retail investors to buy. The OTC symbol is
                five letters and ends in F, marking it as a foreign issuer.
              </p>
              <h3 className="text-xl font-semibold text-slate-200 mb-3">
                Buying a TSXV stock from the United States
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A US investor has two routes. The first is to buy the OTC
                quotation in US dollars through a domestic broker, which is
                simple but often thinner and wider-spread than the Canadian
                market, because the OTC market maker is hedging in Toronto and
                charging for the privilege. The second is to buy the .V listing
                directly through a broker that offers Canadian market access,
                paying a foreign-market commission and settling in Canadian
                dollars. Larger brokerages offer this by phone or through an
                international trading permission; some discount brokers do not.
                Our guide to{" "}
                <Link
                  href="/guides/how-canadian-mining-stocks-trade-in-the-us"
                  className="text-gold-400 hover:underline"
                >
                  how Canadian mining stocks trade in the US
                </Link>{" "}
                covers the OTC tiers, what the SEC sees and the tax forms. Three
                practical points before you place an order:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    Check both prices before trading.
                  </strong>{" "}
                  The OTC price should track the Canadian price converted at the
                  current exchange rate. If it does not, you are paying the
                  difference.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Understand the placement hold.
                  </strong>{" "}
                  Shares bought in a Canadian private placement carry a
                  four-month-and-a-day resale restriction, and some US brokers
                  will not accept legended stock into an account at all. If you
                  intend to participate in financings rather than buy in the
                  market, confirm that first.
                </li>
                <li>
                  <strong className="text-gold-400">Taxes and forms.</strong>{" "}
                  Canadian companies rarely pay dividends at the junior stage,
                  so withholding is seldom an issue, but a US holder of a
                  Canadian-listed stock may have foreign asset reporting to
                  consider. That is a question for a tax adviser rather than for
                  this guide.
                </li>
              </ul>
            </section>

            {/* Section 8 — Venture 50 */}
            <section id="venture-50" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The TSX Venture 50
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Each year the exchange publishes the TSX Venture 50, a ranking
                of the top performing companies across its main sectors,
                including a mining category, scored on share price appreciation,
                trading volume and market capitalisation growth over the prior
                year. It is a recognition list, not an index: there is no fund
                that tracks it and inclusion carries no listing consequences.
                Companies that make it tend to publicise the fact heavily.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Read it for what it is. The Venture 50 tells you which TSX
                Venture mining stocks performed best over a twelve-month window
                that has already closed. It is a decent starting point for
                seeing which commodities and jurisdictions the market rewarded,
                and a poor basis for a forward-looking buy decision on its own,
                since a junior that has already re-rated has by definition
                already re-rated.
              </p>
            </section>

            {/* Section 9 — Trading realities */}
            <section id="trading-realities" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Trading realities on the junior board
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A TSXV mining stock trades differently from a senior stock, and
                new investors get hurt by the difference more often than by the
                geology. The mechanics to expect:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">Thin liquidity.</strong>{" "}
                  Many TSXV miners trade a few tens of thousands of dollars a
                  day, and some trade nothing for days. A market order of any
                  size can move the price several percent against you. Use limit
                  orders, and size positions to the volume rather than to your
                  conviction. The{" "}
                  <Link
                    href="/investor-tools/liquidity-screener"
                    className="text-gold-400 hover:underline"
                  >
                    liquidity screener
                  </Link>{" "}
                  ranks companies on this dataset by dollar volume so you can
                  see what is actually tradeable.
                </li>
                <li>
                  <strong className="text-gold-400">Wide spreads.</strong> A bid
                  at 0.10 and an offer at 0.115 is a 15% spread; you are down
                  that much the moment you buy at the offer. Spreads narrow as a
                  company becomes better known and widen again when it goes
                  quiet.
                </li>
                <li>
                  <strong className="text-gold-400">Halts around news.</strong>{" "}
                  The exchange, through its regulation services provider, halts
                  trading when a company has material news pending, and
                  companies routinely request a halt before releasing a drill
                  result, a financing or a transaction. A halt is normal and is
                  not a sign of trouble in itself; a halt that lasts more than a
                  day or two without news is.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The four-month hold on placements.
                  </strong>{" "}
                  Shares and warrants issued in a private placement cannot be
                  resold for four months and a day. When that period ends, the
                  placement shares become free-trading and often hit the market
                  at once, which is why juniors frequently sag four months after
                  a raise. The{" "}
                  <Link
                    href="/open-financings"
                    className="text-gold-400 hover:underline"
                  >
                    open financings
                  </Link>{" "}
                  page shows the raises in progress and their pricing, which is
                  the first thing to check before buying a stock that has just
                  announced one.
                </li>
                <li>
                  <strong className="text-gold-400">Unusual volume.</strong>{" "}
                  Because baseline volume is so low, a sudden burst is
                  informative. Sometimes it is a leak, sometimes a newsletter,
                  sometimes a fund building a position. The{" "}
                  <Link
                    href="/investor-tools/unusual-activity"
                    className="text-gold-400 hover:underline"
                  >
                    unusual activity tool
                  </Link>{" "}
                  flags the companies whose volume has stepped away from its own
                  history.
                </li>
              </ul>
            </section>

            {/* Section 10 — Promotion and enforcement */}
            <section id="promotion-and-enforcement" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Promotion, halts and cease trade orders
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The junior board has always attracted promoters, and the
                exchange spends much of its regulatory effort policing them.
                Under exchange policy a listed company must disclose the
                investor relations and promotional arrangements it enters into,
                including who is being paid and how much, and the exchange has
                for several years required issuers to disclose promotional
                activity conducted on their behalf by third parties. A company
                that suddenly appears in a wave of paid newsletters, social
                media campaigns and sponsored articles while its own filings say
                nothing about a promotional contract is in a grey area at best.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The exchange&apos;s tools are graduated. It can request that a
                company clarify or retract a press release, and companies are
                often made to issue a follow-up release walking back a claim. It
                can impose a trading halt while it reviews a matter. It can
                require a company to obtain its acceptance for a transaction
                before proceeding. And it can suspend or delist. The provincial
                securities regulators sit above the exchange and hold the
                heavier powers.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The heaviest of those is the cease trade order, or CTO. A CTO is
                issued by a securities commission, most often British
                Columbia&apos;s or Ontario&apos;s, and prohibits all trading in
                the company&apos;s securities, on the exchange, on the OTC and
                privately. The commonest trigger is mundane: the company failed
                to file its financial statements on time. But CTOs are also
                issued for misleading disclosure, and a management team with a
                history of them is a history worth knowing. The regulators
                maintain public CTO databases, and a search of a company&apos;s
                past names and its directors&apos; other companies takes a few
                minutes.
              </p>
              <div className="bg-slate-800 border-l-4 border-gold-500 p-5 my-6">
                <h3 className="text-base font-bold text-gold-400 mb-2">
                  A useful habit
                </h3>
                <p className="text-slate-300 mb-0 text-sm">
                  Before buying any TSXV miner, read the last twelve months of
                  exchange bulletins for the company. They record tier changes,
                  halts, accepted financings, escrow releases and any regulatory
                  correspondence in plain language, and they are free.
                </p>
              </div>
            </section>

            {/* Section 11 — Building a list */}
            <section id="building-a-list" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Building a junior mining companies list
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The exchange publishes a complete roster of its issuers, but a
                raw list of several hundred mining tickers is not something you
                can research. The useful version of a junior mining companies
                list is one you can filter by exchange, commodity, stage and
                jurisdiction, then sort by what you care about. That is what the{" "}
                <Link
                  href="/companies"
                  className="text-gold-400 hover:underline"
                >
                  company database
                </Link>{" "}
                on this site is built for. Each profile carries the listing
                venue and ticker, the projects with their NI 43-101 resources
                where one exists, the drill results, the financing history and
                the news flow, so that the list becomes a starting point for due
                diligence rather than a spreadsheet of names.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A sensible way to work is by commodity first. The{" "}
                <Link
                  href="/companies/commodity/gold"
                  className="text-gold-400 hover:underline"
                >
                  gold companies list
                </Link>{" "}
                is the largest, and it is where most Canadian gold junior stocks
                live; our{" "}
                <Link
                  href="/guides/junior-gold-mining-companies-guide"
                  className="text-gold-400 hover:underline"
                >
                  junior gold mining companies guide
                </Link>{" "}
                explains how to sort the explorers from the developers within
                it. The{" "}
                <Link
                  href="/companies/commodity/silver"
                  className="text-gold-400 hover:underline"
                >
                  silver companies list
                </Link>{" "}
                is smaller and more concentrated in Mexico and the Americas, and
                the{" "}
                <Link
                  href="/companies/commodity/uranium"
                  className="text-gold-400 hover:underline"
                >
                  uranium companies list
                </Link>{" "}
                is dominated by the Athabasca Basin explorers that make up a
                large share of TSX Venture mining stocks in that sector. From
                any of those pages, filter to the TSXV, then cut the list down
                by the questions in the evaluation guide: cash on hand, share
                count, insider ownership, the last raise and the next catalyst.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The TSXV is the world&apos;s deepest market for exploration
                risk. It is also one of the most unforgiving for investors who
                do not understand its mechanics. Knowing what the tier means,
                what a CPC is, what the .V suffix implies for your broker, and
                why the price sags four months after a financing will not tell
                you which junior will find the next deposit, but it will keep
                you from paying for lessons the exchange already publishes for
                free.
              </p>
            </section>

            {/* CTA */}
            <section className="mb-16">
              <div className="bg-gradient-to-br from-gold-500/10 to-amber-500/10 border border-gold-500/30 rounded-xl p-8">
                <h2 className="text-2xl font-bold text-gold-400 mb-3">
                  Keep going
                </h2>
                <p className="text-slate-300 mb-4">
                  Knowing how the exchange works is the first step. The next is
                  a repeatable way to judge the companies listed on it: people,
                  property, share structure, cash and catalysts.
                </p>
                <Link
                  href="/guides/how-to-evaluate-junior-mining-stocks"
                  className="inline-flex items-center gap-2 bg-gold-500 hover:bg-gold-400 text-slate-900 font-bold px-6 py-3 rounded-lg transition-colors"
                >
                  Read: How to Evaluate Junior Mining Stocks →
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
                    How to Evaluate Junior Mining Stocks →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/how-junior-mining-companies-raise-money"
                    className="text-gold-400 hover:underline"
                  >
                    How Junior Mining Companies Raise Money →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/flow-through-shares-explained"
                    className="text-gold-400 hover:underline"
                  >
                    Flow-Through Shares Explained →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/junior-gold-mining-companies-guide"
                    className="text-gold-400 hover:underline"
                  >
                    Junior Gold Mining Companies Guide →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/glossary/tsxv-tsx-venture-exchange"
                    className="text-gold-400 hover:underline"
                  >
                    Glossary: TSXV (TSX Venture Exchange) →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/glossary/private-placement"
                    className="text-gold-400 hover:underline"
                  >
                    Glossary: Private Placement →
                  </Link>
                </li>
              </ul>
            </section>

            <AskSocratesBlock
              guide="tsxv-mining-stocks"
              prompts={SOCRATES_PROMPTS}
              compact
            />

            <RelatedResources
              slugs={[
                "liquidity-screener",
                "unusual-activity",
                "dilution-tracker",
              ]}
              extra={[COMPANY_DATABASE, OPEN_FINANCINGS]}
              intro={`The exchange mechanics above are only useful applied to real tickers. These work from the same ${FLOORS.companies} company dataset, with listing venue and commodity on every profile:`}
            />
          </article>
        </div>
      </div>
    </>
  );
}

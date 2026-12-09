import type { Metadata } from "next";
import { routeModifiedIso, routeModifiedLong } from "@/lib/routeLastModified";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { AskSocratesBlock } from "@/components/guides/AskSocratesBlock";
import GuideAnswer from "@/components/guides/GuideAnswer";
import GuideAskRow from "@/components/guides/GuideAskRow";
import {
  RelatedResources,
  OPEN_FINANCINGS,
  COMPANY_DATABASE,
} from "@/components/guides/RelatedResources";
import { jsonLd } from "@/lib/jsonLd";
import { FLOORS } from "@/lib/countFloors";

const CANONICAL =
  "https://juniorminingintelligence.com/guides/junior-uranium-stocks";

export const metadata: Metadata = {
  title: {
    absolute: "Junior Uranium Stocks: How to Evaluate Uranium Explorers",
  },
  description:
    "How to evaluate junior uranium stocks: what U3O8 is, term vs spot price, the Athabasca Basin, ISR economics, and how to screen a uranium mining companies list.",
  keywords: [
    "junior uranium stocks",
    "junior uranium mining stocks",
    "uranium mining companies list",
    "uranium mining stocks list",
    "tsx uranium companies",
    "uranium exploration stocks",
    "best junior uranium companies in saskatchewan",
    "u3o8",
    "what is u3o8",
    "uranium spot price",
    "junior uranium mining companies",
  ],
  openGraph: {
    title: "Junior Uranium Stocks: How to Evaluate Uranium Explorers",
    description:
      "U3O8, term vs spot price, the Athabasca Basin, ISR economics, and the questions that separate a real uranium explorer from a ticker with the word uranium in it.",
    type: "article",
    url: CANONICAL,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Junior Uranium Stocks Guide",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "Junior Uranium Stocks — How to Evaluate Uranium Explorers",
    description:
      "U3O8, term vs spot price, the Athabasca Basin, ISR economics, and how to screen a uranium mining companies list.",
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
    "Junior Uranium Stocks: How to Evaluate Uranium Exploration Companies",
  description:
    "A guide to junior uranium stocks: why uranium trades differently from other commodities, what U3O8 is, how uranium grades are quoted, the main uranium districts and deposit types, and how to evaluate a uranium exploration company.",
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
  dateModified: routeModifiedIso("/guides/junior-uranium-stocks"),
  mainEntityOfPage: { "@type": "WebPage", "@id": CANONICAL },
  about: [
    { "@type": "Thing", name: "Uranium Mining" },
    { "@type": "Thing", name: "Junior Mining Stocks" },
    { "@type": "Thing", name: "Critical Minerals" },
  ],
  isPartOf: {
    "@type": "WebPage",
    "@id":
      "https://juniorminingintelligence.com/guides/how-to-evaluate-junior-mining-stocks",
  },
};

const faqSchema = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: [
    {
      "@type": "Question",
      name: "What is U3O8?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "U3O8 is triuranium octoxide, the stable oxide form of uranium that mines produce and sell. After ore is mined and leached, the uranium is precipitated and dried into a concentrate called yellowcake, which is mostly U3O8. It is the unit in which uranium is priced (dollars per pound of U3O8), in which resources are reported (pounds of U3O8), and in which grades are quoted (percent U3O8). U3O8 is not fuel yet: it must be converted to uranium hexafluoride, enriched, and fabricated into fuel assemblies before a reactor can use it. A junior uranium company's revenue, if it ever has any, comes from selling U3O8 into that chain.",
      },
    },
    {
      "@type": "Question",
      name: "What is the uranium spot price and where can I find it?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The uranium spot price is the price for near-term delivery of U3O8, published by industry price reporters and quoted in US dollars per pound. It represents a thin slice of the market: most uranium changes hands under multi-year term contracts with utilities, and the term price is published separately. Because the spot market is small, it moves sharply on modest volumes, and junior uranium stocks tend to trade off spot rather than term. We do not print the current number in this guide because it would go stale; our metals page tracks uranium alongside the other commodities we cover, and the price reporters publish weekly and month-end indicators.",
      },
    },
    {
      "@type": "Question",
      name: "Why are junior uranium stocks so volatile?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Three reasons stack on top of each other. First, the underlying commodity has a thin spot market that can move sharply on small volumes, and the equities amplify that. Second, most junior uranium mining companies have no revenue and no near-term production, so their valuations rest entirely on the expected future price and on sentiment. Third, the sector's history includes two brutal reference points: the 2007 spike and collapse, when spot roughly tripled and then fell by more than half within a year, and the 2011 Fukushima accident, which triggered a decade-long bear market. Investors who lived through either tend to sell rallies aggressively, which adds to the swings.",
      },
    },
    {
      "@type": "Question",
      name: "Why is 1% U3O8 considered high grade when gold is measured in grams per tonne?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "One percent U3O8 is 10,000 grams per tonne, roughly five thousand times the grade of a typical open-pit gold mine at 2 g/t. The two metals sit at different price points per unit of mass, so the grades that make a deposit economic are different by orders of magnitude. Most of the world's uranium is mined at grades between 0.05% and 0.3% U3O8. The Athabasca Basin in Saskatchewan is the outlier: its unconformity deposits routinely grade 1% to 5% U3O8, and a handful of orebodies have run above 15% over mineable widths. That is why an Athabasca drill hole reporting 1% U3O8 is a strong result and a hole reporting 0.05% may still be interesting in an ISR-amenable sandstone.",
      },
    },
    {
      "@type": "Question",
      name: "What are the best junior uranium companies in Saskatchewan?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "We do not publish a ranked list, because the answer changes with every drill program and every financing. What we can tell you is how to build your own: filter the uranium page of our company database to Saskatchewan, then sort the survivors by the questions in this guide. Does the company hold ground on the eastern or western side of the Athabasca Basin, and how deep is the unconformity there? Has it intersected uranium at all, and at what grade over what width? Is there a mill within trucking distance, and who owns it? How much cash does it hold against its planned drilling? A company that answers those well is a candidate for further work, not a recommendation.",
      },
    },
    {
      "@type": "Question",
      name: "What is the difference between a uranium explorer, a developer, and a restart?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "An explorer holds claims and drills them; it may have no defined resource, and its value rests on discovery potential. A developer has a resource estimate compliant with NI 43-101 or JORC and is advancing economic studies and permits; its value is tied to the size and grade of that resource and the cost of building a mine. A restart owns a mine or ISR facility that produced in a previous cycle and was put on care and maintenance when prices fell; its value depends on how quickly and cheaply it can resume, and on whether it has signed term contracts. The three carry very different risk profiles, and treating them as one category called junior uranium stocks leads to bad comparisons.",
      },
    },
    {
      "@type": "Question",
      name: "How do I find a uranium mining companies list for the TSX and TSXV?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Our company database has a commodity page for uranium that lists every company in the database with uranium as a primary or secondary commodity, including the TSX uranium companies and TSX Venture listings that make up most of the sector's junior end. Each profile carries the projects, resource estimates, drill results, financing history and news releases we have collected. Use it as a starting uranium mining stocks list and screen it by jurisdiction, stage, and cash rather than by the marketing language on the company website. The list is only as current as the last scrape, so confirm anything material against the company's own filings.",
      },
    },
  ],
};

/* Questions Socrates answers well from this guide's subject, written for
   the consolidated tools (one company's dossier, the screener, a release). */
const SOCRATES_PROMPTS = [
  {
    label: "Uranium juniors and their projects",
    prompt:
      "Which uranium juniors are in the database, and where are their projects?",
  },
  {
    label: "Insider buying in uranium",
    prompt: "Which uranium juniors had insider buying in the last 90 days?",
  },
  {
    label: "Uranium news this fortnight",
    prompt: "What have uranium juniors announced in the last two weeks?",
  },
];

export default function JuniorUraniumStocksGuide() {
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
                <li className="text-slate-300">Junior Uranium Stocks</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              Junior Uranium Stocks: How to Evaluate Uranium Exploration
              Companies
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              Why uranium trades unlike any other metal, what U3O8 actually is,
              why 1% is a headline grade, and the questions that separate a real
              uranium explorer from a ticker with the word uranium in it.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>
                Updated: {routeModifiedLong("/guides/junior-uranium-stocks")}
              </span>
              <span>14 min read</span>
              <span>3,500 words</span>
            </div>
            <GuideAskRow
              guide="junior-uranium-stocks"
              topic="a uranium junior"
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
              Junior uranium mining stocks are equities in companies that
              explore for, or are preparing to mine,{" "}
              <strong className="text-gold-400">U3O8</strong> — the oxide
              concentrate that reactors are eventually fuelled from. They move
              on the uranium spot price even though almost no uranium is sold at
              spot.
            </p>
            <p className="text-slate-200 mb-3">
              Evaluating one comes down to five questions:
            </p>
            <ul className="list-disc pl-6 space-y-1 text-slate-200">
              <li>
                <strong>Where is it?</strong> Athabasca Basin, US sandstone,
                Namibia, or somewhere with a ban.
              </li>
              <li>
                <strong>What grade, at what depth?</strong> 1% U3O8 is high
                grade; 0.05% can still work if it is ISR-amenable.
              </li>
              <li>
                <strong>Who owns the nearest mill?</strong> Uranium cannot be
                trucked to just anyone.
              </li>
              <li>
                <strong>Explorer, developer, or restart?</strong> Three
                different risk profiles wearing the same label.
              </li>
              <li>
                <strong>Cash versus plan.</strong> Permitting takes longer than
                for gold, and the cycle has ended two rallies already.
              </li>
            </ul>
            <p className="text-slate-300 mt-3 mb-0 text-sm">
              Nothing on this page is investment advice. It is a framework for
              reading the sector, and a pointer to where the current numbers
              live.
            </p>
          </div>

          {/* Table of contents */}
          <div className="bg-slate-800/60 border border-slate-700 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              In this guide
            </h2>
            <ol className="list-decimal pl-6 space-y-1 text-slate-300">
              <li>
                <a
                  href="#why-uranium-is-different"
                  className="hover:text-gold-400"
                >
                  Why uranium is different from every other commodity
                </a>
              </li>
              <li>
                <a href="#what-is-u3o8" className="hover:text-gold-400">
                  What is U3O8, and how uranium grades are quoted
                </a>
              </li>
              <li>
                <a href="#geography" className="hover:text-gold-400">
                  Where uranium comes from
                </a>
              </li>
              <li>
                <a href="#deposit-types" className="hover:text-gold-400">
                  Deposit types, and why ISR changes the economics
                </a>
              </li>
              <li>
                <a href="#how-to-evaluate" className="hover:text-gold-400">
                  How to evaluate a junior uranium explorer
                </a>
              </li>
              <li>
                <a
                  href="#explorers-developers-restarts"
                  className="hover:text-gold-400"
                >
                  Explorers, developers, and restarts
                </a>
              </li>
              <li>
                <a href="#screening-the-list" className="hover:text-gold-400">
                  Screening a uranium mining companies list
                </a>
              </li>
              <li>
                <a href="#faq" className="hover:text-gold-400">
                  Frequently asked questions
                </a>
              </li>
            </ol>
          </div>

          <p className="text-slate-300 mb-8 leading-relaxed">
            This guide assumes you already know how to read a junior miner in
            general — share structure, cash, management, the difference between
            a drill hole and a resource. If you do not, start with{" "}
            <Link
              href="/guides/how-to-evaluate-junior-mining-stocks"
              className="text-gold-400 hover:underline"
            >
              How to Evaluate Junior Mining Stocks
            </Link>{" "}
            and come back. Everything below is about what is specific to
            uranium.
          </p>

          <article className="prose prose-invert prose-slate max-w-none">
            {/* Section 1 — Why uranium is different */}
            <section id="why-uranium-is-different" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Why uranium is different from every other commodity
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Gold is a store of value. Copper is an industrial input with a
                deep, liquid futures market. Uranium is neither. It is a fuel
                with exactly one meaningful customer class — nuclear utilities —
                and those utilities buy it the way an airline buys jet engines:
                under long, negotiated contracts, years ahead of need, with
                security of supply mattering more than the last dollar of price.
                Almost everything that confuses newcomers to junior uranium
                stocks flows from that single fact.
              </p>
              <h3 className="text-xl font-semibold text-slate-200 mb-3">
                Term price versus spot price
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Because utilities contract ahead, the uranium market has two
                published prices. The <strong>term price</strong> is an
                indicator of what multi-year delivery contracts are being signed
                at. The <strong>uranium spot price</strong> is the price for
                material delivered within a few months. Both are quoted in US
                dollars per pound of U3O8 and both are published by a small
                number of industry price reporters rather than by an exchange.
                There is a futures contract, but it settles against those
                reported prices rather than against physical delivery on a
                trading floor.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The spot market is thin. In most years it carries a minority of
                total volume, and a single financial buyer or a single producer
                stepping in can move it noticeably. Term prices move slowly and
                lag spot in both directions. When spot runs ahead of term,
                producers are reluctant to sign long contracts at the lower term
                price; when spot collapses, utilities sit on their hands and let
                inventories run down. Either way the equities trade off the
                number that moves, which is spot.
              </p>
              <h3 className="text-xl font-semibold text-slate-200 mb-3">
                Covered and uncovered demand
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The bull case for uranium exploration stocks is usually framed
                around uncovered demand: the portion of future reactor fuel
                requirements that utilities have not yet contracted for. In any
                given year the next two or three years of demand are largely
                covered, and coverage falls away as you look further out.
                Utilities are comfortable with that gap because they have always
                been able to close it. The argument is that with production
                having fallen through the last bear market and new reactors
                being built or extended, closing that gap will require prices
                high enough to bring new mines on. You can find the current
                coverage picture in the annual reports of the industry
                associations and the major producers; do not take it from a
                junior&apos;s investor deck, where it is always drawn with the
                most alarming axis.
              </p>
              <h3 className="text-xl font-semibold text-slate-200 mb-3">
                Why the equities move on spot
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A junior uranium company with no production has no contracts, so
                the term price is irrelevant to its cash flow — it has none.
                What it has is a resource, or a chance of finding one, whose
                future value is a function of the price everyone can see
                changing week to week. Spot is that price. This is why a sector
                of companies that will not sell a pound for years can rally 30%
                in a month on a spot move that changes nothing about their
                geology. It is also why they fall just as hard. Track the number
                on our{" "}
                <Link href="/metals" className="text-gold-400 hover:underline">
                  metals prices page
                </Link>
                , alongside the others we cover, rather than from a screenshot
                in a press release.
              </p>
            </section>

            <AskSocratesBlock
              guide="junior-uranium-stocks"
              answer={
                <GuideAnswer slug="what-did-premier-american-uranium-just-report-from-the-drill-bit-and-how-does-it-compare-with-its-ea-157" />
              }
              heading="Ask Socrates about uranium juniors"
              prompts={SOCRATES_PROMPTS}
            />

            {/* Section 2 — What is U3O8 */}
            <section id="what-is-u3o8" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What is U3O8, and how uranium grades are quoted
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Ask &quot;what is U3O8&quot; and the chemistry answer is
                triuranium octoxide, the most stable oxide of uranium. The
                mining answer is more useful: U3O8 is the product. Ore is mined,
                crushed, and leached; the uranium in solution is precipitated
                and dried into a concentrate called yellowcake, which is mostly
                U3O8. Yellowcake is what gets drummed, shipped, and sold. It is
                what the spot and term prices refer to, and it is the unit in
                which resources and reserves are reported — millions of pounds
                of U3O8, not tonnes of uranium metal. Our{" "}
                <Link
                  href="/glossary/uranium-u3o8"
                  className="text-gold-400 hover:underline"
                >
                  glossary entry on uranium and U3O8
                </Link>{" "}
                has the conversion factors if you need to go between U3O8, U
                metal, and the uranium hexafluoride that enters enrichment.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                U3O8 is not fuel. To become fuel it has to be converted to
                uranium hexafluoride gas, enriched to raise the share of the
                fissile isotope, and then fabricated into pellets and
                assemblies. Every one of those steps is a separate industry with
                its own capacity constraints, and none of them is something a
                junior can influence. Keep that in mind for the evaluation
                section.
              </p>
              <h3 className="text-xl font-semibold text-slate-200 mb-3">
                Grades in percent, not grams
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Uranium grades are quoted as a percentage of U3O8 by weight. One
                percent U3O8 is 10,000 grams per tonne. Set that beside the gold
                industry, where a 2 g/t open pit is a respectable mine and a 10
                g/t underground intercept makes headlines, and the scale of the
                difference becomes clear: a 1% uranium intercept carries five
                thousand times the mass of metal per tonne of rock. The
                comparison is not economically meaningful, because uranium and
                gold sit at very different prices per pound, but it explains why
                newcomers reading uranium releases sometimes think the numbers
                are typos.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Most of the world&apos;s uranium is mined at grades between
                0.05% and 0.3% U3O8. The Athabasca Basin in northern
                Saskatchewan is the reason 1% is spoken of as merely &quot;high
                grade&quot; rather than as extraordinary. Its unconformity-type
                deposits routinely grade 1% to 5%, and the richest orebodies
                have run above 15% U3O8 over widths that can be mined — grades
                so high that the ore is handled remotely because of its
                radioactivity. When an Athabasca junior reports a hole at 1%
                over ten metres, it is a strong result. When a sandstone
                explorer in Wyoming reports 0.1% over the same width, it may
                also be a strong result, if the host rock is amenable to in-situ
                recovery. The number means nothing without the deposit type.
              </p>
              <div className="bg-slate-800 border-l-4 border-gold-500 p-5 my-6">
                <h3 className="text-base font-bold text-gold-400 mb-2">
                  Grade times thickness
                </h3>
                <p className="text-slate-300 mb-0 text-sm">
                  Uranium releases often quote a grade-thickness product (GT),
                  which is the grade in percent multiplied by the intercept
                  length in metres. It is the single number that best predicts
                  whether an intercept can be mined. A 2% hole over 5 m and a
                  0.5% hole over 20 m have the same GT of 10, and for
                  underground mining in the Basin they are worth roughly the
                  same. Our guide to{" "}
                  <Link
                    href="/guides/how-to-interpret-mining-drill-results"
                    className="text-gold-400 hover:underline"
                  >
                    interpreting drill results
                  </Link>{" "}
                  covers true width, which applies to uranium exactly as it does
                  to gold.
                </p>
              </div>
            </section>

            {/* Section 3 — Geography */}
            <section id="geography" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Where uranium comes from
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Uranium production is concentrated in a handful of countries,
                and junior uranium mining companies cluster in an even smaller
                number of districts. Knowing them matters, because the same
                grade in a different district can imply a completely different
                mining method, permitting regime, and buyer.
              </p>
              <ul className="list-disc pl-6 space-y-3 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    Athabasca Basin, Saskatchewan.
                  </strong>{" "}
                  The highest-grade uranium district on earth and the home of
                  most TSX uranium companies. Deposits sit at the unconformity
                  between the Basin&apos;s sandstone and the basement rocks
                  beneath it. Depth to that unconformity increases from a few
                  tens of metres at the Basin margins to well over a kilometre
                  toward the centre, which is why the eastern and southern edges
                  are so heavily staked. Saskatchewan has a mature regulatory
                  framework for uranium, operating mills, and decades of
                  institutional knowledge; it also has the harsh winters and
                  remote logistics that make every drill metre expensive.
                  Searches for the best junior uranium companies in Saskatchewan
                  are, in practice, searches for the Basin.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Elliot Lake, Ontario.
                  </strong>{" "}
                  Canada&apos;s original uranium camp, mined from the 1950s
                  until the mid-1990s from low-grade conglomerate deposits. It
                  closed because the Athabasca Basin made its grades
                  uncompetitive, not because it ran out. The camp still attracts
                  juniors on the argument that low-grade uranium with rare-earth
                  by-products could work at higher prices; approach those claims
                  with the grade comparison above in mind.
                </li>
                <li>
                  <strong className="text-gold-400">Namibia.</strong> Large,
                  low-grade, open-pittable deposits hosted in granitic rocks and
                  in surficial calcrete. Namibia has been mining uranium since
                  the 1970s, has a supportive government, and hosts several of
                  the world&apos;s largest mines by tonnage. The trade-off is
                  grade an order of magnitude below the Basin, offset by mining
                  at surface in a desert.
                </li>
                <li>
                  <strong className="text-gold-400">Kazakhstan.</strong> The
                  largest producer by a wide margin, almost entirely from
                  in-situ recovery in sandstone-hosted deposits. Kazakh
                  production is state-controlled and juniors have little
                  presence, but its cost structure sets the floor the rest of
                  the world has to compete with. When Kazakhstan flexes output
                  up or down, spot notices.
                </li>
                <li>
                  <strong className="text-gold-400">
                    United States: Wyoming and Texas.
                  </strong>{" "}
                  Sandstone-hosted roll-front deposits mined by in-situ
                  recovery. Grades are low, capital costs are modest, and
                  several facilities were built in the last cycle and put on
                  standby when prices fell — the restart candidates discussed
                  below. Permitting runs through both federal and state
                  agencies, and Texas and Wyoming have each taken on primacy for
                  parts of it. New Mexico and the Colorado Plateau carry
                  historical production and a very different political climate.
                </li>
                <li>
                  <strong className="text-gold-400">Australia.</strong> Holds
                  the largest uranium resource base in the world and mines a
                  fraction of it. Uranium mining is permitted federally but
                  banned or effectively blocked in several states, so an
                  Australian junior&apos;s prospects depend as much on which
                  state its ground sits in as on what is under it. Read the
                  state name before the grade.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Uranium sits on the critical minerals lists of Canada, the
                United States, and others, which shapes government funding,
                permitting priority, and in some cases who a project may be sold
                to. Our{" "}
                <Link
                  href="/guides/critical-minerals-guide"
                  className="text-gold-400 hover:underline"
                >
                  critical minerals guide
                </Link>{" "}
                explains how those lists work, and the{" "}
                <Link
                  href="/glossary/critical-minerals"
                  className="text-gold-400 hover:underline"
                >
                  glossary entry
                </Link>{" "}
                gives the short version.
              </p>
            </section>

            {/* Section 4 — Deposit types */}
            <section id="deposit-types" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Deposit types, and why ISR changes the economics
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                There are more than a dozen recognised uranium deposit types,
                but two of them account for most junior activity and most of the
                confusion about grade.
              </p>
              <h3 className="text-xl font-semibold text-slate-200 mb-3">
                Unconformity-related deposits
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                These form where oxidised, uranium-bearing fluids moving through
                a sandstone basin met reducing conditions along faults at the
                contact with older basement rock. The uranium dropped out in
                compact, extremely high-grade pods. The Athabasca Basin is the
                type example and hosts nearly all of the world&apos;s known
                ones; northern Australia has the rest. They are small in
                footprint and hard to find — an explorer may drill dozens of
                holes into the right structure before hitting one — and once
                found they are mined underground, often with remote equipment
                and ground-freezing to control water. High grade pays for all of
                that. The exploration model is well understood: follow the
                graphitic basement conductors, map the alteration in the
                sandstone above them, and drill where the structure cuts the
                unconformity.
              </p>
              <h3 className="text-xl font-semibold text-slate-200 mb-3">
                Sandstone-hosted deposits and in-situ recovery
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Roll-front and tabular sandstone deposits form where groundwater
                carrying dissolved uranium hit a reducing boundary in a
                permeable sandstone and dropped it out along a curved front.
                Grades are low, often under 0.1% U3O8, and in a conventional
                mine they would not be worth digging. What makes them economic
                is that the host rock is still permeable and still below the
                water table, so the process that concentrated the uranium can be
                run in reverse. In-situ recovery (ISR) pumps an oxygenated
                solution down injection wells, lets it dissolve the uranium as
                it moves through the sandstone, and pumps it back up through
                recovery wells to a plant that strips the uranium out.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                ISR changes the economics in three ways. There is no mine, no
                mill, and no tailings facility, so the capital cost of a project
                can be a small fraction of a conventional operation. Production
                can be scaled up wellfield by wellfield rather than committed
                all at once. And a facility that has been shut down can, in
                principle, be restarted by drilling new wells rather than by
                rebuilding a plant. The price of that flexibility is a hard
                dependence on hydrogeology: the ore has to sit in a confined
                aquifer, the ground has to be permeable enough to push solution
                through, and the operator has to restore the groundwater
                afterward to a regulator&apos;s satisfaction. A sandstone
                deposit above the water table, or in a formation too tight to
                flow, is a low-grade uranium deposit with none of the ISR
                advantages, however the presentation is titled.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                When you read a resource for either type, the resource category
                matters as much as the pounds. A resource in the inferred
                category may be all a junior has after a first program, and that
                is fine at the exploration stage; it becomes a problem when a
                company runs preliminary economics on it as though it were
                measured. Our guide to{" "}
                <Link
                  href="/guides/inferred-vs-indicated-vs-measured-resources"
                  className="text-gold-400 hover:underline"
                >
                  inferred, indicated and measured resources
                </Link>{" "}
                applies without modification, and the{" "}
                <Link
                  href="/glossary/mineral-resource"
                  className="text-gold-400 hover:underline"
                >
                  mineral resource glossary entry
                </Link>{" "}
                is the one-paragraph version.
              </p>
            </section>

            {/* Section 5 — How to evaluate */}
            <section id="how-to-evaluate" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                How to evaluate a junior uranium explorer
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The general junior-mining checklist — management track record,
                share structure, cash runway, warrant overhang, insider
                ownership — applies here in full. What follows is the uranium
                overlay.
              </p>
              <ol className="list-decimal pl-6 space-y-4 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    Grade and depth, together.
                  </strong>{" "}
                  In the Athabasca Basin the depth to the unconformity is the
                  first thing to establish. A 2% intercept at 200 m and a 2%
                  intercept at 900 m are not comparable: the deeper one costs
                  several times more per hole to find and, if it becomes a
                  deposit, requires a shaft and ground control that only a very
                  large orebody can justify. Companies on the Basin margins
                  trade partly on that shallowness. Outside the Basin, the
                  question inverts — a sandstone target is only interesting if
                  it is deep enough to be saturated and shallow enough to drill
                  wells cheaply.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Proximity to a mill, and who owns it.
                  </strong>{" "}
                  Uranium ore cannot be trucked to a custom mill the way gold
                  ore sometimes can, because there are very few licensed uranium
                  mills and each is owned by a producer with its own feed to
                  prioritise. A junior with a discovery within haul distance of
                  an existing mill has a path to production that does not
                  involve permitting and building a mill of its own — but only
                  if the owner wants the feed. Toll-milling arrangements exist
                  and have been struck, but they are negotiated from a weak
                  position. Look for what the company says about processing in
                  its technical reports, not its slides; our guide to{" "}
                  <Link
                    href="/guides/how-to-read-ni-43-101-report"
                    className="text-gold-400 hover:underline"
                  >
                    reading an NI 43-101 report
                  </Link>{" "}
                  shows where that section lives.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Permitting timelines are longer than for gold.
                  </strong>{" "}
                  A uranium mine is a nuclear facility in the eyes of most
                  regulators. In Canada it needs a licence from the federal
                  nuclear regulator on top of the provincial mining and
                  environmental approvals, and the environmental assessment
                  process involves Indigenous consultation that cannot be
                  rushed. In the United States, an ISR facility needs a source
                  material licence and underground injection permits alongside
                  the state approvals. The realistic path from discovery to
                  production in the Basin is measured in decades, not years, and
                  a junior that draws it as five years on a slide is either
                  planning to sell the project or has not read its own
                  regulator&apos;s guidance.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Conversion and enrichment are outside a junior&apos;s
                    control.
                  </strong>{" "}
                  Even if a junior finds, permits, and builds a mine, its
                  yellowcake has to pass through conversion and enrichment
                  capacity that is concentrated in a few countries and a few
                  companies, and that has at times been the tightest link in the
                  chain. A bottleneck there can hold back utility demand for
                  U3O8 regardless of how the mine side looks. This is not a
                  reason to avoid the sector; it is a reason to be sceptical of
                  any thesis that treats mined supply as the only variable.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The cycle has ended two rallies already.
                  </strong>{" "}
                  In 2007 the uranium spot price roughly tripled in under a year
                  on a supply scare, hundreds of juniors were formed to chase
                  it, and the price then fell by more than half before the
                  broader financial crisis arrived. Most of those juniors were
                  gone within three years. In 2011 the Fukushima accident cut
                  demand overnight as Japan shut its fleet and Germany announced
                  its exit, and the sector spent the following decade in a bear
                  market that closed mines and emptied the junior end of the
                  market almost entirely. Any evaluation of junior uranium
                  stocks has to include the question: if spot halves next year,
                  does this company survive to the next cycle? The answer is
                  usually in the cash balance and the burn rate.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Compare against peers, not against the story.
                  </strong>{" "}
                  Enterprise value per pound in the ground is the standard
                  sector metric, and it only means something beside other
                  companies at the same stage in the same district. Our{" "}
                  <Link
                    href="/investor-tools/peer-comparison"
                    className="text-gold-400 hover:underline"
                  >
                    peer comparison tool
                  </Link>{" "}
                  lets you line up companies from the database on the same
                  fields, and the{" "}
                  <Link
                    href="/investor-tools/catalyst-calendar"
                    className="text-gold-400 hover:underline"
                  >
                    catalyst calendar
                  </Link>{" "}
                  shows which of them have drill results, resource updates or
                  permit decisions pending.
                </li>
              </ol>
            </section>

            {/* Section 6 — Explorers, developers, restarts */}
            <section id="explorers-developers-restarts" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Explorers, developers, and near-term restarts
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                &quot;Junior uranium stocks&quot; is a label that hides three
                different businesses. Sorting a company into the right one is
                the first step in valuing it.
              </p>
              <div className="overflow-x-auto mb-6">
                <table className="w-full border border-slate-700 text-slate-300 text-sm">
                  <thead className="bg-slate-800">
                    <tr>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Stage
                      </th>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        What it owns
                      </th>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        What moves the stock
                      </th>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Main risk
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        Explorer
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Claims, geophysics, maybe a few drill holes
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Drill results, spot price, neighbours&apos; discoveries
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Never finds anything; dilutes to keep drilling
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        Developer
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        A compliant resource, economic studies, permits in
                        progress
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Resource growth, study results, permit milestones, spot
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Permitting delay; capital cost; mill access
                      </td>
                    </tr>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2 font-semibold">
                        Restart
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        A licensed mine or ISR plant on care and maintenance
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Term contracts signed, restart timing, spot
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Restart costs more and yields less than modelled
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p className="text-slate-300 mb-4 leading-relaxed">
                An <strong>explorer</strong> is a bet on discovery. In the Basin
                the odds per hole are long and the prize is large; the relevant
                questions are whether the target is on a real conductor, how
                deep it is, and how many holes the treasury can fund. Most
                explorers never get past this stage, and that is the nature of
                the business rather than a criticism.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A <strong>developer</strong> has already found something and has
                a resource estimate to show for it. Its value is a function of
                the pounds in the ground, the confidence category those pounds
                are in, the grade, the likely mining method, and how far along
                the permits are. Developers are where the permitting-timeline
                point bites hardest, because the market prices them on a
                production date that keeps slipping.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A <strong>near-term restart</strong> owns a facility that
                produced in a previous cycle. In the United States that usually
                means an ISR plant; in other jurisdictions it can mean a
                conventional mine and mill. The restart argument is that the
                hardest part — the licence — already exists, so production can
                resume within a year or two of a decision. The market tends to
                reward these first when spot rises, and to discover afterward
                that wellfields have to be redrilled, staff rehired, and
                contracts signed at whatever the term price is at the time.
                Watch for the signed offtake contracts, which are the only proof
                that a restart is real.
              </p>
            </section>

            {/* Section 7 — Screening the list */}
            <section id="screening-the-list" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Screening a uranium mining companies list
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Most searches for a uranium mining stocks list or a set of TSX
                uranium companies end up on a brokerage page that lists tickers
                with no context. Our company database takes a different route:
                every company is tagged by commodity, and the{" "}
                <Link
                  href="/companies/commodity/uranium"
                  className="text-gold-400 hover:underline"
                >
                  uranium mining companies list
                </Link>{" "}
                is simply every profile in the database with uranium as a
                primary or secondary commodity. Because uranium is a listed
                critical mineral, most of the same companies also appear on the{" "}
                <Link
                  href="/companies/commodity/critical-minerals"
                  className="text-gold-400 hover:underline"
                >
                  critical minerals companies page
                </Link>
                , alongside the lithium, graphite and rare-earth names.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Each profile carries the projects, the resource estimates we
                have parsed from technical reports, the drill results, the
                financing history and the news releases scraped from the
                company&apos;s own site. That is enough to run the screen this
                guide describes without opening a single investor deck:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">Jurisdiction first.</strong>{" "}
                  Sort the list by project location. Saskatchewan, Wyoming,
                  Texas and Namibia get a second look; a state with a ban goes
                  to the bottom regardless of grade.
                </li>
                <li>
                  <strong className="text-gold-400">Then stage.</strong> Sort
                  the survivors into explorer, developer or restart using the
                  table above. A resource estimate on the profile means at least
                  developer; a licensed plant means restart.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Then grade and depth.
                  </strong>{" "}
                  Open the drill results. In the Basin, note the depth of the
                  best intercepts as well as their grade-thickness. In
                  sandstone, note whether the company describes the target as
                  ISR-amenable and what it says about the aquifer.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Then cash and financing.
                  </strong>{" "}
                  The financing history shows how often the company has had to
                  raise, at what price, and with how many warrants. A company
                  that is raising now appears on{" "}
                  <Link
                    href="/open-financings"
                    className="text-gold-400 hover:underline"
                  >
                    open financings
                  </Link>
                  , where the terms are laid out beside every other junior
                  raising at the same time.
                </li>
                <li>
                  <strong className="text-gold-400">Then peers.</strong> Take
                  the three or four that survive and put them side by side in
                  the peer comparison tool. The one that looks cheapest per
                  pound is not automatically the answer — it is usually cheap
                  for a reason the profile will show you.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The list is only as current as our last scrape of each
                company&apos;s site, and resource figures come from the
                technical reports we have processed, so confirm anything you
                intend to act on against the company&apos;s own filings. The
                list is a starting point for junior uranium mining companies
                research, not a substitute for it.
              </p>
            </section>

            {/* CTA */}
            <section className="mb-16">
              <div className="bg-gradient-to-br from-gold-500/10 to-amber-500/10 border border-gold-500/30 rounded-xl p-8">
                <h2 className="text-2xl font-bold text-gold-400 mb-3">
                  Start with the list
                </h2>
                <p className="text-slate-300 mb-4">
                  Every uranium-tagged company in the database — Athabasca Basin
                  explorers, US ISR developers and restarts, and the African and
                  Australian names — with projects, resources, drill results and
                  financing history on one profile each.
                </p>
                <Link
                  href="/companies/commodity/uranium"
                  className="inline-flex items-center gap-2 bg-gold-500 hover:bg-gold-400 text-slate-900 font-bold px-6 py-3 rounded-lg transition-colors"
                >
                  Browse uranium exploration stocks →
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
                    How to Evaluate Junior Mining Stocks (Pillar Guide) →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/critical-minerals-guide"
                    className="text-gold-400 hover:underline"
                  >
                    Critical Minerals Guide →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/how-to-read-ni-43-101-report"
                    className="text-gold-400 hover:underline"
                  >
                    How to Read an NI 43-101 Report →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/inferred-vs-indicated-vs-measured-resources"
                    className="text-gold-400 hover:underline"
                  >
                    Inferred vs Indicated vs Measured Resources →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/how-to-interpret-mining-drill-results"
                    className="text-gold-400 hover:underline"
                  >
                    How to Read Mining Drill Results →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/companies/commodity/uranium"
                    className="text-gold-400 hover:underline"
                  >
                    Uranium Companies in the Database →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/glossary/uranium-u3o8"
                    className="text-gold-400 hover:underline"
                  >
                    Glossary: Uranium (U3O8) →
                  </Link>
                </li>
              </ul>
            </section>

            <AskSocratesBlock
              guide="junior-uranium-stocks"
              prompts={SOCRATES_PROMPTS}
              compact
            />

            <RelatedResources
              slugs={[
                "peer-comparison",
                "catalyst-calendar",
                "ni43-101-analyzer",
              ]}
              extra={[OPEN_FINANCINGS, COMPANY_DATABASE]}
              intro={`A uranium junior only means something beside its peers and its next catalyst. These run on the same ${FLOORS.companies} company dataset this guide draws on:`}
            />
          </article>
        </div>
      </div>
    </>
  );
}

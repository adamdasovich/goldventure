import type { Metadata } from "next";
import { FLOORS } from "@/lib/countFloors";
import {
  routeModifiedIso,
  routeModifiedLong,
} from "@/lib/routeLastModified";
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

const CANONICAL =
  "https://juniorminingintelligence.com/guides/how-to-evaluate-junior-mining-stocks";

export const metadata: Metadata = {
  title: {
    absolute: "How to Evaluate Junior Mining Stocks: A 10-Point Checklist",
  },
  description:
    "A ten-point junior mining due diligence checklist: management, share structure, cash runway, jurisdiction, drill results, valuation and warning signs.",
  keywords: [
    "how to evaluate junior mining stocks",
    "junior mining due diligence",
    "junior mining investment strategy for beginners",
    "how to identify quality junior mining companies",
    "junior mining stock analysis",
    "how to build a junior mining stock portfolio",
    "how to identify junior mining takeover targets",
    "gold junior mining stock warning signs",
    "early stage mining stock evaluation",
    "junior mining checklist",
  ],
  openGraph: {
    title: "How to Evaluate Junior Mining Stocks: A 10-Point Checklist",
    description:
      "The due diligence checklist experienced investors run on every junior: people, share structure, cash, jurisdiction, drill results, resources, valuation and red flags.",
    type: "article",
    url: CANONICAL,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "How to Evaluate Junior Mining Stocks",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "How to Evaluate Junior Mining Stocks — 10-Point Checklist",
    description:
      "People, share structure, cash runway, jurisdiction, drill results, resources, valuation and the warning signs that separate substance from promotion.",
    images: ["/og-image.png"],
  },
  alternates: {
    canonical: CANONICAL,
  },
};

const articleSchema = {
  "@context": "https://schema.org",
  "@type": "Article",
  headline: "How to Evaluate a Junior Mining Stock: A 10-Point Checklist",
  description:
    "A practical junior mining due diligence checklist covering management, share structure and dilution, cash runway, jurisdiction, project stage, drill results, resource quality, shareholder register, valuation versus peers and promotion warning signs, plus portfolio construction and takeover-target criteria.",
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
  dateModified: routeModifiedIso("/guides/how-to-evaluate-junior-mining-stocks"),
  mainEntityOfPage: { "@type": "WebPage", "@id": CANONICAL },
  about: [
    { "@type": "Thing", name: "Junior Mining Stocks" },
    { "@type": "Thing", name: "Investment Due Diligence" },
  ],
};

const faqSchema = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: [
    {
      "@type": "Question",
      name: "How do you evaluate junior mining stocks?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Work through the same ten questions every time: who runs the company and how much of their own money is in it; how many shares and warrants exist and how fast the count is growing; how many months of cash remain at the current burn rate; whether the jurisdiction permits mines; what stage the project is at and what the next catalyst is; how wide, rich and continuous the drill results are; how much of the resource is Inferred versus Indicated or Measured; who else owns the stock; what enterprise value per ounce looks like against peers; and whether the news flow is drilling or promotion. No single answer decides it. The pattern across all ten does.",
      },
    },
    {
      "@type": "Question",
      name: "What is junior mining due diligence for beginners?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "For a beginner, junior mining due diligence means reading the company's own filings rather than its promotional material. Start with the latest financial statements to find cash on hand and quarterly spending. Read the most recent NI 43-101 technical report summary to see what has actually been defined in the ground. Read the last two years of press releases in order, noting whether each one reports drilling, a financing or something vaguer. Check the share count today against two years ago. That is a few hours of work, and it eliminates most of the companies that later turn out to be traps. Only after that does it make sense to look at charts or price targets.",
      },
    },
    {
      "@type": "Question",
      name: "What are the biggest warning signs in a gold junior mining stock?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The most reliable gold junior mining stock warning signs are structural rather than geological. Paid stock promotion disclosed in fine print or discovered through a search of newsletter sites. A company that has changed its name or its flagship commodity more than once in a few years. Financings that arrive every few months while drilling news does not. Management with little personal money invested and no track record of building or selling a project. Press releases that lead with the highest single assay rather than the intercept. Warrants that dwarf the shares outstanding. Any one of these can have an innocent explanation; two or three together almost never do.",
      },
    },
    {
      "@type": "Question",
      name: "How do experienced investors evaluate junior mining companies differently?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Experienced investors spend most of their time on the things a press release does not lead with. They read the share structure and warrant overhang before the drill results. They calculate months of runway and expect a financing before the treasury runs dry, so they are rarely surprised by dilution. They judge drill results on width and continuity across holes rather than a single high-grade number, and they discount Inferred ounces heavily. They look at who else is on the register, because a major or a respected fund doing its own diligence is evidence. And they compare enterprise value per ounce against peers rather than reacting to the share price on its own.",
      },
    },
    {
      "@type": "Question",
      name: "How many junior mining stocks should be in a portfolio?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "There is no correct number, but the common rule of thumb among people who invest in the sector full time is somewhere between eight and fifteen names, sized so that a total loss on any one is survivable. Fewer than that and one failed drill program dominates the outcome; more than that and it becomes impossible to keep up with the filings and news flow that this kind of investing depends on. Most participants also keep the whole junior mining allocation to a minority of their overall portfolio, because the sector as a whole is cyclical and the majority of exploration companies never find an economic deposit.",
      },
    },
    {
      "@type": "Question",
      name: "How do you identify junior mining takeover targets?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Takeover targets tend to share a profile. They own a deposit large enough to matter to a producer, usually with a resource that is mostly Indicated or better and a study showing it can be built. The project sits in a jurisdiction where the acquirer already operates, often next to an existing mine or mill running out of ore. The share register is clean enough that a bid can succeed, and frequently a major already holds a strategic stake. And the seller is at the stage where the next step, building a mine, needs far more capital than a junior can raise. Buying on that profile requires patience: bids come when the acquirer is ready, not when the shareholder is.",
      },
    },
    {
      "@type": "Question",
      name: "What is enterprise value per ounce and why does it matter?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Enterprise value per ounce is the company's market capitalisation, plus debt, minus cash, divided by the ounces in its mineral resource. It is the most common yardstick for comparing resource-stage juniors, because it strips out share price and share count and asks what the market is paying for each ounce in the ground. It is only useful against peers at a similar stage, in similar jurisdictions, with similar resource categories: a Measured and Indicated ounce in a permitted Nevada project should be worth far more than an Inferred ounce with no study in a country with no mining code. Used that way, it is a quick check on whether a story stock has run ahead of what it has defined.",
      },
    },
  ],
};

/* Questions Socrates answers well from this guide's subject, written for
   the consolidated tools (one company's dossier, the screener, a release). */
const SOCRATES_PROMPTS = [
  {
    label: "Run the checklist on 1911 Gold",
    prompt:
      "Run a junior mining due-diligence checklist on 1911 Gold: management, share structure, cash position and runway, stage, latest drill results, resource, insider trading over 90 days, financing history and how the stock has done against its JMI index.",
  },
  {
    label: "Find small golds with insider buying",
    prompt:
      "Which gold juniors with a market cap under C$50 million had net insider buying in the last 90 days?",
  },
  {
    label: "Who runs Aston Bay?",
    prompt:
      "Who is on the management team and board of Aston Bay Holdings, and what have they done before?",
  },
];

export default function HowToEvaluateJuniorMiningStocksGuide() {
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
                  How to Evaluate Junior Mining Stocks
                </li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              How to Evaluate a Junior Mining Stock: A 10-Point Checklist
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              The junior mining due diligence routine experienced investors run
              on every company before they buy: people, share structure, cash,
              jurisdiction, stage, drill results, resources, the register,
              valuation, and the warning signs that separate substance from
              promotion.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>Updated: {routeModifiedLong("/guides/how-to-evaluate-junior-mining-stocks")}</span>
              <span>16 min read</span>
              <span>3,800 words</span>
            </div>
            <GuideAskRow
              guide="how-to-evaluate-junior-mining-stocks"
              topic="a junior miner"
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
              Most junior mining companies never find an economic deposit.
              Evaluating one is therefore less about spotting the winner than
              about{" "}
              <strong className="text-gold-400">
                eliminating the companies built to fail
              </strong>{" "}
              and then sizing what remains so you can survive being wrong.
            </p>
            <p className="text-slate-200 mb-3">
              Run the same ten checks on every name, in the same order:
            </p>
            <ol className="list-decimal pl-6 space-y-1 text-slate-200">
              <li>Management track record and skin in the game</li>
              <li>Share structure and dilution</li>
              <li>Cash runway</li>
              <li>Jurisdiction and permitting</li>
              <li>Project stage and the next catalyst</li>
              <li>Grade, width and continuity of drill results</li>
              <li>Resource quality and category</li>
              <li>Who else is invested</li>
              <li>Market cap versus peers and enterprise value per ounce</li>
              <li>Promotion versus substance</li>
            </ol>
            <p className="text-slate-300 mt-3 mb-0 text-sm">
              Geology is checks six and seven. Most of the money lost in this
              sector is lost on checks one, two, three and ten.
            </p>
          </div>

          {/* Table of contents */}
          <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              In this guide
            </h2>
            <ul className="space-y-1 text-slate-300 text-sm">
              <li>
                <a href="#why-a-checklist" className="hover:text-gold-400">
                  Why a checklist, and why this order
                </a>
              </li>
              <li>
                <a href="#management" className="hover:text-gold-400">
                  1. Management track record and skin in the game
                </a>
              </li>
              <li>
                <a href="#share-structure" className="hover:text-gold-400">
                  2. Share structure and dilution
                </a>
              </li>
              <li>
                <a href="#cash-runway" className="hover:text-gold-400">
                  3. Cash runway
                </a>
              </li>
              <li>
                <a href="#jurisdiction" className="hover:text-gold-400">
                  4. Jurisdiction and permitting
                </a>
              </li>
              <li>
                <a href="#project-stage" className="hover:text-gold-400">
                  5. Project stage and the next catalyst
                </a>
              </li>
              <li>
                <a href="#drill-results" className="hover:text-gold-400">
                  6. Grade, width and continuity of drill results
                </a>
              </li>
              <li>
                <a href="#resource-quality" className="hover:text-gold-400">
                  7. Resource quality
                </a>
              </li>
              <li>
                <a href="#who-else-is-invested" className="hover:text-gold-400">
                  8. Who else is invested
                </a>
              </li>
              <li>
                <a href="#valuation" className="hover:text-gold-400">
                  9. Market cap versus peers and EV per ounce
                </a>
              </li>
              <li>
                <a
                  href="#promotion-vs-substance"
                  className="hover:text-gold-400"
                >
                  10. Promotion versus substance
                </a>
              </li>
              <li>
                <a href="#portfolio" className="hover:text-gold-400">
                  How to build a junior mining stock portfolio
                </a>
              </li>
              <li>
                <a href="#takeover-targets" className="hover:text-gold-400">
                  What makes a takeover target
                </a>
              </li>
              <li>
                <a href="#worked-example" className="hover:text-gold-400">
                  Worked example: Example Exploration Corp.
                </a>
              </li>
              <li>
                <a href="#faq" className="hover:text-gold-400">
                  Frequently asked questions
                </a>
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
            placement="guide-how-to-evaluate-junior-mining-stocks"
            intro="Before you pick one, know what the group is doing. These are the JMI indexes of Canada's listed juniors, by commodity."
            className="mb-12"
          />

          <article className="prose prose-invert prose-slate max-w-none">
            {/* Why a checklist */}
            <section id="why-a-checklist" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Why a checklist, and why this order
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A{" "}
                <Link
                  href="/glossary/junior-mining-company"
                  className="text-gold-400 hover:underline"
                >
                  junior mining company
                </Link>{" "}
                is a business with no revenue, a finite pile of cash, and a
                story about rock. It survives by selling shares, and it wins
                only if the rock turns out to be worth more than it costs to
                mine. That makes junior mining stock analysis different from
                analysing almost any other equity. There is no earnings multiple
                to anchor on, the balance sheet tells you how long the company
                can live rather than what it is worth, and the single most
                important input, what is actually in the ground, is reported in
                a technical language most investors have never learned.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The order below is deliberate. Early stage mining stock
                evaluation should start with the things that are easy to verify
                and hard to fake: the people, the share count, and the cash. A
                junior with a weak structure can still put out spectacular drill
                results, and investors who lead with the geology routinely buy
                those results only to watch the gains disappear into a
                financing. The geological checks come in the middle, once the
                company has earned a closer look. The last check, promotion
                versus substance, is a final veto that overrides everything
                above it.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                None of this replaces reading the filings. Every point on the
                list can be answered from documents the company is legally
                required to publish: financial statements, the management
                discussion and analysis, the technical report, and the press
                release archive. If you cannot answer a question from those
                sources, treat the missing answer as the answer.
              </p>
            </section>

            <AskSocratesBlock
              guide="how-to-evaluate-junior-mining-stocks"
              heading="Run the checklist on a real company"
              intro="Every point above is a question Socrates can answer from the record: the share structure, the cash, who runs it, what the insiders did, and how the stock has done against its index."
              prompts={SOCRATES_PROMPTS}
            />

            {/* 1 */}
            <section id="management" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                1. Management track record and skin in the game
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Ask two questions. Has this team ever taken a project from
                discovery to a sale, a joint venture with a major, or a mine?
                And how much of their own money is in the stock today, at prices
                comparable to what you would pay?
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The first question is answered by the biographies in the annual
                information form and by searching each name against past
                companies. Look for the outcome, not the title. A chief
                executive who has run four juniors that each raised money,
                drilled a little, and faded into a name change has a track
                record; it is just not the one you want. A geologist who was on
                the team that found a deposit later bought by a producer has a
                different one. Be alert to biographies that list associations
                with famous discoveries without saying what the person actually
                did there.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The second question is answered by insider filings. Options
                granted at a low price are not skin in the game; shares bought
                in the market or in financings on the same terms as outside
                investors are. Watch what insiders do around raises. A
                management team that participates in its own{" "}
                <Link
                  href="/glossary/private-placement"
                  className="text-gold-400 hover:underline"
                >
                  private placement
                </Link>{" "}
                is telling you something; one that sells into the liquidity a
                promotion creates is telling you something else. Total insider
                ownership that is very small relative to management compensation
                is one of the more dependable gold junior mining stock warning
                signs.
              </p>
            </section>

            {/* 2 */}
            <section id="share-structure" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                2. Share structure and dilution
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A junior pays for everything with shares, so the share structure
                is the company&apos;s real cost history. You need three numbers:
                shares outstanding today, the fully diluted count including
                options and{" "}
                <Link
                  href="/glossary/warrant"
                  className="text-gold-400 hover:underline"
                >
                  warrants
                </Link>
                , and the shares outstanding two or three years ago. The gap
                between the first and the third tells you how much dilution the
                company has needed to get where it is. The gap between the first
                and the second tells you how much is still coming.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Warrant overhang matters more than most beginners appreciate.
                Warrants issued in past financings sit above the current price
                waiting to be exercised, and each rally into their strike price
                meets a wave of selling as holders exercise and sell the
                underlying stock. A company whose warrants outnumber a large
                fraction of its shares can struggle to hold a re-rating even
                after real news. Our guide to{" "}
                <Link
                  href="/guides/private-placements-and-warrants"
                  className="text-gold-400 hover:underline"
                >
                  private placements and warrants
                </Link>{" "}
                explains how these instruments are structured and why the terms
                of the last raise predict the behaviour of the next rally.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Then read the past financings themselves. Were they priced at a
                premium or a discount to market? Did the discount widen each
                time? Did the warrant coverage rise from a half warrant to a
                full warrant? Each of those is the market telling you it
                required more compensation to fund the company. The{" "}
                <Link
                  href="/closed-financings"
                  className="text-gold-400 hover:underline"
                >
                  closed financings database
                </Link>{" "}
                lists completed raises with their pricing and warrant terms, and
                the{" "}
                <Link
                  href="/investor-tools/dilution-tracker"
                  className="text-gold-400 hover:underline"
                >
                  dilution tracker
                </Link>{" "}
                puts the share-count history on one chart so the trend is
                impossible to miss.
              </p>
            </section>

            {/* 3 */}
            <section id="cash-runway" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                3. Cash runway: treasury versus burn
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Take cash and short-term investments from the latest balance
                sheet. Take the cash used in operating and investing activities
                over the last two or three quarters from the cash flow statement
                and average it. Divide. The result is the number of months the
                company can operate before it must raise money again, and it is
                the single most predictive number in junior mining due diligence
                for what happens to the share price over the next year.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The reason is mechanical. A company with less than six months of
                runway will finance soon, and financings are almost always
                priced at a discount to market with a warrant attached. Buying
                ahead of that raise means buying at a worse price than the
                financing participants, then watching their paper come free
                trading a few months later. A company with two years of cash
                after a drill program is a different proposition: it can wait
                for results, drill a follow-up, and raise from a position of
                strength.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Burn is not constant. A drill season can consume in one quarter
                what the company spent in the previous three, so read the
                planned program against the treasury rather than trusting an
                average alone. For how the raise itself is likely to be
                structured, and the difference between a bought deal, a brokered
                placement and a non-brokered one, see{" "}
                <Link
                  href="/guides/how-junior-mining-companies-raise-money"
                  className="text-gold-400 hover:underline"
                >
                  how junior mining companies raise money
                </Link>
                .
              </p>
            </section>

            {/* 4 */}
            <section id="jurisdiction" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                4. Jurisdiction and permitting
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A deposit is worth what someone will pay to build it, and no one
                pays much for a deposit that cannot be permitted. The
                jurisdiction question is not only political stability. It is
                whether mines have actually been permitted and built there in
                the last decade, how long that took, what the royalty and tax
                regime does to project economics, whether there is
                infrastructure, and whether local communities and indigenous
                groups have a defined role in the process.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The practical test is to find the most recent comparable mine to
                reach production in the same region and ask how many years
                passed between its discovery and its first pour. If the answer
                is fifteen years, that is the timeline a junior in that region
                is implicitly asking you to underwrite. Established mining
                districts with recent build-outs price at a premium for a
                reason; frontier jurisdictions offer more geology per dollar and
                demand a much bigger discount in return.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Also check the tenure itself. Is the property held as granted
                mineral claims, an exploration licence with a fixed term, or an
                option agreement with payments still owed to a vendor? Option
                payments and work commitments are real liabilities that sit
                outside the balance sheet and can consume the treasury from
                point three.
              </p>
            </section>

            {/* 5 */}
            <section id="project-stage" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                5. Project stage and the next catalyst
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Junior projects move along a recognised sequence: grassroots
                prospecting and geochemistry, first-pass drilling, a discovery
                hole, resource definition drilling, a maiden resource, a
                preliminary economic assessment, pre-feasibility, feasibility,
                permitting, and construction. Each stage has a different risk
                profile and, historically, a different pattern of share price
                behaviour. The most dramatic re-ratings tend to happen around a
                genuine discovery; the long, grinding period between a maiden
                resource and a feasibility study is where many investors lose
                patience.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Know exactly which stage the company is at and what the next
                concrete event is. A good junior can tell you in a sentence:
                assays from a twelve-hole program are expected in the next
                quarter, or an updated resource is due after the winter program.
                Vagueness here is a warning. If the company has been
                &quot;advancing toward a resource&quot; for three years, the
                catalyst calendar is empty.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The{" "}
                <Link
                  href="/investor-tools/catalyst-calendar"
                  className="text-gold-400 hover:underline"
                >
                  catalyst calendar
                </Link>{" "}
                tracks announced milestones across the companies in our
                database, which is useful both for timing an entry and for
                checking whether a company has a habit of missing its own
                deadlines.
              </p>
            </section>

            {/* 6 */}
            <section id="drill-results" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                6. Grade, width and continuity of drill results
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A press release will lead with its best number. Your job is to
                find the three numbers that matter and put the headline in
                context. Grade is the concentration of metal, usually in grams
                per tonne for gold, and what counts as good depends entirely on
                whether the deposit could be mined from an open pit or
                underground; our{" "}
                <Link
                  href="/guides/gold-grade-explained"
                  className="text-gold-400 hover:underline"
                >
                  gold grade guide
                </Link>{" "}
                sets out the thresholds by mining method. Width is the length of
                the intercept, and whether it is true width or drilled length.
                Continuity is whether the same mineralisation shows up in
                neighbouring holes at a spacing that could support a resource.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A single narrow bonanza intercept makes a great headline and a
                poor deposit. Fifty metres of one gram per tonne, repeated
                across a dozen holes on a consistent spacing, is a far better
                sign of something mineable. Also look at the holes that did not
                make the headline: a release that reports the best hole and
                buries or omits the rest is showing you the top of the
                distribution, not the deposit. The grade-times-width product,
                the cut-off used, and whether the reported interval includes
                long stretches of barren rock all change what an intercept
                means. Our guide on{" "}
                <Link
                  href="/guides/how-to-interpret-mining-drill-results"
                  className="text-gold-400 hover:underline"
                >
                  how to interpret mining drill results
                </Link>{" "}
                walks through each of those with worked examples and the common
                press-release tricks.
              </p>
            </section>

            {/* 7 */}
            <section id="resource-quality" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                7. Resource quality: Inferred, Indicated, Measured, and reading
                the NI 43-101
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Once a company has a{" "}
                <Link
                  href="/glossary/mineral-resource"
                  className="text-gold-400 hover:underline"
                >
                  mineral resource
                </Link>
                , the headline ounce number is less important than how those
                ounces are categorised. Inferred resources are estimated from
                limited sampling and carry so much uncertainty that they cannot
                be used in a feasibility study. Indicated resources have enough
                drilling to support mine planning. Measured resources are the
                most confident. A company advertising three million ounces that
                are almost entirely Inferred has a very different asset from one
                with one and a half million ounces Measured and Indicated. The{" "}
                <Link
                  href="/guides/inferred-vs-indicated-vs-measured-resources"
                  className="text-gold-400 hover:underline"
                >
                  Inferred vs Indicated vs Measured guide
                </Link>{" "}
                explains what each category requires and how much of an Inferred
                resource typically survives infill drilling.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Then open the technical report itself rather than the summary.
                The sections that matter for an investor are the cut-off grade
                and the metal price assumption used to define the resource, the
                pit-constrained or underground shape it was reported within, the
                metallurgical test work and recoveries, and the identity and
                independence of the{" "}
                <Link
                  href="/glossary/qualified-person"
                  className="text-gold-400 hover:underline"
                >
                  qualified person
                </Link>{" "}
                who signed it. A resource calculated at an aggressive metal
                price and a low cut-off can be double the size of the same
                deposit reported conservatively. Our guide on{" "}
                <Link
                  href="/guides/how-to-read-ni-43-101-report"
                  className="text-gold-400 hover:underline"
                >
                  how to read an NI 43-101 report
                </Link>{" "}
                shows where each of these items lives in the document and which
                ones are most often glossed over in the press release.
              </p>
            </section>

            {/* 8 */}
            <section id="who-else-is-invested" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                8. Who else is invested
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The shareholder register is evidence that someone else has done
                the work. A major producer holding a strategic stake has usually
                run its own geologists over the core and negotiated access to
                the data room; that is diligence you cannot buy. A specialist
                resource fund with a long record in the sector is a weaker but
                still meaningful signal. Insiders buying in the open market are
                the third leg, and were covered under point one.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Read the register for what is absent as well. A company whose
                financings are consistently placed with retail investors and
                newsletter subscribers, with no institution or strategic partner
                participating over several years, has been unable to convince
                the people best equipped to judge it. Also check the terms on
                which a major came in: a stake bought at a premium with a right
                to earn into the project is a stronger endorsement than shares
                picked up cheaply in a distressed financing.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Strategic investment often comes with a technical committee, a
                right of first refusal, or a joint venture earn-in. Those terms
                tell you how seriously the partner takes the project, and they
                also constrain what a future acquirer can do, which matters for
                the takeover discussion below.
              </p>
            </section>

            {/* 9 */}
            <section id="valuation" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                9. Market cap versus peers and enterprise value per ounce
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Share price on its own says nothing. A one-dollar stock with
                three hundred million shares is a larger company than a
                five-dollar stock with twenty million. Start from market
                capitalisation, use the fully diluted count if the warrants are
                close to the money, add debt, subtract cash, and you have
                enterprise value: what the market is paying for the project
                itself.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                For a company with a resource, divide enterprise value by the
                ounces in the ground to get enterprise value per ounce, and
                compare it against peers at the same stage, in comparable
                jurisdictions, with a similar mix of resource categories. The
                comparison only works within that peer set. Measured and
                Indicated ounces in a permitted project in an established
                district command far more per ounce than Inferred ounces in a
                frontier jurisdiction, and a deposit with a positive economic
                study is priced differently from one without. The{" "}
                <Link
                  href="/investor-tools/peer-comparison"
                  className="text-gold-400 hover:underline"
                >
                  peer comparison tool
                </Link>{" "}
                builds this comparison from the company database, and the{" "}
                <Link
                  href="/companies/commodity/gold"
                  className="text-gold-400 hover:underline"
                >
                  gold company listings
                </Link>{" "}
                are a starting point for assembling a peer set by hand.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                For a company without a resource, there is no denominator, and
                the honest answer is that valuation is a judgement about
                probability. Compare its enterprise value to what a maiden
                resource of plausible size would be worth at peer multiples, and
                ask whether the market is already paying for the discovery. A
                pre-resource explorer valued like a resource-stage company has
                priced in success it has not yet delivered.
              </p>
            </section>

            {/* 10 */}
            <section id="promotion-vs-substance" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                10. Promotion versus substance
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Every junior promotes itself; it has to, because it needs
                investors to fund the next program. The question is whether
                promotion is a means or the business. This is the veto check: a
                company can pass the previous nine on paper and still be a
                vehicle for selling stock rather than finding a mine.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The clearest red flags, and the ones that turn up most often in
                the gold junior mining stock warning signs investors search for
                after the fact:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">Paid promotion.</strong>{" "}
                  Newsletter coverage, sponsored articles and social media
                  campaigns that the company or a third party has paid for.
                  Disclosure is often buried in a disclaimer. Search the company
                  name alongside &quot;compensation&quot; and
                  &quot;disclaimer&quot; and read the marketing budget line in
                  the financial statements.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Constant name changes.
                  </strong>{" "}
                  A company that has been a lithium explorer, then a gold
                  explorer, then a uranium explorer, changing its name each time
                  the sector rotated, is following the money rather than the
                  geology.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Serial financings without drilling.
                  </strong>{" "}
                  Read the press release archive in order and count. If
                  financings and marketing announcements outnumber technical
                  results over two years, the treasury is being spent on
                  something other than the ground. The{" "}
                  <Link
                    href="/reports/financings"
                    className="text-gold-400 hover:underline"
                  >
                    financing reports
                  </Link>{" "}
                  make this count straightforward.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Headline engineering.
                  </strong>{" "}
                  Leading with a single assay rather than an intercept, quoting
                  gold-equivalent grades at generous metal prices, or reporting
                  drilled length as if it were true width.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Volume without news.
                  </strong>{" "}
                  Trading volume that spikes on days with no filing is usually a
                  campaign, and it usually ends with a financing.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                One of these can have an innocent explanation. Two or three in
                the same company rarely do. The{" "}
                <Link
                  href="/investor-tools/due-diligence"
                  className="text-gold-400 hover:underline"
                >
                  due diligence tool
                </Link>{" "}
                runs the structural parts of this checklist across the companies
                in our database, but the archive reading is something you have
                to do yourself.
              </p>
            </section>

            {/* Portfolio */}
            <section id="portfolio" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                How to build a junior mining stock portfolio
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The checklist tells you which companies deserve money. It does
                not tell you how much. A junior mining investment strategy for
                beginners has to start from the base rate: most exploration
                companies never define an economic deposit, and a good
                proportion of those that do still fail to deliver value to the
                shareholders who funded the discovery. A portfolio is built to
                survive that base rate, not to deny it.
              </p>
              <h3 className="text-xl font-semibold text-slate-200 mb-2">
                Position sizing
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Size every position so that a total loss is an irritation and
                not a disaster. The commonly quoted rule of thumb among
                full-time participants is that no single junior should exceed a
                small single-digit percentage of the overall portfolio, and that
                the sector as a whole should stay a minority allocation. Scale
                the size to the stage: an explorer awaiting its first drill
                results deserves a smaller position than a company with a
                defined resource and two years of cash, because the range of
                outcomes is wider.
              </p>
              <h3 className="text-xl font-semibold text-slate-200 mb-2">
                Number of names
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Somewhere between eight and fifteen names is the usual answer.
                Fewer, and one failed program dominates the year. More, and it
                becomes impossible to keep up with the filings and news flow
                this kind of investing depends on. Spread across stages and
                commodities, and be wary of holding several juniors in the same
                district on the same thesis, which is one bet dressed as five.
              </p>
              <h3 className="text-xl font-semibold text-slate-200 mb-2">
                Staging entries around financings
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Because juniors finance repeatedly, the timing of an entry
                matters more than in other sectors. The worst time to buy is
                usually in the weeks after a promotional run-up and before an
                inevitable raise. Better entries come when a financing has just
                closed, the treasury is full, the discounted paper has not yet
                come free trading, and the drill program that cash will fund has
                a known timetable. Better still, in many cases, is participating
                in the financing itself and receiving the warrant. The{" "}
                <Link
                  href="/open-financings"
                  className="text-gold-400 hover:underline"
                >
                  open financings page
                </Link>{" "}
                lists raises currently accepting subscriptions, and the{" "}
                <Link
                  href="/investor-tools/warrant-radar"
                  className="text-gold-400 hover:underline"
                >
                  warrant radar
                </Link>{" "}
                flags when large warrant blocks are approaching their strike
                price and expiry, which is when exercise selling is heaviest.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Build positions in tranches rather than all at once, and decide
                before you buy what result would make you add and what would
                make you leave. Junior mining rewards patience with a plan and
                punishes patience without one.
              </p>
            </section>

            {/* Takeover targets */}
            <section id="takeover-targets" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What makes a takeover target
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Many investors want to know how to identify junior mining
                takeover targets, because an acquisition by a producer is the
                cleanest exit a junior can offer. Producers deplete their
                reserves every year and most find it cheaper to buy ounces than
                to discover them. The companies they buy tend to share a
                profile.
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">Scale that matters.</strong>{" "}
                  The deposit has to move the needle for the acquirer. A
                  resource that would add materially to a mid-tier producer is
                  too small to interest a major, and vice versa.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Confidence and a study.
                  </strong>{" "}
                  Acquirers pay for Indicated and Measured ounces and for an
                  economic study that shows the deposit can be built. Inferred
                  ounces with no study are bought rarely and cheaply.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Proximity to existing operations.
                  </strong>{" "}
                  A deposit within trucking distance of a mill that is running
                  out of ore is worth more to that mill&apos;s owner than to
                  anyone else. Look at the map around each producing mine.
                </li>
                <li>
                  <strong className="text-gold-400">
                    A jurisdiction the buyer already operates in.
                  </strong>{" "}
                  Producers rarely enter a new country through a junior
                  acquisition.
                </li>
                <li>
                  <strong className="text-gold-400">
                    A strategic holder already on the register.
                  </strong>{" "}
                  A major with a stake and a technical committee is the most
                  common acquirer.
                </li>
                <li>
                  <strong className="text-gold-400">A clean register.</strong> A
                  bid needs shareholder approval. A widely dispersed retail
                  register with a large, cooperative insider block is easier to
                  acquire than one with a blocking holder.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The trap is buying on takeover speculation alone. Bids come when
                the acquirer is ready, which may be years after the target looks
                obvious, and a company that is only worth owning if it gets
                bought is not worth owning. Run the checklist first; treat the
                takeover profile as a bonus on a company that already passes.
              </p>
            </section>

            {/* Worked example */}
            <section id="worked-example" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Worked example: Example Exploration Corp.
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Example Exploration Corp. is fictional. Its numbers are invented
                to show how the checklist plays out on a company that looks
                attractive at first glance, and they should not be read as
                typical of any real issuer.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The pitch: a gold explorer in an established Canadian mining
                district with a maiden resource of 1.2 million ounces and a
                recent headline intercept of 42 grams per tonne over 1.5 metres.
                The stock has doubled in three months. Here is how the ten
                checks land.
              </p>
              <div className="overflow-x-auto mb-6">
                <table className="w-full border border-slate-700 text-slate-300 text-sm">
                  <thead className="bg-slate-800">
                    <tr>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Check
                      </th>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        What the filings show
                      </th>
                      <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                        Verdict
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2">
                        1. Management
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        CEO previously ran two juniors that were renamed and
                        recapitalised; insiders hold under 2% excluding options.
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Weak
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className="border border-slate-700 px-3 py-2">
                        2. Share structure
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        180M shares, up from 60M three years ago; 55M warrants
                        with strikes just above the current price.
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Weak
                      </td>
                    </tr>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2">
                        3. Cash runway
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        $2.1M cash against roughly $1.2M quarterly burn: about
                        five months.
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Financing imminent
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className="border border-slate-700 px-3 py-2">
                        4. Jurisdiction
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Established district, mines built within the last
                        decade, road access.
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Strong
                      </td>
                    </tr>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2">
                        5. Stage and catalyst
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Maiden resource published; &quot;evaluating next
                        steps&quot; with no dated program.
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Vague
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className="border border-slate-700 px-3 py-2">
                        6. Drill results
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        The 42 g/t hit is one hole; the deposit averages about
                        1.1 g/t over widths of 20 to 40 metres with reasonable
                        continuity.
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Decent body, misleading headline
                      </td>
                    </tr>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2">
                        7. Resource quality
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        1.2 Moz, 90% Inferred, at a low cut-off and a metal
                        price above spot.
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Soft
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className="border border-slate-700 px-3 py-2">
                        8. Register
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        No institution or strategic; last three raises placed
                        with retail through a newsletter network.
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Weak
                      </td>
                    </tr>
                    <tr>
                      <td className="border border-slate-700 px-3 py-2">
                        9. Valuation
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        After the run-up, EV per ounce sits near the top of its
                        Inferred-heavy peer group.
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Full
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className="border border-slate-700 px-3 py-2">
                        10. Promotion
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Sponsored coverage disclosed in a disclaimer; volume
                        spikes on days without filings.
                      </td>
                      <td className="border border-slate-700 px-3 py-2">
                        Red flag
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The deposit itself is not bad. A million-plus ounces at open-pit
                grades with continuity in a good district is the kind of thing
                that can become a mine. But the company wrapped around it fails
                the structural checks and the promotion veto: five months of
                cash means a discounted raise is coming, the warrant overhang
                will cap the next rally, the ounces are mostly Inferred, and the
                shareholder base has been assembled by marketing rather than by
                diligence. The rational play is not to buy the doubled stock on
                the headline; it is to wait for the financing, see whether a
                credible investor participates, and revisit once the terms and
                the drill plan are known. That patience is the difference
                between how experienced investors evaluate junior mining
                companies and how the headline intended them to.
              </p>
            </section>

            {/* CTA */}
            <section className="mb-16">
              <div className="bg-gradient-to-br from-gold-500/10 to-amber-500/10 border border-gold-500/30 rounded-xl p-8">
                <h2 className="text-2xl font-bold text-gold-400 mb-3">
                  Run the checklist on a real company
                </h2>
                <p className="text-slate-300 mb-4">
                  Every company in our database has its financing history,
                  resource estimates, drill results and news archive on one
                  profile, which covers most of points two through ten before
                  you open a single filing.
                </p>
                <Link
                  href="/companies"
                  className="inline-flex items-center gap-2 bg-gold-500 hover:bg-gold-400 text-slate-900 font-bold px-6 py-3 rounded-lg transition-colors"
                >
                  Browse the Company Database →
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
                {/* The guide written for "how to invest in junior mining
                    stocks", linked by those words: this page and /guides
                    were shown for that search, the guide itself was not
                    (SEO plan, 2026-12-09). */}
                <li>
                  <Link
                    href="/guides/how-to-invest-in-junior-mining-stocks"
                    className="text-gold-400 hover:underline"
                  >
                    How to Invest in Junior Mining Stocks →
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
                    href="/guides/how-junior-mining-companies-raise-money"
                    className="text-gold-400 hover:underline"
                  >
                    How Junior Mining Companies Raise Money →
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
                    href="/guides/gold-grade-explained"
                    className="text-gold-400 hover:underline"
                  >
                    Gold Grade Explained →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/closed-financings"
                    className="text-gold-400 hover:underline"
                  >
                    Closed Financings Database →
                  </Link>
                </li>
              </ul>
            </section>

            <AskSocratesBlock
              guide="how-to-evaluate-junior-mining-stocks"
              prompts={SOCRATES_PROMPTS}
              compact
            />

            <RelatedResources
              slugs={["due-diligence", "dilution-tracker", "peer-comparison"]}
              extra={[OPEN_FINANCINGS, COMPANY_DATABASE]}
              intro={`Points two, three, nine and ten of this checklist are mechanical once the data is in one place. These run them across the ${FLOORS.companies} companies in our database:`}
            />
          </article>
        </div>
      </div>
    </>
  );
}

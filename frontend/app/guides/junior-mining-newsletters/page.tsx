import type { Metadata } from "next";
import { routeModifiedIso, routeModifiedLong } from "@/lib/routeLastModified";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { AskSocratesBlock } from "@/components/guides/AskSocratesBlock";
import GuideAskRow from "@/components/guides/GuideAskRow";
import {
  RelatedResources,
  COMPANY_DATABASE,
  WEEKLY_REPORT,
} from "@/components/guides/RelatedResources";
import { jsonLd } from "@/lib/jsonLd";
import { FLOORS } from "@/lib/countFloors";

const CANONICAL =
  "https://juniorminingintelligence.com/guides/junior-mining-newsletters";

export const metadata: Metadata = {
  title: {
    absolute: "Junior Mining Newsletters: What They Cover and How to Use Them",
  },
  description:
    "Four types of junior mining newsletter, who funds each, what a good letter gives you, what to check before paying, and a free daily junior mining news routine.",
  keywords: [
    "junior mining newsletters",
    "junior mining news",
    "junior mining news today",
    "junior miners news",
    "exploration insights newsletter",
    "junior resource monthly",
    "mining financing news",
    "junior mining stock analysis",
    "mining stock newsletter",
    "resource stock newsletter",
  ],
  openGraph: {
    title: "Junior Mining Newsletters: What They Cover and How to Use Them",
    description:
      "Paid letters, company-sponsored letters, data services and news feeds: who pays for each, what to check before subscribing, and a free daily routine.",
    type: "article",
    url: CANONICAL,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Junior Mining Newsletters",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "Junior Mining Newsletters — What They Cover and How to Use Them",
    description:
      "Who pays for each kind of letter, what to check before subscribing, and how to build a free daily junior mining news routine.",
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
    "Junior Mining Newsletters: What They Cover, What They Cost, and How to Use Them",
  description:
    "The four types of junior mining newsletter and the incentives behind each, what a good letter provides, what to check before paying, and how to build a free daily junior mining news routine from filings, press-release feeds and structured databases.",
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
  dateModified: routeModifiedIso("/guides/junior-mining-newsletters"),
  mainEntityOfPage: { "@type": "WebPage", "@id": CANONICAL },
  about: [
    { "@type": "Thing", name: "Junior Mining Investing" },
    { "@type": "Thing", name: "Investment Newsletters" },
  ],
};

const faqSchema = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: [
    {
      "@type": "Question",
      name: "What is a junior mining newsletter?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "A junior mining newsletter is a periodic publication, usually email or a members-only site, that covers exploration and development-stage mining companies. The label covers four different products: paid stock-pick letters funded by subscribers, free letters funded by the companies they feature, data and screening services that report what happened without recommending anything, and news aggregators that collect press releases into one feed. They differ mainly in who pays for them, which shapes what they say. A subscriber-funded letter needs its picks to work on average; a company-funded letter needs the featured company to be satisfied with the coverage. Knowing which kind you are reading matters more than anything the letter says.",
      },
    },
    {
      "@type": "Question",
      name: "Are free junior mining newsletters worth reading?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Some are, if you read them for what they are. A free letter that features specific small companies in glowing terms is almost always paid by those companies, either in cash or in shares, and the disclosure at the bottom will usually say so. The information need not be false, but you are reading an advertisement written to look like analysis, and it will never tell you to sell. Free letters are useful for learning which companies are raising money and paying for attention, not as independent junior mining stock analysis. Free aggregators and data services are different: they are free because of ads or a paid tier, not because a company paid for coverage.",
      },
    },
    {
      "@type": "Question",
      name: "How do I tell if a mining newsletter is paid by the companies it covers?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Read the disclosure, which is usually at the very bottom in the smallest font on the page. Phrases like 'paid advertisement', 'sponsored content', or 'the company has compensated us for the preparation and distribution of this material' mean the company paid. 'The author holds shares and may buy or sell at any time' is a separate statement: ownership on its own is normal and arguably desirable in a subscriber-funded letter, but ownership plus a sponsorship fee means the writer profits directly when readers buy. Two other tells are a letter that is free yet covers named small caps in detail, and coverage that lands in the same week the company opens a private placement.",
      },
    },
    {
      "@type": "Question",
      name: "Where can I find junior mining news today for free?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The primary sources are free. SEDAR+ carries every material filing for Canadian-listed companies, which is most of the junior sector, and EDGAR does the same for US filers. The newswires that TSX Venture and CSE companies use publish press releases from around 6 am Eastern, and each company's own news page is the authoritative copy. Structured databases such as the company profiles, open financings and closed financings on this site organise that flow so you can read it by company or by deal rather than as a firehose. A watchlist-based daily briefing narrows it further to the names you follow. Sector media such as trade publications add context but are not disclosure; read them last.",
      },
    },
    {
      "@type": "Question",
      name: "What should I check before paying for a junior mining stock-pick letter?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Ask for the full recommendation history with entry and exit dates, not a highlights page, and look at the median outcome rather than the average, because one twenty-bagger hides many zeros. Check whether the author sells into their own recommendations: a stated holding period after each pick is a good sign, 'may sell at any time without notice' is not. Check whether the letter names the private placements it has participated in, since a writer holding warrants from a placement at half the current price has a different interest from yours. Confirm there is no company money at all, and look for whether it has ever issued a sell and recorded the loss. Any promise of returns is disqualifying.",
      },
    },
    {
      "@type": "Question",
      name: "What is the difference between a junior mining newsletter and a data service?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "A newsletter tells you what someone thinks; a data service tells you what happened. A stock-pick letter delivers opinions, recommendations and usually a model portfolio, and its value depends on the author's judgement and incentives. A data or screening service delivers structured records: financings announced and closed with pricing and warrant terms, drill results, resource estimates, insider filings and news, organised so you can filter and compare across companies. It does not recommend anything. Most experienced junior mining investors use both: a letter or two for ideas and sector context, and a data layer to check every idea before acting on it. The data layer is also what you fall back on when a letter's incentives are unclear.",
      },
    },
  ],
};

const SECTIONS = [
  { id: "types", label: "The four kinds of junior mining newsletter" },
  { id: "who-pays", label: "Subscriber-funded vs company-funded" },
  { id: "what-a-good-letter-provides", label: "What a good letter provides" },
  { id: "before-you-pay", label: "What to check before paying" },
  {
    id: "free-daily-routine",
    label: "A free daily junior mining news routine",
  },
  {
    id: "alongside-due-diligence",
    label: "Using a letter alongside your own work",
  },
  { id: "where-jmi-fits", label: "Where our free tools fit" },
  { id: "faq", label: "Frequently asked questions" },
];

/* Questions Socrates answers well from this guide's subject, written for
   the consolidated tools (one company's dossier, the screener, a release). */
const SOCRATES_PROMPTS = [
  {
    label: "Biggest movers in the past 7 days",
    prompt:
      "What were the biggest movers among junior miners in the past 7 days?",
  },
  {
    label: "Check Banyan Gold's record",
    prompt:
      "Give me the dossier on Banyan Gold: projects, resource, cash, financings, insider trades and latest news.",
  },
  {
    label: "The week's top developments",
    prompt:
      "What were the top developments among junior miners in the latest Weekly Snapshot?",
  },
];

export default function JuniorMiningNewslettersGuide() {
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
                <li className="text-slate-300">Junior Mining Newsletters</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              Junior Mining Newsletters: What They Cover, What They Cost, and
              How to Use Them
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              Paid stock-pick letters, free company-sponsored letters, data
              services and news feeds all share one label. Who pays for each,
              what a good one actually gives you, and how to build a daily
              junior mining news routine that costs nothing.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>
                Updated:{" "}
                {routeModifiedLong("/guides/junior-mining-newsletters")}
              </span>
              <span>14 min read</span>
              <span>3,500 words</span>
            </div>
            <GuideAskRow
              guide="junior-mining-newsletters"
              topic="a junior miner"
            />
          </div>
        </div>

        <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
          {/* Table of contents */}
          <div className="bg-gradient-to-br from-gold-500/10 to-gold-500/5 border border-gold-500/30 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              In this guide
            </h2>
            <ol className="list-decimal pl-6 space-y-1 text-slate-200">
              {SECTIONS.map((s) => (
                <li key={s.id}>
                  <a href={`#${s.id}`} className="hover:text-gold-400">
                    {s.label}
                  </a>
                </li>
              ))}
            </ol>
          </div>

          <p className="text-slate-300 mb-8 leading-relaxed">
            Nothing on this page is investment advice. It is a description of
            how the newsletter business around{" "}
            <Link
              href="/glossary/junior-mining-company"
              className="text-gold-400 hover:underline"
            >
              junior mining companies
            </Link>{" "}
            works, written so that a{" "}
            <Link
              href="/glossary/retail-investor"
              className="text-gold-400 hover:underline"
            >
              retail investor
            </Link>{" "}
            can tell one kind of publication from another and decide what, if
            anything, is worth paying for.
          </p>

          <article className="prose prose-invert prose-slate max-w-none">
            {/* Section 1 — Types */}
            <section id="types" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The four kinds of junior mining newsletter
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Search for &quot;junior mining newsletters&quot; and you get
                four different products under one name. They differ in who
                writes them, who pays for them, and what they are for, and
                sorting a new letter into the right bucket is the first thing to
                do with it. Everything else, including how far to trust it and
                whether to pay, follows from that.
              </p>
              <ol className="list-decimal pl-6 space-y-3 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    Paid stock-pick letters.
                  </strong>{" "}
                  One author or a small team, a model portfolio, buy and sell
                  alerts, and an annual fee. This is the oldest category and the
                  one most people mean by the phrase. Several well-known letters
                  have been publishing for decades, and their business depends
                  on renewals. Whether it calls itself an exploration insights
                  newsletter, a junior resource monthly, or a speculator&apos;s
                  digest, the structure is the same: the reader is the customer.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Free company-sponsored letters.
                  </strong>{" "}
                  No subscription fee. Revenue comes from the companies covered,
                  either as a flat fee for a &quot;feature&quot; or in shares
                  and options. These are designed to look like editorial and are
                  often better written than the paid letters. The company is the
                  customer and the reader is the product being delivered to it.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Data and screening services.
                  </strong>{" "}
                  Structured records of financings, drill results, resource
                  estimates, insider filings and news, with filters. Some are
                  subscription-only, some are free with a paid tier. They do not
                  tell you what to buy; they tell you what happened, in a form
                  you can sort. There is no author to have an incentive.
                </li>
                <li>
                  <strong className="text-gold-400">News aggregators.</strong>{" "}
                  Free or ad-supported feeds that pull press releases and media
                  coverage into one place, sometimes with a paragraph of
                  commentary. A search for &quot;junior mining news today&quot;
                  usually lands here. Volume is the value and there is little
                  filtering, which is fine if you already know what you are
                  looking for.
                </li>
              </ol>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Many real publications are hybrids. A paid letter may also
                accept sponsorships. A data service may publish a weekly opinion
                column. An aggregator may sell &quot;featured&quot; placement.
                The point of the four categories is not to file each letter
                neatly but to ask, for every piece of content you read, which of
                the four it is behaving as right now.
              </p>
            </section>

            <AskSocratesBlock
              guide="junior-mining-newsletters"
              heading="Check a newsletter pick against the record"
              intro="A newsletter gives you a name and a story. Socrates gives you what the company has filed and announced, and what its insiders did."
              prompts={SOCRATES_PROMPTS}
            />

            {/* Section 2 — Who pays */}
            <section id="who-pays" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Subscriber-funded vs company-funded: how to tell which one you
                are reading
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The incentive follows the money. A subscriber-funded letter
                loses revenue when readers cancel, so on average its picks have
                to work, or at least its readers have to believe they do. A
                company-funded letter loses revenue when companies stop paying,
                so the featured company has to be satisfied with the coverage,
                which in practice means positive coverage and a share-price
                response the company can point to. Neither model is dishonest by
                construction. They simply pull in different directions, and only
                one of them pulls in yours.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Telling them apart takes about a minute once you know where to
                look:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    Find the disclosure block.
                  </strong>{" "}
                  Canadian and US securities rules require paid promotion to be
                  identified, and it almost always is, at the bottom, in the
                  smallest font on the page. Look for &quot;paid
                  advertisement&quot;, &quot;sponsored content&quot;, &quot;this
                  is a paid feature&quot;, &quot;the company has compensated us
                  for the preparation and distribution of this material&quot;,
                  or a stated fee in dollars or shares.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Separate ownership from sponsorship.
                  </strong>{" "}
                  &quot;The author holds shares and may buy or sell at any
                  time&quot; is a different statement from &quot;the company
                  paid for this&quot;. Ownership alone is normal and, in a
                  subscriber-funded letter, arguably what you want: the writer
                  is exposed to the same outcome you are. Ownership plus a
                  sponsorship fee paid in stock means the writer profits
                  directly when readers buy, which is the combination to be wary
                  of.
                </li>
                <li>
                  <strong className="text-gold-400">Ask why it is free.</strong>{" "}
                  Research costs money. If a letter charges nothing and covers
                  named small companies in detail and in glowing terms, someone
                  other than you is paying for it.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Check whether it ever says sell.
                  </strong>{" "}
                  Company-funded content essentially never issues a sell
                  recommendation, because no company pays for one. A letter with
                  a history of exits, including losing ones, is being paid by
                  someone who cares about the exits.
                </li>
                <li>
                  <strong className="text-gold-400">Watch the timing.</strong>{" "}
                  Coverage that appears in the same week a company opens a{" "}
                  <Link
                    href="/glossary/private-placement"
                    className="text-gold-400 hover:underline"
                  >
                    private placement
                  </Link>
                  , or a few weeks before the hold period on the last one
                  expires, is usually part of the financing plan. Cross-check
                  the date against the company&apos;s financing history.
                </li>
              </ul>
              <div className="bg-slate-800 border-l-4 border-gold-500 p-5 my-6">
                <h3 className="text-base font-bold text-gold-400 mb-2">
                  Sponsored content is not useless
                </h3>
                <p className="text-slate-300 mb-0 text-sm">
                  A company that pays for coverage is telling you two things: it
                  has money to spend on promotion, and it expects to need
                  shareholders soon, usually because a financing is coming. Read
                  sponsored letters the way you read a prospectus: as a signal
                  about what the company wants, not as junior mining stock
                  analysis.
                </p>
              </div>
            </section>

            {/* Section 3 — What a good letter provides */}
            <section id="what-a-good-letter-provides" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What a good junior mining newsletter actually provides
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The case for paying is not that the author is smarter than you.
                It is that the author has access and discipline that are
                expensive or impossible to build on your own, and sells them by
                the year for less than one bad trade costs. The things worth
                paying for:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">Site visits.</strong> A
                  writer who has stood on the property, looked at the core
                  boxes, and talked to the project geologist without the CEO in
                  the room sees things a press release does not say. The
                  condition of the camp, whether the drill rig is actually
                  turning, and what the locals think of the company are all
                  material and none of it gets filed.
                </li>
                <li>
                  <strong className="text-gold-400">Management access.</strong>{" "}
                  Not one interview but years of them, across dozens of
                  companies. A good letter writer knows which executives deliver
                  what they said, which ones are on their fourth shell in ten
                  years, and which promoter group is behind a new listing. That
                  institutional memory is the hardest thing for a retail
                  investor to replicate.
                </li>
                <li>
                  <strong className="text-gold-400">Financing access.</strong>{" "}
                  Some letters negotiate allocations in private placements for
                  their subscribers, or at least flag open rounds early. Given
                  that a placement often comes with a warrant, that can be the
                  best entry in a company&apos;s cycle. Our guides on{" "}
                  <Link
                    href="/guides/how-junior-mining-companies-raise-money"
                    className="text-gold-400 hover:underline"
                  >
                    how junior mining companies raise money
                  </Link>{" "}
                  and{" "}
                  <Link
                    href="/guides/private-placements-and-warrants"
                    className="text-gold-400 hover:underline"
                  >
                    private placements and warrants
                  </Link>{" "}
                  cover why the warrant matters so much.
                </li>
                <li>
                  <strong className="text-gold-400">A sell discipline.</strong>{" "}
                  This is the rarest thing in the category and the most
                  valuable. Most retail losses in juniors come from holding
                  through the bust, not from picking badly. A letter that says
                  &quot;sell half on the double&quot; or &quot;exit if the
                  resource update disappoints&quot;, and then actually does it
                  in the model portfolio, is worth more than one with better
                  entries and no exits.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Analysis that shows its work.
                  </strong>{" "}
                  Real junior mining stock analysis gives you the numbers it
                  used: enterprise value per ounce, the fully diluted share
                  count, the burn rate and the months of cash left, the warrant
                  overhang, and what the drill intercepts mean at the claimed
                  width and grade. If you can see the inputs you can disagree
                  with the conclusion, and a letter that lets you disagree is
                  one that expects to be checked.
                </li>
              </ul>
            </section>

            {/* Section 4 — Before you pay */}
            <section id="before-you-pay" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What to check before paying for a junior mining newsletter
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Every paid letter has a sales page, and every sales page shows
                its best trades. Before paying for a year, spend an hour
                checking the things the sales page leaves out.
              </p>
              <ol className="list-decimal pl-6 space-y-3 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    The track record on all picks, not the winners.
                  </strong>{" "}
                  Ask for the complete recommendation history with entry and
                  exit dates, including positions that were closed at a loss and
                  positions that were quietly dropped. Compute the median
                  outcome rather than the average. One twenty-bagger will lift
                  the average of a list that is mostly zeros, and a letter that
                  only publishes its highlights is publishing marketing.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Whether the author sells into their own recommendations.
                  </strong>{" "}
                  Read the trading policy. A stated holding period, such as no
                  sales for a set number of days after a recommendation, is the
                  standard you want. &quot;The author may buy or sell at any
                  time without notice&quot; means your buying can be the
                  author&apos;s exit liquidity, and you will not be told.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Whether it names the private placements it participates in.
                  </strong>{" "}
                  A writer who took a placement at twenty cents with a full
                  warrant and recommends the stock at forty has an interest that
                  differs from yours in size, entry and timing. That is not
                  disqualifying, but it must be disclosed by deal, with the
                  price and the warrant terms, not as a blanket &quot;may
                  participate in financings&quot; line.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Whether any company money is involved at all.
                  </strong>{" "}
                  Some letters take subscriptions and sponsorships. Look for a
                  separate advertising rate card, a &quot;featured
                  companies&quot; section, or conference sponsorships from the
                  companies covered.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Whether it has ever said sell and recorded the loss.
                  </strong>{" "}
                  Read six months of back issues if the archive is open. If the
                  archive is closed to non-subscribers, that is itself
                  information about how the record would look.
                </li>
                <li>
                  <strong className="text-gold-400">
                    How many open positions it carries.
                  </strong>{" "}
                  A model portfolio with sixty names has not made a decision. It
                  has made sure that some of them will go up so the next sales
                  page has something to show.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The refund policy and the promise.
                  </strong>{" "}
                  A trial period or a pro-rated refund is normal. A promised
                  return, a &quot;guaranteed&quot; anything, or a countdown
                  timer on the checkout page is a reason to close the tab.
                </li>
              </ol>
            </section>

            {/* Section 5 — Free daily routine */}
            <section id="free-daily-routine" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                How to build a free daily junior mining news routine
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Most of what an aggregator or a letter brings you each morning
                comes from four free sources, and you can read them yourself in
                twenty minutes a day. Doing so also makes you a better reader of
                any newsletter, because you will recognise when a letter is
                repeating a press release and when it is adding something.
              </p>
              <ol className="list-decimal pl-6 space-y-3 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    SEDAR+ and EDGAR filings.
                  </strong>{" "}
                  The primary source for junior miners news. Most of the sector
                  is Canadian-listed, and SEDAR+ is where those companies must
                  file material change reports, financial statements, management
                  discussion and analysis, technical reports and early warning
                  reports within days of the event. EDGAR does the same for US
                  filers, and SEDI records insider trades (summed per company on
                  our{" "}
                  <Link
                    href="/insiders"
                    className="text-gold-400 hover:underline"
                  >
                    insider activity board
                  </Link>
                  ). A filing is what the company is legally accountable for; a
                  press release is what it wants you to notice.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Exchange press-release feeds.
                  </strong>{" "}
                  TSX Venture and CSE companies issue releases through a handful
                  of newswires, and most releases land between six and eight in
                  the morning Eastern, before the open. A saved search on the
                  newswire sites, or an RSS reader pointed at them, gives you
                  the same feed the aggregators resell.
                </li>
                <li>
                  <strong className="text-gold-400">Company news pages.</strong>{" "}
                  For the companies you actually follow, the news page on the
                  company&apos;s own site is the authoritative copy and often
                  appears a few minutes before the wire. A bookmark folder
                  works. A tool that scrapes them for you works better.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Structured databases.
                  </strong>{" "}
                  This is where mining financing news lives in usable form:
                  private placements announced and closed, with the unit price,
                  the warrant terms and the size, by company and by date. It is
                  also where you go to check whether a drill result is a
                  step-out or a twin hole, and what the resource looked like
                  before the update. Read the release, then look it up.
                </li>
              </ol>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Sector media, meaning the trade publications and the mining news
                sites, belong at the end of the routine rather than the start.
                They give you context on metal prices, jurisdictions and what
                the majors are doing, but they are not disclosure, and a company
                that is written about is not a company that has filed anything.
                A workable order is filings first, releases second, financings
                third, media last, with the whole thing done before the market
                opens.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Two guides here help with the reading itself: how to read{" "}
                <Link
                  href="/guides/how-to-interpret-mining-drill-results"
                  className="text-gold-400 hover:underline"
                >
                  mining drill results
                </Link>{" "}
                before a newsletter tells you what they mean, and how financings
                are structured so a &quot;fully subscribed&quot; headline does
                not hide a repriced warrant.
              </p>
            </section>

            {/* Section 6 — Alongside due diligence */}
            <section id="alongside-due-diligence" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Using a newsletter alongside your own due diligence, not instead
                of it
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A newsletter&apos;s job is to generate candidates, not
                conclusions. The useful way to hold a recommendation is as a
                hypothesis someone else has done the first pass on, which saves
                you the screening but not the checking. Before acting on any
                pick, whatever the source:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  Read the last three news releases and the most recent
                  financial statements yourself. Note the cash balance and the
                  quarterly burn, and work out how many months are left before
                  the company has to raise.
                </li>
                <li>
                  Check the share structure: basic shares, fully diluted shares,
                  and the number and strike of warrants outstanding. A stock at
                  forty cents with a wall of warrants at thirty-five behaves
                  differently from one without.
                </li>
                <li>
                  Look up the last financing, its price, and who took it. A
                  round filled by insiders and institutions at a premium says
                  something; a round filled by a promoter group at a discount
                  says something else.
                </li>
                <li>
                  Read the drill results against the geology, not the headline.
                  Width, true thickness, and whether the hole is a step-out or
                  an infill are all in the release for anyone who looks.
                </li>
                <li>
                  Check what is coming. The{" "}
                  <Link
                    href="/investor-tools/catalyst-calendar"
                    className="text-gold-400 hover:underline"
                  >
                    catalyst calendar
                  </Link>{" "}
                  shows scheduled resource updates, drill programs and
                  permitting decisions; a recommendation issued a week before a
                  known catalyst is a different bet from one issued a week
                  after.
                </li>
                <li>
                  Check the tape. The{" "}
                  <Link
                    href="/investor-tools/unusual-activity"
                    className="text-gold-400 hover:underline"
                  >
                    unusual activity screener
                  </Link>{" "}
                  shows volume and price moves that are out of line with a
                  stock&apos;s history. When a widely read letter recommends a
                  thin stock, the first day&apos;s move is subscribers buying,
                  and it tells you nothing about the company. Waiting a week
                  costs little in a sector where the average hold is years.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Position sizing stays yours, and so does the exit. A simple
                test: if you cannot explain why you own a stock without citing
                the letter, you do not own a position, you are renting the
                author&apos;s conviction, and you will sell it at the wrong time
                because you will not know when the thesis broke. The letters
                that survive are the ones whose readers pass that test, which is
                another reason a good one shows its work.
              </p>
            </section>

            {/* Section 7 — Where JMI fits */}
            <section id="where-jmi-fits" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Where Junior Mining Intelligence fits in that routine
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                This site is the fourth item on the list above, the structured
                database, and it is free. It does not recommend stocks and it
                does not take money from the companies it covers. What it does
                is organise the public record so that the twenty-minute routine
                takes ten.
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    The{" "}
                    <Link
                      href="/companies"
                      className="text-gold-400 hover:underline"
                    >
                      company database
                    </Link>
                    .
                  </strong>{" "}
                  Profiles for 400 or so junior miners with projects, resource
                  estimates, drill results, the financing history and every news
                  release, scraped from each company&apos;s own news page daily.
                  It replaces the bookmark folder.
                </li>
                <li>
                  <strong className="text-gold-400">
                    <Link
                      href="/open-financings"
                      className="text-gold-400 hover:underline"
                    >
                      Open financings
                    </Link>{" "}
                    and{" "}
                    <Link
                      href="/closed-financings"
                      className="text-gold-400 hover:underline"
                    >
                      closed financings
                    </Link>
                    .
                  </strong>{" "}
                  Every raise currently accepting subscriptions, with the unit
                  price and warrant terms, and the history of completed raises
                  deal by deal. The closed list is how you check whether a
                  company is raising into strength or grinding its share count
                  higher, and whether a newsletter feature coincided with a
                  round.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The{" "}
                    <Link
                      href="/reports/financings"
                      className="text-gold-400 hover:underline"
                    >
                      weekly financing roundup
                    </Link>{" "}
                    and the{" "}
                    <Link
                      href="/reports/weekly"
                      className="text-gold-400 hover:underline"
                    >
                      weekly mining report
                    </Link>
                    .
                  </strong>{" "}
                  Published each Friday after the close: the week&apos;s
                  announced and closed raises in one table, then the top movers
                  with the catalysts behind them, new technical reports, and the
                  themes across the sector. This is the closest thing here to a
                  newsletter, and it carries no picks.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The{" "}
                    <Link
                      href="/daily-briefing"
                      className="text-gold-400 hover:underline"
                    >
                      daily briefing watchlist
                    </Link>
                    .
                  </strong>{" "}
                  Choose the companies you follow and get their releases,
                  filings and financing changes in one morning view, which is
                  the &quot;junior mining news today&quot; page for your names
                  rather than for the whole sector.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The{" "}
                    <Link
                      href="/investor-tools"
                      className="text-gold-400 hover:underline"
                    >
                      investor tools
                    </Link>
                    .
                  </strong>{" "}
                  Screeners for dilution, warrants, grade, peer comparison and
                  catalysts, all running on the same company dataset. They are
                  the checking step in the previous section, built so it does
                  not require a spreadsheet.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                None of this replaces a good paid letter&apos;s site visits or
                management access. It is the data layer underneath whichever
                letters you read, and the fallback when a letter&apos;s
                incentives are not clear.
              </p>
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
                    href="/guides/how-to-evaluate-junior-mining-stocks"
                    className="text-gold-400 hover:underline"
                  >
                    How to Evaluate a Junior Mining Stock: a 10-point checklist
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
                    href="/daily-briefing"
                    className="text-gold-400 hover:underline"
                  >
                    Daily Briefing Watchlist →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/reports/financings"
                    className="text-gold-400 hover:underline"
                  >
                    Weekly Financing Roundup →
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
              guide="junior-mining-newsletters"
              prompts={SOCRATES_PROMPTS}
              compact
            />

            <RelatedResources
              slugs={[
                "catalyst-calendar",
                "unusual-activity",
                "dilution-tracker",
              ]}
              extra={[COMPANY_DATABASE, WEEKLY_REPORT]}
              intro={`The checking step from this guide, without the spreadsheet. These run on the same ${FLOORS.companies} company dataset:`}
            />
          </article>
        </div>
      </div>
    </>
  );
}

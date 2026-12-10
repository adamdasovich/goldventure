import type { Metadata } from "next";
import { routeModifiedIso, routeModifiedLong } from "@/lib/routeLastModified";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { AskSocratesBlock } from "@/components/guides/AskSocratesBlock";
import GuideAskRow from "@/components/guides/GuideAskRow";
import UsListingRecord from "@/components/guides/UsListingRecord";
import {
  RelatedResources,
  COMPANY_DATABASE,
} from "@/components/guides/RelatedResources";
import { jsonLd } from "@/lib/jsonLd";
import { FLOORS } from "@/lib/countFloors";

/*
 * How TSX-V, TSX and CSE shares trade in the United States (SEO plan of
 * 2026-12-09, "Markets": US searchers see the site at a better position
 * than Canadians and click a quarter as often; the plan asks for a factual
 * guide, "nothing on whether to buy"). Every rule cited was read in its
 * source on 2026-12-09: OTC Markets' OTCQX International rules (V11.1) and
 * OTCQB rules (V6.1), both of 2026-09-17, its tier chart and its FAQ on
 * ordinary shares; SEC Rule 12g3-2(b), Form 40-F, Regulation S, Rule 506(b)
 * and Rule 144; the IRS instructions for Form 8621; the CRA's guide T4058
 * and the Canada-US tax treaty. OTC Markets revises its entry tests often:
 * read both rule books again before moving this guide's date. A second read
 * the same day (Rule 12g3-2(b) and its 2008 release, Forms 40-F, 6-K and
 * 20-F, Rules 902 and 903, FINRA's notices on the "D") corrected three
 * sentences: the "D" follows a consolidation, not a name change, and the
 * symbol then goes back; the newswire legend is practice, not rule text;
 * Form 20-F is for a registrant that misses any Form 40-F test. OTC
 * Markets' list of qualified foreign exchanges could not be opened (its
 * page is drawn by script), so the page no longer says which exchanges are
 * on it: it says what the record shows, companies of all three Canadian
 * exchanges on OTCQX and OTCQB. Read the list in a browser at the next
 * check. Later the same day two sentences that rested on judgement were
 * put on their source: the 55% test as Note 1 to the rule words it (the
 * issuer's last fiscal year, worldwide trading, one country or two taken
 * together), and a renamed company's US symbol as the record shows it
 * (American Tungsten took a new one with its new name, Andina Copper kept
 * its own through a new name and a new home ticker; "often" was not
 * counted).
 *
 * No FAQPage markup (the plan: add no more); the questions are on the page.
 * The record section reads the companies table (UsListingRecord): six hours.
 */
export const revalidate = 21600;

const PATH = "/guides/how-canadian-mining-stocks-trade-in-the-us";
const CANONICAL = `https://juniorminingintelligence.com${PATH}`;
const TITLE =
  "How Canadian Mining Stocks Trade in the US: OTCQX, OTCQB and Filings";
const DESCRIPTION =
  "How TSX-V, TSX and CSE mining stocks trade in the US: the five-letter OTC symbol, OTCQX, OTCQB and OTCID, SEC status, where the filings are, and the tax forms.";

export const metadata: Metadata = {
  title: { absolute: TITLE },
  description: DESCRIPTION,
  keywords: [
    "tsxv stocks in the us",
    "how to buy tsx venture stocks from the us",
    "otcqx vs otcqb",
    "otcqb canadian mining stocks",
    "otc symbol ending in f",
    "canadian mining stocks otc",
    "cse stocks us investors",
    "rule 12g3-2(b)",
    "pfic canadian mining stock",
    "sedar plus filings",
  ],
  openGraph: {
    title: TITLE,
    description:
      "The home listing, the OTC quote and the US exchange listing: what each symbol means, what the SEC does and does not see, and where a Canadian junior's filings are.",
    type: "article",
    url: CANONICAL,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "How Canadian Mining Stocks Trade in the US",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: TITLE,
    description:
      "Five-letter symbols ending in F, the OTCQX and OTCQB tests, Rule 12g3-2(b), SEDAR+ and SEDI, and the PFIC form: the facts for US readers.",
    images: ["/og-image.png"],
  },
  alternates: {
    canonical: CANONICAL,
  },
};

const articleSchema = {
  "@context": "https://schema.org",
  "@type": "Article",
  headline: TITLE,
  description:
    "A factual guide for readers in the United States to how shares of companies listed on the TSX Venture Exchange, the TSX and the Canadian Securities Exchange trade there: the home listing, the OTC quote and its market tiers, US exchange listings, the companies' status with the SEC, where their filings are published, private placements, and the US and Canadian tax rules that apply.",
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
  datePublished: "2026-12-09",
  dateModified: routeModifiedIso(PATH),
  mainEntityOfPage: { "@type": "WebPage", "@id": CANONICAL },
  about: [
    { "@type": "Thing", name: "OTC Markets" },
    { "@type": "Thing", name: "TSX Venture Exchange" },
    { "@type": "Thing", name: "Canadian Securities Exchange" },
  ],
};

/* Wordings already checked on the guides they come from (the TSX-V guide,
   raising money, how to invest): the same words in two places are one
   preset, asked once. */
const SOCRATES_PROMPTS = [
  {
    label: "How thinly does a junior trade?",
    prompt:
      "How much of 55 North Mining trades each day, and how long would a C$25,000 position take to sell?",
  },
  {
    label: "Who is raising right now?",
    prompt:
      "Which junior miners have a financing open right now, and at what price?",
  },
  {
    label: "How the sector is doing",
    prompt:
      "How has the Junior Mining Index done this month, and which members moved most?",
  },
];

const QUESTIONS: { q: string; a: string }[] = [
  {
    q: "Are the shares I buy over the counter the same as the Canadian shares?",
    a: "Yes. A five-letter symbol ending in F is the company's ordinary share, the same security that trades in Canada, quoted in US dollars by US broker-dealers. It is not an American depositary receipt; those carry a symbol ending in Y. One share has one vote and one claim on the company whichever market it was bought in.",
  },
  {
    q: "What is the difference between OTCQX and OTCQB?",
    a: "Both are markets run by OTC Markets Group for companies that keep their disclosure current, and both require a Canadian company to stay listed on an exchange on OTC Markets' list of qualified foreign exchanges. OTCQX is the higher tier, with financial tests: under the rules dated September 2026, a bid of at least US$0.25 and a market value of at least US$25 million to join. OTCQB is the venture tier: a bid of at least US$0.05 to join, audited annual statements and a yearly certification.",
  },
  {
    q: "Do Canadian junior miners file with the SEC?",
    a: "Most do not. A company listed in Canada whose main market is there can rely on SEC Rule 12g3-2(b), which exempts it from registering as long as it publishes its Canadian disclosure in English. Its filings are on SEDAR+ and its own website, not on EDGAR. Companies listed on a US exchange, and some larger ones, do register and file annual reports on Form 40-F or Form 20-F.",
  },
  {
    q: "Where do I find a Canadian company's financial statements and technical reports?",
    a: "On SEDAR+ (sedarplus.ca), the Canadian securities regulators' filing system, under the company's profile, and on the company's own website. Insider trades are on SEDI (sedi.ca). Each company profile on this site lists the releases, technical reports and financial filings on file, with insider filings from SEDI.",
  },
  {
    q: "Can a US investor take part in a Canadian private placement?",
    a: "Only under a US exemption. Canadian placements are sold outside the United States under Regulation S, which allows no selling efforts directed at the US; that is why, by practice, releases are marked not for distribution to US newswire services. A company may also sell to US buyers privately, usually to accredited investors under Rule 506(b) of Regulation D. Those buyers receive restricted securities: under Rule 144 the holding period is one year for a company that does not report to the SEC and six months for one that does.",
  },
  {
    q: "What is a PFIC, and does it apply to junior miners?",
    a: "A passive foreign investment company is a non-US corporation of which at least 75% of gross income is passive, or at least 50% of assets produce passive income. An exploration company with no revenue, whose income is interest on its cash, can meet the test, and companies that file with the SEC say so in their risk factors. A US holder of a PFIC files IRS Form 8621 and is taxed under special rules unless an election is made. Whether a given company is a PFIC in a given year is a question for the company's own disclosure and a tax adviser.",
  },
];

const TH = "border border-slate-700 px-3 py-2 text-left text-gold-400";
const TD = "border border-slate-700 px-3 py-2 align-top";
const TDH = `${TD} font-semibold`;

export default function CanadianStocksInTheUsGuide() {
  return (
    <>
      <SiteHeader active="/guides" />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(articleSchema) }}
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
                <li className="text-slate-300">Canadian Stocks in the US</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              How TSX-V and CSE Mining Stocks Trade in the United States
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              Most junior miners are listed in Canada and quoted in the US under
              a second symbol. What that symbol is, what OTCQX and OTCQB mean,
              what the SEC does and does not see, and where the filings are.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>Updated: {routeModifiedLong(PATH)}</span>
              <span>11 min read</span>
              <span>2,900 words</span>
            </div>
            <GuideAskRow
              guide="how-canadian-mining-stocks-trade-in-the-us"
              topic="a Canadian junior"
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
              A junior miner listed on the TSX Venture Exchange or the CSE
              usually has <strong className="text-gold-400">two symbols</strong>
              : its Canadian ticker, priced in Canadian dollars, and a
              five-letter US symbol ending in F, priced in US dollars. They are
              the same shares.
            </p>
            <ul className="list-disc pl-6 space-y-1 text-slate-200">
              <li>
                <strong>The US quote</strong> is over the counter, on one of OTC
                Markets&apos; tiers: OTCQX, OTCQB, OTCID or Pink Limited.
              </li>
              <li>
                <strong>The SEC:</strong> most of these companies are exempt
                from registering with it and file nothing on EDGAR.
              </li>
              <li>
                <strong>The filings</strong> are Canadian: on SEDAR+, on SEDI
                for insider trades, and on the company&apos;s website.
              </li>
              <li>
                <strong>Technical disclosure</strong> for nearly all of them
                follows Canada&apos;s NI 43-101, not the SEC&apos;s mining
                rules.
              </li>
            </ul>
            <p className="text-slate-300 mt-3 mb-0 text-sm">
              Rules as in force in December 2026. This guide states how the
              markets and the rules work; it is not investment, legal or tax
              advice, and says nothing on whether to buy any security.
            </p>
          </div>

          {/* Table of contents */}
          <div className="bg-slate-800 border border-slate-700 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              In this guide
            </h2>
            <ol className="list-decimal pl-6 space-y-1 text-slate-300">
              <li>
                <a href="#three-markets" className="hover:text-gold-400">
                  One company, up to three markets
                </a>
              </li>
              <li>
                <a href="#the-symbol" className="hover:text-gold-400">
                  The five-letter symbol
                </a>
              </li>
              <li>
                <a href="#otc-tiers" className="hover:text-gold-400">
                  OTCQX, OTCQB, OTCID and Pink Limited
                </a>
              </li>
              <li>
                <a href="#in-the-record" className="hover:text-gold-400">
                  US symbols in the record
                </a>
              </li>
              <li>
                <a href="#sec-status" className="hover:text-gold-400">
                  What the SEC sees
                </a>
              </li>
              <li>
                <a href="#filings" className="hover:text-gold-400">
                  Where the filings are
                </a>
              </li>
              <li>
                <a href="#trading" className="hover:text-gold-400">
                  Price, currency, hours and settlement
                </a>
              </li>
              <li>
                <a href="#placements" className="hover:text-gold-400">
                  Private placements and US buyers
                </a>
              </li>
              <li>
                <a href="#tax" className="hover:text-gold-400">
                  Tax rules a US holder meets
                </a>
              </li>
              <li>
                <a href="#questions" className="hover:text-gold-400">
                  Common questions
                </a>
              </li>
            </ol>
          </div>

          <article className="prose prose-invert prose-slate max-w-none">
            {/* Section 1 */}
            <section id="three-markets" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                One company, up to three markets
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The United States has no junior board comparable to the TSX
                Venture Exchange, so explorers with projects anywhere in the
                world, Nevada and Idaho included, mostly list in Canada. Our
                guide to{" "}
                <Link
                  href="/guides/tsxv-mining-stocks"
                  className="text-gold-400 hover:underline"
                >
                  the TSX Venture Exchange
                </Link>{" "}
                explains why. A reader in the US then meets such a company in up
                to three places.
              </p>
              <div className="overflow-x-auto mb-6">
                <table className="w-full min-w-[38rem] border border-slate-700 text-slate-300 text-sm">
                  <thead className="bg-slate-800">
                    <tr>
                      <th className={TH}>Market</th>
                      <th className={TH}>Symbol looks like</th>
                      <th className={TH}>Currency</th>
                      <th className={TH}>Regulated by</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className={TDH}>
                        Home listing: TSX, TSX Venture, CSE
                      </td>
                      <td className={TD}>
                        ABC, shown by quote services as ABC.TO, ABC.V or ABC.CN
                      </td>
                      <td className={TD}>Canadian dollars</td>
                      <td className={TD}>
                        The exchange and the provincial securities commissions
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>US over-the-counter quote</td>
                      <td className={TD}>ABCDF: five letters ending in F</td>
                      <td className={TD}>US dollars</td>
                      <td className={TD}>
                        FINRA and the SEC for the trading; the company itself is
                        usually exempt from SEC registration
                      </td>
                    </tr>
                    <tr>
                      <td className={TDH}>
                        US exchange listing: NYSE American, NYSE, Nasdaq
                      </td>
                      <td className={TD}>
                        One to four letters, often the Canadian ticker
                      </td>
                      <td className={TD}>US dollars</td>
                      <td className={TD}>
                        The exchange and the SEC; the company is an SEC
                        registrant
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The home listing is the primary market. It is where the company
                raises money, where most of the volume trades and whose rules
                govern its disclosure. The over-the-counter quote is a second
                window onto the same shares. A listing on a US exchange is a
                step up that larger developers and producers take, and it brings
                SEC registration with it.
              </p>
            </section>

            <AskSocratesBlock
              guide="how-canadian-mining-stocks-trade-in-the-us"
              heading="Ask Socrates about a Canadian-listed miner"
              intro="Socrates reads the Canadian record: releases, technical reports, financial filings and SEDI insider reports for every company on file. Figures are in Canadian dollars unless he says otherwise."
              prompts={SOCRATES_PROMPTS}
            />

            {/* Section 2 */}
            <section id="the-symbol" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The five-letter symbol
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A US symbol of five letters ending in{" "}
                <strong className="text-gold-400">F</strong> marks the ordinary
                shares of a company listed abroad. It is created when a US
                broker-dealer applies to FINRA to quote the shares; the company
                does not have to ask for it, which is why some juniors have a US
                symbol they never mention. A symbol ending in{" "}
                <strong className="text-gold-400">Y</strong> is different: it is
                an American depositary receipt, a certificate issued by a bank
                against shares it holds. Canadian juniors almost never use them.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Because the F shares are the ordinary shares, a share bought
                over the counter and a share bought in Toronto or Vancouver are
                interchangeable. Trades in them settle in the home market or,
                where the shares are eligible at the Depository Trust Company
                (DTC), electronically in the US; DTC is linked to its Canadian
                counterpart, CDS. Companies that court US investors usually say
                in a news release when their shares become DTC eligible.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Two housekeeping points. After a share consolidation the US
                symbol usually ends in D for 20 business days and then goes back
                to what it was. A name change alone brings no D. The US symbol
                may change with the name or stay as it was: both are found among
                the renamed companies on file here. Company profiles on this
                site show the home ticker and the US symbol side by side, as the
                company states them.
              </p>
            </section>

            {/* Section 3 */}
            <section id="otc-tiers" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                OTCQX, OTCQB, OTCID and Pink Limited
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Over-the-counter quotes are organised by OTC Markets Group into
                tiers. The tier says how much the company does to keep US
                investors informed. It is not a listing in the exchange sense,
                and it is not a judgement on the business. Since July 1, 2025
                there are four tiers; the old &quot;Pink&quot; market was split
                in two that day.
              </p>
              <div className="overflow-x-auto mb-6">
                <table className="w-full min-w-[38rem] border border-slate-700 text-slate-300 text-sm">
                  <thead className="bg-slate-800">
                    <tr>
                      <th className={TH}>Tier</th>
                      <th className={TH}>
                        What a Canadian-listed company must do
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className={TDH}>OTCQX (Best Market)</td>
                      <td className={TD}>
                        Stay listed on an exchange on OTC Markets&apos; list of
                        qualified foreign exchanges (companies listed on the
                        TSX, the TSX Venture Exchange and the CSE are on this
                        tier in the record below) and keep its disclosure
                        current in English. To join: a bid of at least US$0.25
                        and a market value of at least US$25 million over the 30
                        days before, a public float worth US$5 million, 100
                        shareholders and two market makers, among other tests.
                        To stay: a US$0.10 bid and US$10 million.
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>OTCQB (Venture Market)</td>
                      <td className={TD}>
                        The same home listing and disclosure, audited annual
                        statements and a yearly certification. To join: a bid of
                        at least US$0.05 for 30 days, 50 shareholders and a 10%
                        public float.
                      </td>
                    </tr>
                    <tr>
                      <td className={TDH}>OTCID (Basic Market)</td>
                      <td className={TD}>
                        Publish its disclosure, keep a verified company profile
                        and certify once a year. No price or size test.
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>Pink Limited</td>
                      <td className={TD}>
                        Nothing: the company falls short of OTCID or takes no
                        part. Quotes exist because a broker-dealer publishes
                        them.
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Below these sits the Expert Market, where quotes are not shown
                to retail investors at all. The entry tests above are from OTC
                Markets&apos; OTCQX rules for international companies and its
                OTCQB rules, both dated September 17, 2026; it revises them from
                time to time, and its website has the current text.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Company news releases have not all caught up with the 2025
                change. Many still write &quot;OTC Pink&quot; or plain
                &quot;OTC&quot; beside their symbol, and the table below counts
                each company under the name it uses.
              </p>
            </section>

            <UsListingRecord />

            {/* Section 5 */}
            <section id="sec-status" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What the SEC sees
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                For most Canadian juniors: nothing directly. A foreign company
                whose shares come to be held in the US would normally have to
                register with the Securities and Exchange Commission.{" "}
                <strong className="text-gold-400">Rule 12g3-2(b)</strong>{" "}
                exempts a foreign private issuer, with no application to make,
                if three things are true: it is not otherwise required to file
                reports with the SEC, it keeps a listing on an exchange outside
                the US that is its primary trading market (at least 55% of the
                worldwide trading in the shares in its last fiscal year took
                place there, or in two countries outside the US taken together),
                and it publishes in English, on its website or through its home
                regulator&apos;s system, the disclosure it makes at home. The
                OTCQX, OTCQB and OTCID tiers are built on that exemption.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A company that lists on NYSE American, the NYSE or Nasdaq does
                register. Canadian companies get a concession here too, the
                multijurisdictional disclosure system: a Canadian company with
                12 months of Canadian reporting and a public float of US$75
                million or more can file its Canadian annual documents with the
                SEC under cover of{" "}
                <strong className="text-gold-400">Form 40-F</strong>. A Canadian
                registrant that does not meet those tests files Form 20-F. Both
                furnish their news releases and interim statements on Form 6-K.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                Which mining rules apply
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The SEC has its own mining disclosure rules, subpart 1300 of
                Regulation S-K. They bind SEC registrants, with one exception: a
                Canadian company eligible for Form 40-F may keep reporting its
                resources under Canada&apos;s{" "}
                <Link
                  href="/guides/how-to-read-ni-43-101-report"
                  className="text-gold-400 hover:underline"
                >
                  NI 43-101
                </Link>
                . A company that relies on Rule 12g3-2(b) is not a registrant,
                so everything it publishes about a deposit follows NI 43-101 as
                well. The categories (
                <Link
                  href="/guides/inferred-vs-indicated-vs-measured-resources"
                  className="text-gold-400 hover:underline"
                >
                  inferred, indicated and measured
                </Link>
                ) carry the same names in both systems.
              </p>
            </section>

            {/* Section 6 */}
            <section id="filings" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Where the filings are
              </h2>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">SEDAR+</strong>{" "}
                  (sedarplus.ca) is the Canadian securities regulators&apos;
                  filing system: financial statements, management&apos;s
                  discussion and analysis, technical reports, material change
                  reports, information circulars and offering documents, free to
                  read under each company&apos;s profile.
                </li>
                <li>
                  <strong className="text-gold-400">SEDI</strong> (sedi.ca)
                  holds insider reports. Directors, officers and large holders
                  of a Canadian company report a trade within five days, and
                  anyone can search the filings.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The company&apos;s website
                  </strong>{" "}
                  carries its news releases, presentations and, for a company
                  relying on Rule 12g3-2(b), the English-language disclosure the
                  rule requires.
                </li>
                <li>
                  <strong className="text-gold-400">EDGAR</strong> has filings
                  only for the companies that are SEC registrants.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Insider reporting stayed Canadian after a 2026 change in US law.
                Since March 18, 2026 directors and officers of foreign companies
                registered with the SEC report their trades under section 16(a)
                of the Exchange Act, but an SEC order of March 2026 exempts, on
                conditions, the insiders of Canadian companies who report under
                Canada&apos;s insider rules. The{" "}
                <Link
                  href="/insiders"
                  className="text-gold-400 hover:underline"
                >
                  insider activity
                </Link>{" "}
                pages on this site are built from those SEDI filings.
              </p>
            </section>

            {/* Section 7 */}
            <section id="trading" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Price, currency, hours and settlement
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The over-the-counter price is the Canadian price seen through
                the exchange rate. OTC Markets&apos; own description is that US
                broker-dealers price the ordinary shares continuously, in line
                with the share price in the home market and the liquidity
                available there. Two things follow. A move in the US-dollar
                quote can be a move in the currency and not in the company. And
                when the home market is thin, the US quote is thinner: the{" "}
                <Link
                  href="/investor-tools/liquidity-screener"
                  className="text-gold-400 hover:underline"
                >
                  liquidity screener
                </Link>{" "}
                shows how much of each company trades a day on its home
                exchange.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The sessions line up. The TSX and the TSX Venture Exchange trade
                continuously from 9:30 a.m. to 4:00 p.m. Eastern, the same hours
                as the US exchanges, so the two quotes move together through the
                day. Trades settle one business day after the trade in both
                countries: Canada moved to next-day settlement on May 27, 2024
                and the United States on May 28, 2024.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A US reader therefore has two routes to the same share: the US
                symbol through any broker that handles over-the-counter
                securities, or the Canadian ticker through a broker that offers
                access to Canadian exchanges, in Canadian dollars. Not every
                broker offers both, and some restrict the lower OTC tiers. On
                this site, market values are shown in the listing&apos;s
                currency with the US-dollar figure beside it.
              </p>
            </section>

            {/* Section 8 */}
            <section id="placements" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Private placements and US buyers
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Junior miners fund themselves by selling new shares, mostly
                through{" "}
                <Link
                  href="/guides/private-placements-and-warrants"
                  className="text-gold-400 hover:underline"
                >
                  private placements
                </Link>
                . The line at the top of a financing release, &quot;Not for
                distribution to United States newswire services or for
                dissemination in the United States&quot;, is market practice
                rather than a required form of words. An offering sold outside
                the US under Regulation S keeps that footing only if no
                &quot;directed selling efforts&quot; are made in the United
                States, and keeping the release off US newswires is how
                companies stay clear of that.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A US resident can still take part where the company chooses to
                sell under a US exemption, most often Rule 506(b) of Regulation
                D, in practice to accredited investors: an individual with a net
                worth above US$1 million excluding a primary residence, or
                income above US$200,000 (US$300,000 with a spouse). What they
                receive are restricted securities. Under Rule 144 the holding
                period before resale is one year when the company does not
                report to the SEC, which is the usual case, and six months when
                it does. That is longer than the four months and a day a
                Canadian buyer in the same round waits.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The same applies to offerings that are free-trading in Canada.
                Shares sold under the Listed Issuer Financing Exemption carry no
                Canadian hold, but a US buyer takes them under a US exemption
                with US resale restrictions. Our{" "}
                <Link
                  href="/guides/life-offerings-explained"
                  className="text-gold-400 hover:underline"
                >
                  LIFE offerings guide
                </Link>{" "}
                covers that exemption, and{" "}
                <Link
                  href="/open-financings"
                  className="text-gold-400 hover:underline"
                >
                  open financings
                </Link>{" "}
                lists the rounds companies have announced.
              </p>
            </section>

            {/* Section 9 */}
            <section id="tax" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Tax rules a US holder meets
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Three rules come up for a US resident who owns shares of a
                Canadian company. They are stated here as the tax authorities
                publish them; how they apply to one person is a question for a
                tax adviser.
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">PFIC status.</strong> A
                  foreign corporation is a passive foreign investment company
                  for a year in which at least 75% of its gross income is
                  passive or at least 50% of its assets produce passive income.
                  An explorer with no revenue and interest on its cash can meet
                  the test. A US holder of a PFIC files IRS Form 8621 for it and
                  is taxed under the default rules unless a qualified electing
                  fund or mark-to-market election is made. Companies that file
                  with the SEC state their own view of their status in their
                  annual reports.
                </li>
                <li>
                  <strong className="text-gold-400">Dividends.</strong> Canada
                  withholds 25% of a dividend paid to a non-resident; the
                  Canada-US tax treaty reduces that to 15% for a US resident.
                  Exploration companies rarely pay dividends.
                </li>
                <li>
                  <strong className="text-gold-400">Capital gains.</strong>{" "}
                  Canada taxes a non-resident&apos;s gain on shares only when
                  they are taxable Canadian property. For shares listed on a
                  designated exchange, which the TSX, the TSX Venture Exchange
                  and the CSE are, that means the holder owned 25% or more of a
                  class at some point in the previous 60 months and the shares
                  drew more than half their value from Canadian real or resource
                  property. Outside that case Canada does not tax the gain.
                </li>
              </ul>
            </section>

            {/* Questions (on the page only: no FAQPage markup) */}
            <section id="questions" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Common questions
              </h2>
              {QUESTIONS.map((qa) => (
                <div
                  key={qa.q}
                  className="mb-5 border-b border-slate-700/50 pb-5 last:border-b-0"
                >
                  <h3 className="text-xl font-semibold text-slate-200 mb-2">
                    {qa.q}
                  </h3>
                  <p className="text-slate-300 mb-0 leading-relaxed">{qa.a}</p>
                </div>
              ))}
            </section>

            {/* Related */}
            <section className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">Related</h2>
              <ul className="space-y-3">
                <li>
                  <Link
                    href="/guides/tsxv-mining-stocks"
                    className="text-gold-400 hover:underline"
                  >
                    TSXV Mining Stocks: How the TSX Venture Exchange Works →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/how-to-read-ni-43-101-report"
                    className="text-gold-400 hover:underline"
                  >
                    NI 43-101 Explained: How to Read a Mining Technical Report →
                  </Link>
                </li>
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
                    href="/companies/commodity/copper"
                    className="text-gold-400 hover:underline"
                  >
                    Copper mining companies, with US symbols and US-dollar
                    market values →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/companies/commodity/gold"
                    className="text-gold-400 hover:underline"
                  >
                    Gold mining companies →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/indexes"
                    className="text-gold-400 hover:underline"
                  >
                    The JMI Junior Mining Index →
                  </Link>
                </li>
              </ul>
            </section>

            <AskSocratesBlock
              guide="how-canadian-mining-stocks-trade-in-the-us"
              prompts={SOCRATES_PROMPTS}
              compact
            />

            <RelatedResources
              slugs={[
                "liquidity-screener",
                "stock-comparator",
                "peer-comparison",
              ]}
              extra={[COMPANY_DATABASE]}
              intro={`The home market sets the price and the volume. These work from the home listings of the ${FLOORS.companies} companies on file:`}
            />
          </article>
        </div>
      </div>
    </>
  );
}

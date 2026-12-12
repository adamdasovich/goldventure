import type { Metadata } from "next";
import { routeModifiedIso, routeModifiedLong } from "@/lib/routeLastModified";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { AskSocratesBlock } from "@/components/guides/AskSocratesBlock";
import GuideAskRow from "@/components/guides/GuideAskRow";
import GuideFeed from "@/components/guides/GuideFeed";
import LifeRecord from "@/components/guides/LifeRecord";
import {
  RelatedResources,
  OPEN_FINANCINGS,
  CLOSED_FINANCINGS,
} from "@/components/guides/RelatedResources";
import { jsonLd } from "@/lib/jsonLd";
import { FLOORS } from "@/lib/countFloors";

/*
 * The Listed Issuer Financing Exemption (SEO plan of 2026-12-09: "life
 * offering" and "listed issuer financing exemption" are about 220 searches a
 * month and no page here answered them). Every rule cited was read in its
 * source on 2026-12-09: the CSA's adoption notice of 2022-09-08 (Part 5A of
 * NI 45-106, Form 45-106F19), Coordinated Blanket Order 45-935 of May 2025,
 * OSC Rule 45-513 (in force 2026-10-16), the CSA's proposed amendments and
 * revised staff FAQ of 2026-07-23, TSX-V Policy 1.1 and CSE Policy 6.
 * The higher limits rest on the blanket order, not yet on the instrument:
 * read the CSA's page again before moving this guide's date. A second read
 * the same day (the form's own items and instructions, s. 5A.2(h) and
 * (k)-(l), the blanket order's paragraphs (b) and (c), Staff Notice 45-330
 * Q14) corrected the dilution sentence (prior LIFE offerings count, and
 * from where), the form's item on earlier funds, and "in some provinces"
 * to the form's "other persons"; it added the cooling-off sentence, which
 * says only what Part 5A and the form do (whether Quebec's two-day right
 * reaches a LIFE purchase was not settled). "Some" units wait 60 days: 13
 * of the 92 LIFE unit rounds on file that day. The example release is
 * invented and says so (it was called "typical" and carries that 60-day
 * clause).
 *
 * No FAQPage markup (the plan: add no more); the questions are on the page.
 * The record section reads the financing table (LifeRecord): six hours.
 */
export const revalidate = 21600;

const PATH = "/guides/life-offerings-explained";
const CANONICAL = `https://juniorminingintelligence.com${PATH}`;
const TITLE = "LIFE Offerings Explained: The Listed Issuer Financing Exemption";
const DESCRIPTION =
  "What a LIFE offering is in Canada: who can buy, why the shares carry no four-month hold, the C$25 million and C$50 million limits and the offering document.";

export const metadata: Metadata = {
  title: { absolute: TITLE },
  description: DESCRIPTION,
  keywords: [
    "life offering",
    "listed issuer financing exemption",
    "life offering canada",
    "life financing",
    "life private placement",
    "form 45-106f19",
    "ni 45-106 part 5a",
    "life offering hold period",
    "life offering vs private placement",
  ],
  openGraph: {
    title: TITLE,
    description:
      "Who can buy, what is free-trading and what is not, the limits in force, the offering document, and the LIFE rounds junior miners have closed in the past 12 months.",
    type: "article",
    url: CANONICAL,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "LIFE Offerings Explained",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: TITLE,
    description:
      "No accredited-investor test and no four-month hold: how Canada's Listed Issuer Financing Exemption works, with the rounds on file.",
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
    "How Canada's Listed Issuer Financing Exemption (Part 5A of National Instrument 45-106) works: which companies may use it, who may buy, why the securities carry no four-month hold, the offering limits in force, the Form 45-106F19 offering document, the purchaser's rights, and the LIFE rounds on file.",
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
    { "@type": "Thing", name: "Listed Issuer Financing Exemption" },
    { "@type": "Thing", name: "Private placement" },
    { "@type": "Thing", name: "Junior Mining Finance" },
  ],
  isPartOf: {
    "@type": "WebPage",
    "@id":
      "https://juniorminingintelligence.com/guides/how-junior-mining-companies-raise-money",
  },
};

/* Wordings already checked on the guides they come from (raising money,
   placements and warrants): the same words in two places are one preset,
   asked once. */
const SOCRATES_PROMPTS = [
  {
    label: "Who is raising right now?",
    prompt:
      "Which junior miners have a financing open right now, and at what price?",
  },
  {
    label: "Open placements with a full warrant",
    prompt:
      "Which open private placements right now come with a full warrant, and at what exercise price?",
  },
  {
    label: "1911 Gold's last financing",
    prompt:
      "What did 1911 Gold's last financing look like: price, warrants and size?",
  },
];

const QUESTIONS: { q: string; a: string }[] = [
  {
    q: "What does LIFE stand for?",
    a: "Listed Issuer Financing Exemption. It is Part 5A of National Instrument 45-106, the Canadian rule that sets out when securities may be sold without a prospectus, and it has been in force since November 21, 2022. Releases call a round sold under it a LIFE offering or a LIFE financing.",
  },
  {
    q: "Is there a hold period on a LIFE offering?",
    a: "Not under securities law. Shares and warrants bought in a LIFE offering are not subject to the four-month resale restriction that applies to an ordinary private placement, so a buyer may sell them once the round closes. The exchanges add their own rule for some buyers: the TSX Venture Exchange keeps a four-month hold on securities issued to directors, officers, promoters, consultants and certain large holders, and the CSE has a similar rule for insiders. A buyer in the United States receives restricted securities under US law.",
  },
  {
    q: "Who can buy a LIFE offering?",
    a: "Anyone. The exemption is not limited to accredited investors or to any other class of buyer, and it does not require a dealer, a subscription agreement or a signed risk acknowledgement. In practice the company or its agent decides who is offered an allocation, and a broker may apply its own account rules.",
  },
  {
    q: "How much can a company raise under LIFE?",
    a: "In any 12 months, the greater of C$25 million and 20% of the market value of its listed securities, to a maximum of C$50 million, and the offering may not increase its listed shares outstanding by more than 50%. Those limits have applied since May 15, 2025 under a blanket order of the securities regulators. The instrument's own text still carries the original limits of C$5 million or 10% of market value, to C$10 million; the regulators proposed in July 2026 to write the higher limits into it.",
  },
  {
    q: "Is a LIFE offering a private placement?",
    a: "The exchanges and most releases treat it as one: it is sold without a prospectus, usually priced under the same exchange discount rules, and often announced beside an ordinary private placement. The difference is in what the buyer receives. LIFE securities come with an offering document, a right of action if that document misstates something, and no securities-law hold.",
  },
  {
    q: "Can flow-through shares be sold under LIFE?",
    a: "Yes. The regulators' guidance confirms that flow-through shares, including those sold through charity flow-through structures, may be sold under the exemption. A company may also sell a LIFE offering and a separate flow-through private placement side by side, in which case only the LIFE part is free of the hold.",
  },
];

const TH = "border border-slate-700 px-3 py-2 text-left text-gold-400";
const TD = "border border-slate-700 px-3 py-2 align-top";
const TDH = `${TD} font-semibold`;

export default function LifeOfferingsGuide() {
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
                <li className="text-slate-300">LIFE Offerings Explained</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              LIFE Offerings: The Listed Issuer Financing Exemption, Explained
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              A way for a listed Canadian company to sell new shares to anyone,
              without a prospectus and without the four-month hold. Who
              qualifies, how much can be raised, what the buyer gets, and what
              the record shows.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>Updated: {routeModifiedLong(PATH)}</span>
              <span>12 min read</span>
              <span>3,000 words</span>
            </div>
            <GuideAskRow
              guide="life-offerings-explained"
              topic="a LIFE offering"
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
              A <strong className="text-gold-400">LIFE offering</strong> is a
              financing sold under Canada&apos;s Listed Issuer Financing
              Exemption, in force since November 2022.
            </p>
            <ul className="list-disc pl-6 space-y-1 text-slate-200">
              <li>
                <strong>Who can buy:</strong> anyone. There is no
                accredited-investor test.
              </li>
              <li>
                <strong>Hold period:</strong> none under securities law. The
                shares are free-trading when the round closes, with exchange
                holds for insiders.
              </li>
              <li>
                <strong>Size:</strong> up to the greater of C$25 million and 20%
                of the company&apos;s market value, capped at C$50 million in 12
                months, and no more than 50% dilution.
              </li>
              <li>
                <strong>Paperwork:</strong> a news release and a short offering
                document (Form 45-106F19) on SEDAR+ and the company&apos;s
                website. No regulator reviews it.
              </li>
            </ul>
            <p className="text-slate-300 mt-3 mb-0 text-sm">
              Rules as in force in December 2026; the regulators have proposed
              amendments, described below. This guide is general information,
              not investment or legal advice.
            </p>
          </div>

          <p className="text-slate-300 mb-8 leading-relaxed">
            This piece covers one exemption. For the ordinary private placement
            it sits beside, see{" "}
            <Link
              href="/guides/private-placements-and-warrants"
              className="text-gold-400 hover:underline"
            >
              Private Placements and Warrants
            </Link>
            ; for the tax-driven class that is often sold in the same round, see{" "}
            <Link
              href="/guides/flow-through-shares-explained"
              className="text-gold-400 hover:underline"
            >
              Flow-Through Shares in Canada
            </Link>
            ; and for the whole ladder, from seed rounds to streams,{" "}
            <Link
              href="/guides/how-junior-mining-companies-raise-money"
              className="text-gold-400 hover:underline"
            >
              How Junior Mining Companies Raise Money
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
                <a href="#what-it-is" className="hover:text-gold-400">
                  What a LIFE offering is
                </a>
              </li>
              <li>
                <a href="#three-routes" className="hover:text-gold-400">
                  LIFE, a private placement and a prospectus offering compared
                </a>
              </li>
              <li>
                <a href="#who-can-use-it" className="hover:text-gold-400">
                  Which companies can use it
                </a>
              </li>
              <li>
                <a href="#limits" className="hover:text-gold-400">
                  How much can be raised
                </a>
              </li>
              <li>
                <a href="#hold-period" className="hover:text-gold-400">
                  The hold period, and who still has one
                </a>
              </li>
              <li>
                <a href="#offering-document" className="hover:text-gold-400">
                  The offering document and the buyer&apos;s rights
                </a>
              </li>
              <li>
                <a href="#in-the-record" className="hover:text-gold-400">
                  LIFE offerings in the record
                </a>
              </li>
              <li>
                <a
                  href="#reading-an-announcement"
                  className="hover:text-gold-400"
                >
                  How to read a LIFE announcement
                </a>
              </li>
              <li>
                <a href="#what-is-changing" className="hover:text-gold-400">
                  What is changing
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
            <section id="what-it-is" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What a LIFE offering is
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                In Canada a company that sells new securities must give buyers a
                prospectus, unless an exemption applies. For a junior miner the
                usual exemption is the{" "}
                <Link
                  href="/glossary/private-placement"
                  className="text-gold-400 hover:underline"
                >
                  private placement
                </Link>{" "}
                to accredited investors, and it comes with a price: the buyers
                are limited to people who meet a wealth or income test, and what
                they buy cannot be resold for four months and a day.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The{" "}
                <strong className="text-gold-400">
                  Listed Issuer Financing Exemption
                </strong>{" "}
                removes both conditions for a company that is already listed and
                already reporting. The reasoning of the Canadian Securities
                Administrators, who adopted it as Part 5A of National Instrument
                45-106 with effect from November 21, 2022, was that such a
                company&apos;s financial statements, technical reports and news
                releases are already public. A buyer can rely on that record
                plus a short document describing the offering, in place of a
                prospectus.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The result is a round that looks like a private placement in a
                news release (a price, often a unit with a{" "}
                <Link
                  href="/glossary/warrant"
                  className="text-gold-400 hover:underline"
                >
                  warrant
                </Link>
                , a closing date a few weeks out) and behaves like a public
                offering in the hands of the buyer: open to retail investors,
                and tradeable on the exchange the day it closes.
              </p>
            </section>

            <AskSocratesBlock
              guide="life-offerings-explained"
              feed={<GuideFeed kind="life" />}
              heading="See the financings on file"
              prompts={SOCRATES_PROMPTS}
            />

            {/* Section 2 */}
            <section id="three-routes" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                LIFE, a private placement and a prospectus offering compared
              </h2>
              <div className="overflow-x-auto mb-6">
                <table className="w-full min-w-[42rem] border border-slate-700 text-slate-300 text-sm">
                  <thead className="bg-slate-800">
                    <tr>
                      <th className={TH}></th>
                      <th className={TH}>LIFE offering</th>
                      <th className={TH}>
                        Private placement (accredited investors)
                      </th>
                      <th className={TH}>Prospectus offering</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className={TDH}>Who can buy</td>
                      <td className={TD}>Anyone</td>
                      <td className={TD}>
                        Accredited investors and others who fit an exemption
                      </td>
                      <td className={TD}>Anyone</td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>Resale hold</td>
                      <td className={TD}>
                        None under securities law; exchange holds for insiders
                      </td>
                      <td className={TD}>Four months and a day</td>
                      <td className={TD}>None</td>
                    </tr>
                    <tr>
                      <td className={TDH}>Document</td>
                      <td className={TD}>
                        Form 45-106F19, a short offering document no regulator
                        reviews
                      </td>
                      <td className={TD}>A subscription agreement</td>
                      <td className={TD}>
                        A prospectus, receipted by a regulator
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>Size limit</td>
                      <td className={TD}>
                        Greater of C$25 million and 20% of market value, to C$50
                        million in 12 months; 50% dilution
                      </td>
                      <td className={TD}>
                        None in securities law; exchange rules apply
                      </td>
                      <td className={TD}>None</td>
                    </tr>
                    <tr>
                      <td className={TDH}>Time to close</td>
                      <td className={TD}>
                        Within 45 days of the announcing release
                      </td>
                      <td className={TD}>Set by the exchange and the deal</td>
                      <td className={TD}>Set by the deal</td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>What can be sold</td>
                      <td className={TD}>
                        Listed shares, or units of a share and a warrant;
                        flow-through shares allowed
                      </td>
                      <td className={TD}>
                        Shares, units, debentures, subscription receipts
                      </td>
                      <td className={TD}>Any security the prospectus covers</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p className="text-sm text-slate-400 mb-0 leading-relaxed">
                Sources: Part 5A of National Instrument 45-106 and Form
                45-106F19; Coordinated Blanket Order 45-935; CSA Staff Notice
                45-330 (revised July 2026); as in force in December 2026.
              </p>
            </section>

            {/* Section 3 */}
            <section id="who-can-use-it" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Which companies can use it
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The exemption is for companies with a public record to rely on.
                To use it a company must:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  have been a reporting issuer in Canada for the 12 months
                  before the offering;
                </li>
                <li>
                  have equity securities listed on a recognised Canadian
                  exchange, which includes the TSX, the TSX Venture Exchange and
                  the CSE;
                </li>
                <li>
                  have filed every periodic and timely disclosure document it
                  owes;
                </li>
                <li>
                  have an operating business: a company that is, or was in the
                  past 12 months, a shell whose main asset is cash or its
                  listing cannot use it, and neither can an investment fund;
                </li>
                <li>
                  reasonably expect that, with the money raised, it will have
                  enough funds to meet its business objectives and liquidity
                  needs for 12 months.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                There are limits on purpose as well. The proceeds cannot be
                earmarked for a significant acquisition, a restructuring
                transaction, or any other transaction that needs a shareholder
                vote. And only plain securities qualify: listed shares, or units
                of a listed share and a warrant. Subscription receipts, special
                warrants and convertible debentures are out.
              </p>
            </section>

            {/* Section 4 */}
            <section id="limits" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                How much can be raised
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Two caps apply, one in dollars and one in dilution, and both
                count every LIFE offering of the previous 12 months.
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">Dollars.</strong> The
                  greater of C$25 million and 20% of the aggregate market value
                  of the company&apos;s listed securities, to a maximum of C$50
                  million. A company worth C$40 million therefore has a dollar
                  limit of C$25 million, though the dilution cap below will bind
                  first; one worth C$200 million, C$40 million; one worth C$400
                  million, C$50 million.
                </li>
                <li>
                  <strong className="text-gold-400">Dilution.</strong> The
                  offering, together with any other LIFE offering the company
                  closed in the previous 12 months, may not increase its
                  outstanding listed equity securities by more than 50%, counted
                  at the news release that announces the offering, or the first
                  of those earlier ones. Shares that warrants would create count
                  only if the warrants can be exercised within 60 days of
                  closing, which is why some LIFE units carry a warrant that
                  cannot be exercised for its first 60 days.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                These are not the numbers the exemption started with. As adopted
                in 2022 the limit was the greater of C$5 million and 10% of
                market value, to a maximum of C$10 million. On May 15, 2025 the
                regulators raised it to the figures above through Coordinated
                Blanket Order 45-935, which also bars an offering that would
                create a new control person. Ontario replaced its version of the
                order, which had an expiry date, with OSC Rule 45-513 on October
                16, 2026, on the same terms.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The change shows in the regulators&apos; own count. From the
                exemption&apos;s start to May 15, 2025, about 280 companies
                raised C$1.1 billion under it. In the 12 months after the limits
                were raised, 349 companies raised C$3.7 billion, and 40 of those
                offerings were above C$25 million.
              </p>
            </section>

            {/* Section 5 */}
            <section id="hold-period" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The hold period, and who still has one
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Securities sold under the exemption are not subject to the
                resale restrictions of National Instrument 45-102. In plain
                terms there is no four-month hold: a buyer can sell on the
                exchange once the round has closed and the shares are delivered.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Three groups are treated differently.
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    Insiders on the TSX Venture Exchange.
                  </strong>{" "}
                  The exchange&apos;s own four-month hold still applies to
                  securities issued to directors, officers, promoters,
                  consultants and certain holders of more than 10%, and to any
                  security issued below C$0.05.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Insiders on the CSE.
                  </strong>{" "}
                  The CSE introduced its own four-month hold for
                  prospectus-exempt issuances in 2025; in a LIFE offering it
                  falls on securities issued to insiders and certain
                  consultants.
                </li>
                <li>
                  <strong className="text-gold-400">US buyers.</strong> A buyer
                  in the United States takes the securities under a US
                  private-placement exemption, and they are restricted
                  securities under US law whatever Canadian law says.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Many companies announce a LIFE offering and an ordinary private
                placement together: the LIFE part for buyers who want
                free-trading shares, the concurrent part for insiders,
                flow-through subscribers or amounts above the LIFE limit. The
                release will say which securities carry the four-month hold.
                Read that sentence closely, because the two parts are often sold
                at the same price.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                For other shareholders the practical difference is timing. A
                placement&apos;s new shares reach the market in one block four
                months after closing. A LIFE round&apos;s shares can be sold
                from the first day. The{" "}
                <Link
                  href="/investor-tools/dilution-tracker"
                  className="text-gold-400 hover:underline"
                >
                  dilution tracker
                </Link>{" "}
                lists each company&apos;s rounds with their closing dates.
              </p>
            </section>

            {/* Section 6 */}
            <section id="offering-document" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The offering document and the buyer&apos;s rights
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A LIFE offering starts with two documents. The first is a news
                release announcing the offering and saying where the second can
                be found. The second is the offering document, in{" "}
                <strong className="text-gold-400">Form 45-106F19</strong>,
                signed by the chief executive and the chief financial officer,
                filed on SEDAR+ and posted on the company&apos;s website if it
                has one. The company cannot solicit buyers until the release is
                out and the document is filed, and the round must close within
                45 days of the release, in one closing or in tranches.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The form is short (the regulators expect about five pages) and
                written as questions. It says what the business is and what has
                changed recently, what the company expects to achieve with the
                money, how much it will have on hand after closing and how it
                will spend it, how it used the money it raised in the past 12
                months against what it had said it would do, and what fees and
                commissions it is paying. No securities regulator reviews it
                before the offering proceeds, and its cover says so.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                What the buyer gets in exchange is a statutory right. If the
                offering document contains a misrepresentation, the buyer can
                cancel the purchase or claim damages from the company, without
                having to show that they relied on the statement; in some
                provinces there is also a right to damages from other persons.
                The exemption gives no cooling-off period of its own: the form
                sets out these rights and refers the buyer to their
                province&apos;s securities legislation for the particulars and
                the time limits. An accredited investor in an ordinary private
                placement receives no offering document and, in most cases, has
                no equivalent statutory right.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Price is not set by the exemption. The exchanges&apos; private
                placement rules still apply: on the TSX Venture Exchange and the
                CSE the price may be no lower than the market price less a
                maximum discount of 25% for a stock up to C$0.50, 20% up to
                C$2.00 and 15% above that, and never under C$0.05.
              </p>
            </section>

            <LifeRecord />

            {/* Section 8 */}
            <section id="reading-an-announcement" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                How to read a LIFE announcement
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A release reads along these lines (the company and the figures
                are invented): &quot;The Company announces a non-brokered
                private placement of up to 12,500,000 units at C$0.40 per unit
                for gross proceeds of up to C$5,000,000, pursuant to the listed
                issuer financing exemption under Part 5A of National Instrument
                45-106. Each unit consists of one common share and one-half of
                one warrant, each whole warrant exercisable at C$0.60 for 24
                months, commencing 60 days after closing. There is an offering
                document related to the offering that can be accessed under the
                Company&apos;s profile at www.sedarplus.ca and on the
                Company&apos;s website.&quot; What to take from it:
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    The price against the market.
                  </strong>{" "}
                  Compare it with the close before the announcement. A LIFE
                  buyer can sell at once, so a deep discount is an immediate gap
                  between the new shares and the old.
                </li>
                <li>
                  <strong className="text-gold-400">The warrant.</strong> Half
                  or whole, the strike, the term, and whether there is a 60-day
                  wait before it can be exercised (some releases have one, most
                  on file here do not). Our{" "}
                  <Link
                    href="/guides/private-placements-and-warrants"
                    className="text-gold-400 hover:underline"
                  >
                    warrants guide
                  </Link>{" "}
                  covers how to value the difference.
                </li>
                <li>
                  <strong className="text-gold-400">
                    &quot;Up to&quot; and the minimum.
                  </strong>{" "}
                  An amount stated as &quot;up to&quot; is a ceiling. The
                  offering document says whether there is a minimum and what the
                  company will do if it raises less.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The concurrent placement.
                  </strong>{" "}
                  If there is one, note its size and who it is for. Its
                  securities carry the four-month hold.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The offering document itself.
                  </strong>{" "}
                  Open it. The table of available funds and the paragraph on how
                  the last 12 months&apos; money was spent are the two parts a
                  news release never carries.
                </li>
                <li>
                  <strong className="text-gold-400">
                    The size against the company.
                  </strong>{" "}
                  A round near the 50% dilution cap changes the share count more
                  than any other single fact in the release.
                </li>
              </ul>
            </section>

            {/* Section 9 */}
            <section id="what-is-changing" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What is changing
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The higher limits rest on a blanket order (in Ontario, on a
                local rule), not yet on the national instrument. On July 23,
                2026 the Canadian Securities Administrators proposed amendments
                to National Instrument 45-106 that would write those limits into
                Part 5A. The same proposal would give companies 60 days to close
                in place of 45, add a short-term liquidity test, and let a
                company formed by a reorganisation count its predecessor&apos;s
                reporting history. The comment period closed on October 21,
                2026, and no final amendments had been published by December
                2026.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Until they are, the rules in this guide apply. The source
                documents are public on the websites of the provincial
                securities commissions: the instrument and its form, the blanket
                order, and CSA Staff Notice 45-330, the regulators&apos; own
                questions and answers on the exemption.
              </p>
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
                    href="/guides/private-placements-and-warrants"
                    className="text-gold-400 hover:underline"
                  >
                    Private Placements and Warrants →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/guides/flow-through-shares-explained"
                    className="text-gold-400 hover:underline"
                  >
                    Flow-Through Shares in Canada →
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
                    href="/reports/financings"
                    className="text-gold-400 hover:underline"
                  >
                    Financing reports: each week and each month →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/glossary/category/mining-finance"
                    className="text-gold-400 hover:underline"
                  >
                    Glossary: Junior Mining Finance Terms →
                  </Link>
                </li>
              </ul>
            </section>

            <AskSocratesBlock
              guide="life-offerings-explained"
              prompts={SOCRATES_PROMPTS}
              compact
            />

            <RelatedResources
              slugs={["financing-flow", "dilution-tracker", "warrant-radar"]}
              extra={[OPEN_FINANCINGS, CLOSED_FINANCINGS]}
              intro={`A LIFE round changes the share count the day it closes. These follow the rounds of the ${FLOORS.companies} companies on file, announced and closed:`}
            />
          </article>
        </div>
      </div>
    </>
  );
}

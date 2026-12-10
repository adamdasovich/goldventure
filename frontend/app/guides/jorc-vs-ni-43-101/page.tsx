import type { Metadata } from "next";
import { routeModifiedIso, routeModifiedLong } from "@/lib/routeLastModified";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { AskSocratesBlock } from "@/components/guides/AskSocratesBlock";
import GuideAskRow from "@/components/guides/GuideAskRow";
import AsxCompaniesList from "@/components/guides/AsxCompaniesList";
import {
  RelatedResources,
  COMPANY_DATABASE,
} from "@/components/guides/RelatedResources";
import { jsonLd } from "@/lib/jsonLd";
import { FLOORS } from "@/lib/countFloors";

/*
 * JORC beside NI 43-101 (SEO plan of 2026-12-09: "jorc code" and "jorc vs
 * ni 43-101" are about 400 searches a month, 330 of them in Australia, and
 * no page here answered them). Every rule cited was read in the source on
 * 2026-12-09: the JORC Code 2012, ASX Listing Rules chapter 5 and Guidance
 * Note 31, NI 43-101 (consolidation in force since 2023-06-09) and its
 * companion policy, the CSA's proposal of 2025-06-12 and JORC's review
 * update of 2026-08-20. Neither replacement was in force that day: read
 * both again before moving this guide's date. A second read the same day
 * (Table 1's sections and clause 5, clause 11, Form 43-101F1 items 10 and
 * 14, CSA Staff Notice 43-307) corrected four sentences: who explains an
 * omitted line, the fifth section, where drill spacing sits, and whose list
 * the Recognised Professional Organisations are on. "Usually a PEA" rests
 * on that staff notice and on the record here (the earliest study on file
 * was a PEA for 32 of 49 projects that day). Drill spacing: the form in
 * force names "spacing or density" only for samples from exploration other
 * than drilling (item 9(c)); the page says so and points at items 10 and
 * 14, where it had said "in item 10" (one for the geologist's read).
 *
 * No technical-review line: the geologist has not read this guide. No
 * FAQPage markup (the plan: add no more); the questions are on the page.
 * The ASX list revalidates with its endpoint's day.
 */
export const revalidate = 21600;

const PATH = "/guides/jorc-vs-ni-43-101";
const CANONICAL = `https://juniorminingintelligence.com${PATH}`;
const TITLE = "JORC vs NI 43-101: How the Two Mining Reporting Codes Differ";
const DESCRIPTION =
  "JORC and NI 43-101 compared: who signs, what is filed, site visits, exploration targets, studies on Inferred resources, and what each regulator is changing.";

export const metadata: Metadata = {
  title: { absolute: TITLE },
  description: DESCRIPTION,
  keywords: [
    "jorc vs ni 43-101",
    "jorc code",
    "jorc code 2012",
    "ni 43-101 vs jorc",
    "competent person vs qualified person",
    "jorc table 1",
    "jorc resource categories",
    "asx mining reporting",
    "exploration target jorc",
    "scoping study vs pea",
  ],
  openGraph: {
    title: TITLE,
    description:
      "The Australasian JORC Code and Canada's NI 43-101 side by side: the signatory, the document, independence, site visits, exploration targets and early-stage studies.",
    type: "article",
    url: CANONICAL,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "JORC vs NI 43-101",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: TITLE,
    description:
      "Competent Person or Qualified Person, Table 1 or a technical report, scoping study or PEA: the two codes compared rule by rule.",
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
    "A rule-by-rule comparison of the JORC Code (2012 Edition), which ASX-listed companies report under, and Canada's National Instrument 43-101: the Competent Person and the Qualified Person, Table 1 and the technical report, independence, site visits, resource and reserve categories, exploration targets, studies that include Inferred resources, and the replacements both regulators have proposed.",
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
    { "@type": "Thing", name: "JORC Code" },
    { "@type": "Thing", name: "National Instrument 43-101" },
    { "@type": "Thing", name: "Mineral resource classification" },
  ],
};

/* Wordings already checked on the guides they come from (the resource
   categories guide and the NI 43-101 guide): the same words in two places
   are one preset, asked once. */
const SOCRATES_PROMPTS = [
  {
    label: "Resource updates this month",
    prompt:
      "Which juniors published an updated resource estimate in the last 30 days?",
  },
  {
    label: "Snowline's resource by category",
    prompt:
      "How does Snowline Gold's Valley resource split between measured, indicated and inferred?",
  },
  {
    label: "Who announced a study this month?",
    prompt:
      "Which juniors announced a PEA, pre-feasibility or feasibility study in the last 30 days?",
  },
];

const QUESTIONS: { q: string; a: string }[] = [
  {
    q: "Is a JORC resource the same as an NI 43-101 resource?",
    a: "The categories are the same ladder. Both codes belong to the CRIRSCO family of reporting standards and both use Inferred, Indicated and Measured Mineral Resources. What differs is the paperwork around the number: who may sign it, whether a full technical report has to be filed, whether that person had to visit the site, and how early an economic study may be published on it.",
  },
  {
    q: "Can a company listed in Canada report a JORC estimate?",
    a: "Under the rule in force in December 2026, yes, within limits. NI 43-101 names the JORC Code as an acceptable foreign code: a company incorporated outside Canada, or a Canadian company reporting on a property outside Canada, may use JORC categories, and its technical report must reconcile any material difference from the Canadian (CIM) categories. The replacement rule the Canadian regulators proposed in June 2025 would remove the list of acceptable foreign codes.",
  },
  {
    q: "Does the ASX accept an NI 43-101 estimate?",
    a: "Not as the company's own current estimate. An ASX-listed mining company's public reports must follow the JORC Code (Listing Rule 5.6). An estimate made under NI 43-101 before the company acquired the project can be published as a foreign estimate, with the cautionary statement the listing rules prescribe and a plan to verify it under JORC. A company admitted as an ASX Foreign Exempt Listing follows its home exchange's rules instead of chapter 5.",
  },
  {
    q: "What is a Competent Person?",
    a: "The JORC Code's signatory: a Member or Fellow of the Australasian Institute of Mining and Metallurgy, of the Australian Institute of Geoscientists, or of a Recognised Professional Organisation, with at least five years of experience relevant to the style of mineralisation and to the activity being reported. The announcement names the person, their employer and their professional body, and states that they consent to the form in which the information appears.",
  },
  {
    q: "What is JORC Table 1?",
    a: "A checklist printed as an appendix to the announcement. Section 1 covers sampling techniques and data, section 2 the reporting of exploration results, section 3 the estimation of Mineral Resources and section 4 the estimation of Ore Reserves; a fifth covers diamonds and other gemstones. Every relevant line is answered, or the Competent Person explains why it was left out: the Code calls this reporting on an 'if not, why not' basis.",
  },
  {
    q: "Is a Proved reserve the same as a Proven reserve?",
    a: "Yes. JORC writes Proved and Probable Ore Reserves; the Canadian definitions write Proven and Probable Mineral Reserves. Both are the economically mineable part of Measured and Indicated resources after a study has applied the modifying factors, and neither may be converted from Inferred material.",
  },
];

const TH = "border border-slate-700 px-3 py-2 text-left text-gold-400";
const TD = "border border-slate-700 px-3 py-2 align-top";
const TDH = `${TD} font-semibold`;

export default function JorcVsNi43101Guide() {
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
                <li className="text-slate-300">JORC vs NI 43-101</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              JORC vs NI 43-101: The Two Reporting Codes Compared
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              Australia&apos;s JORC Code and Canada&apos;s NI 43-101 use the
              same resource categories and different paperwork. Who signs, what
              gets filed, who has to visit the site, and how early a company may
              put a dollar figure on a deposit.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>Updated: {routeModifiedLong(PATH)}</span>
              <span>12 min read</span>
              <span>3,100 words</span>
            </div>
            <GuideAskRow
              guide="jorc-vs-ni-43-101"
              topic="a resource estimate"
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
              Both codes report{" "}
              <strong className="text-gold-400">
                Inferred, Indicated and Measured
              </strong>{" "}
              resources, and reserves on top of them. A tonne of Indicated
              resource means the same thing in Perth and in Vancouver. The
              differences are in the rules around the number.
            </p>
            <ul className="list-disc pl-6 space-y-1 text-slate-200">
              <li>
                <strong>JORC:</strong> a Competent Person signs, and the detail
                goes in <em>Table 1</em>, an appendix to the ASX announcement.
                No separate report is filed.
              </li>
              <li>
                <strong>NI 43-101:</strong> a Qualified Person signs, and a
                first or materially changed estimate triggers a full technical
                report, filed within 45 days. A Qualified Person must have
                inspected the property.
              </li>
              <li>
                <strong>Early studies:</strong> Canada allows a preliminary
                economic assessment that includes Inferred resources, with a
                fixed caution. Australia restricts production targets that rest
                on Inferred material.
              </li>
            </ul>
            <p className="text-slate-300 mt-3 mb-0 text-sm">
              Rules as in force in December 2026. Both regulators have
              replacements in progress, described below. This guide is general
              information, not investment or legal advice.
            </p>
          </div>

          {/* Table of contents */}
          <div className="bg-slate-800 border border-slate-700 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              In this guide
            </h2>
            <ol className="list-decimal pl-6 space-y-1 text-slate-300">
              <li>
                <a href="#what-each-is" className="hover:text-gold-400">
                  What each code is
                </a>
              </li>
              <li>
                <a href="#side-by-side" className="hover:text-gold-400">
                  JORC and NI 43-101 side by side
                </a>
              </li>
              <li>
                <a href="#who-signs" className="hover:text-gold-400">
                  Competent Person and Qualified Person
                </a>
              </li>
              <li>
                <a href="#the-document" className="hover:text-gold-400">
                  Table 1 and the technical report
                </a>
              </li>
              <li>
                <a href="#categories" className="hover:text-gold-400">
                  The categories: one ladder, two spellings
                </a>
              </li>
              <li>
                <a href="#early-studies" className="hover:text-gold-400">
                  Exploration targets, scoping studies and PEAs
                </a>
              </li>
              <li>
                <a href="#both-exchanges" className="hover:text-gold-400">
                  Companies listed on both exchanges
                </a>
              </li>
              <li>
                <a href="#what-is-changing" className="hover:text-gold-400">
                  What is changing
                </a>
              </li>
              <li>
                <a href="#reading-one" className="hover:text-gold-400">
                  Reading a JORC announcement if you know NI 43-101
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
            <section id="what-each-is" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What each code is
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The <strong className="text-gold-400">JORC Code</strong> is the
                Australasian Code for Reporting of Exploration Results, Mineral
                Resources and Ore Reserves, written by the Joint Ore Reserves
                Committee. The edition in force is the 2012 Edition, mandatory
                since December 1, 2013. It is a professional code that the ASX
                makes binding: chapter 5 of the ASX Listing Rules requires a
                listed mining company&apos;s public reports to follow it.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                <strong className="text-gold-400">NI 43-101</strong> is National
                Instrument 43-101, Standards of Disclosure for Mineral Projects,
                a securities rule of the Canadian Securities Administrators in
                force since 2001. It applies to every company that reports to a
                Canadian securities regulator, which covers the TSX, the TSX
                Venture Exchange and the CSE. The categories it uses are defined
                by the Canadian Institute of Mining, Metallurgy and Petroleum
                (the CIM Definition Standards of May 2014). Our guide to{" "}
                <Link
                  href="/guides/how-to-read-ni-43-101-report"
                  className="text-gold-400 hover:underline"
                >
                  reading an NI 43-101 report
                </Link>{" "}
                goes through the Canadian document section by section.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The two are relatives. Both follow the international template of
                CRIRSCO, the Committee for Mineral Reserves International
                Reporting Standards, which is why the category names match. The
                practical difference is legal form. JORC is a code enforced
                through an exchange&apos;s listing rules, built around
                disclosure in the announcement itself. NI 43-101 is securities
                law, built around a separate technical report in a prescribed
                form (Form 43-101F1) that sits on the public record.
              </p>
            </section>

            <AskSocratesBlock
              guide="jorc-vs-ni-43-101"
              heading="See how the categories look in a real estimate"
              prompts={SOCRATES_PROMPTS}
            />

            {/* Section 2 */}
            <section id="side-by-side" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                JORC and NI 43-101 side by side
              </h2>
              <div className="overflow-x-auto mb-6">
                <table className="w-full min-w-[40rem] border border-slate-700 text-slate-300 text-sm">
                  <thead className="bg-slate-800">
                    <tr>
                      <th className={TH}>Rule</th>
                      <th className={TH}>JORC Code (2012), ASX</th>
                      <th className={TH}>NI 43-101, Canada</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className={TDH}>Who signs</td>
                      <td className={TD}>
                        A Competent Person: member of the AusIMM, the AIG or a
                        recognised overseas body, five years&apos; relevant
                        experience
                      </td>
                      <td className={TD}>
                        A Qualified Person: engineer or geoscientist with a
                        degree, five years&apos; experience, in good standing
                        with a professional association
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>The document</td>
                      <td className={TD}>
                        The announcement, with Table 1 as an appendix
                      </td>
                      <td className={TD}>
                        A news release, then a technical report in Form 43-101F1
                      </td>
                    </tr>
                    <tr>
                      <td className={TDH}>When a full report is due</td>
                      <td className={TD}>
                        No separate report. Table 1 accompanies a first or
                        materially changed estimate
                      </td>
                      <td className={TD}>
                        Within 45 days of first disclosing a new or materially
                        changed resource, reserve or economic assessment
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>Independence</td>
                      <td className={TD}>
                        Not required in general. The employer and any conflict
                        are disclosed
                      </td>
                      <td className={TD}>
                        An independent Qualified Person for a first estimate, a
                        change of 100% or more, and certain filings
                      </td>
                    </tr>
                    <tr>
                      <td className={TDH}>Site visit</td>
                      <td className={TD}>
                        Disclosed in Table 1; if there was none, the company
                        says why
                      </td>
                      <td className={TD}>
                        Required: a Qualified Person makes a current personal
                        inspection
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>Reserve names</td>
                      <td className={TD}>Probable and Proved Ore Reserves</td>
                      <td className={TD}>
                        Probable and Proven Mineral Reserves
                      </td>
                    </tr>
                    <tr>
                      <td className={TDH}>Targets before a resource</td>
                      <td className={TD}>
                        An Exploration Target, as ranges of tonnes and grade
                        with a caution, never in a headline
                      </td>
                      <td className={TD}>
                        A target for further exploration, as ranges with a
                        caution of equal prominence
                      </td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>Studies on Inferred resources</td>
                      <td className={TD}>
                        Restricted: the Inferred share must be stated, and a
                        production target on Inferred alone needs an independent
                        report
                      </td>
                      <td className={TD}>
                        Barred, except in a preliminary economic assessment with
                        a fixed caution
                      </td>
                    </tr>
                    <tr>
                      <td className={TDH}>In-ground value</td>
                      <td className={TD}>Not to be reported</td>
                      <td className={TD}>Not to be disclosed</td>
                    </tr>
                    <tr className="bg-slate-800/50">
                      <td className={TDH}>Yearly statement</td>
                      <td className={TD}>
                        A resources and reserves statement in the annual report,
                        compared with the year before
                      </td>
                      <td className={TD}>
                        In the annual information form, which venture issuers do
                        not have to file
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p className="text-sm text-slate-400 mb-0 leading-relaxed">
                Sources: the JORC Code 2012 Edition, ASX Listing Rules chapter
                5, NI 43-101 and its companion policy, as in force in December
                2026.
              </p>
            </section>

            {/* Section 3 */}
            <section id="who-signs" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Competent Person and Qualified Person
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Each code rests on a named professional who takes responsibility
                for the numbers. Under JORC that is the{" "}
                <strong className="text-gold-400">Competent Person</strong>: a
                Member or Fellow of the Australasian Institute of Mining and
                Metallurgy (AusIMM), of the Australian Institute of
                Geoscientists (AIG), or of a Recognised Professional
                Organisation on the list kept on the JORC and ASX websites, with
                at least five years of experience relevant to the style of
                mineralisation or type of deposit and to the activity they are
                reporting on. A geologist with twenty years in coal is not a
                Competent Person for a narrow-vein gold resource.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Under NI 43-101 it is the{" "}
                <Link
                  href="/glossary/qualified-person"
                  className="text-gold-400 hover:underline"
                >
                  Qualified Person
                </Link>
                : an engineer or geoscientist with a university degree or
                equivalent accreditation, at least five years of experience,
                experience relevant to the project, and good standing with a
                professional association. Australian credentials count, with a
                condition. The rule&apos;s companion policy lists the foreign
                designations it accepts: for the AusIMM, Fellows and Chartered
                Professionals; for the AIG, Members, Fellows and Registered
                Professional Geoscientists.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                Independence
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Canada requires an independent Qualified Person at the moments
                that matter most to a new shareholder: when a company first
                becomes a reporting issuer, for a long-form prospectus, and for
                a first-time resource, reserve or preliminary economic
                assessment, or a change of 100% or more in one. Producing
                issuers are largely exempt. JORC does not require independence
                in general. It requires the announcement to say whether the
                Competent Person is a full-time employee, to name their
                employer, and to disclose any relationship that could be seen as
                a conflict.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                The site visit
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                NI 43-101 requires at least one Qualified Person responsible for
                a technical report to have made a current personal inspection of
                the property. The only deferral is for an early-stage property
                that weather makes unreachable, and the proposed new rule would
                remove it. JORC asks a question instead: Table 1 has a line for
                site visits, and a company whose Competent Person has not been
                to site must say so and say why.
              </p>
            </section>

            {/* Section 4 */}
            <section id="the-document" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Table 1 and the technical report
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                This is the difference a reader meets first. An ASX company that
                reports a first or materially changed resource publishes one
                document: the announcement, with a summary of the estimate up
                front and <strong className="text-gold-400">Table 1</strong>{" "}
                behind it. Table 1 is a checklist. Section 1 covers sampling
                techniques and data, section 2 the reporting of exploration
                results, section 3 the estimation and reporting of Mineral
                Resources and section 4 Ore Reserves; a fifth covers diamonds
                and other gemstones. Each line is answered, or the Competent
                Person explains why it was left out. The Code calls this the
                &quot;if not, why not&quot; basis.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A Canadian company publishes two. The news release comes first,
                with the estimate, the categories, the key assumptions and the
                name of the Qualified Person. Then, within 45 days, it files a
                technical report in the 27 items of Form 43-101F1, with the
                Qualified Person&apos;s certificate and consent. A technical
                report is also required with a prospectus, with an annual
                information form, and when a preliminary economic assessment is
                first disclosed.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Neither form is the stronger by itself. Table 1 puts the
                sampling, assay and estimation detail in front of the reader the
                same day, where a Canadian release can run for weeks ahead of
                its report. The technical report goes much deeper: geology,
                metallurgy, infrastructure and, at study stage, the full
                economic model. A reader who wants the cut-off grade and the
                estimation method will find them in section 3 of Table 1 or in
                item 14 of a Canadian report. The drill spacing has its own line
                in section 1 of Table 1, &quot;Data spacing and
                distribution&quot;. The form of a Canadian report asks for
                spacing only of samples from work other than drilling (item 9).
                For the drilling, item 10 asks for its type and extent and item
                14 for the assumptions behind the estimate, so the drill spacing
                is to be looked for in those two.
              </p>
            </section>

            {/* Section 5 */}
            <section id="categories" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                The categories: one ladder, two spellings
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Mineral Resources run Inferred, Indicated, Measured in both
                codes, in rising order of geological confidence. Reserves sit
                above them: the part of the Indicated and Measured resource that
                a study has shown can be mined at a profit once the modifying
                factors (mining, processing, costs, permits) are applied. JORC
                calls them Probable and{" "}
                <strong className="text-gold-400">Proved Ore Reserves</strong>;
                the Canadian definitions call them Probable and{" "}
                <strong className="text-gold-400">
                  Proven Mineral Reserves
                </strong>
                . Inferred material converts to neither. Our guide to{" "}
                <Link
                  href="/guides/inferred-vs-indicated-vs-measured-resources"
                  className="text-gold-400 hover:underline"
                >
                  inferred, indicated and measured resources
                </Link>{" "}
                explains what moves a tonne up the ladder.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Two reporting rules are shared as well. Both codes forbid
                publishing the gross value of the metal in the ground. Both
                allow a{" "}
                <Link
                  href="/glossary/copper-equivalent-cueq"
                  className="text-gold-400 hover:underline"
                >
                  metal-equivalent grade
                </Link>{" "}
                only with the grade of each metal that went into it; JORC also
                asks for the prices, the recoveries and the formula.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Both also deal with old numbers. A Canadian company may publish
                a <em>historical estimate</em>, one made before it acquired the
                property, if it gives the source and date, says what work is
                needed to verify it, and states that a Qualified Person has not
                done enough work to treat it as current. The ASX has matching
                rules for historical and foreign estimates (Listing Rules 5.10
                to 5.14), with a prescribed cautionary statement and a yearly
                report on progress in verifying them.
              </p>
            </section>

            {/* Section 6 */}
            <section id="early-studies" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Exploration targets, scoping studies and PEAs
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The codes differ most where a deposit is least proven.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                Before a resource
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                JORC defines an{" "}
                <strong className="text-gold-400">Exploration Target</strong>{" "}
                (clause 17): a statement of how much a prospect might hold,
                given as ranges of tonnes and grade. It must carry, in the same
                paragraph, a caution that the figure is conceptual and that
                there has been too little exploration to estimate a resource. It
                must say what work will test it and by when, and it must not
                appear in a headline. NI 43-101 permits the same thing under a
                plainer name, a target for further exploration, with ranges, the
                basis for them and a caution of equal prominence.
              </p>
              <h3 className="text-xl font-bold text-slate-200 mb-2">
                Putting economics on Inferred resources
              </h3>
              <p className="text-slate-300 mb-4 leading-relaxed">
                In Canada, an economic analysis that includes Inferred resources
                is prohibited, with one exception: the{" "}
                <Link
                  href="/glossary/preliminary-economic-assessment-pea"
                  className="text-gold-400 hover:underline"
                >
                  preliminary economic assessment
                </Link>
                . A PEA may include Inferred material if it says, with equal
                prominence, that the assessment is preliminary, that Inferred
                resources are too speculative geologically to be treated as
                reserves, and that there is no certainty the assessment will be
                realised. The first economic study of a Canadian-listed project
                is usually a PEA: the securities regulators&apos; staff call it
                &quot;generally the first signal to the public that a mineral
                project has potential viability&quot;.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Australia is stricter. A JORC scoping study must state how much
                of its production target is Inferred and where in the schedule
                that material falls. The ASX Listing Rules then add limits: a
                production target cannot be based on an Exploration Target, a
                target based only on Inferred resources needs a technical report
                from an independent Competent Person, and the ASX&apos;s
                guidance says it accepts such a target only in exceptional
                circumstances. The securities regulator, ASIC, adds that a
                company needs reasonable grounds for any forecast it publishes,
                and that cautionary wording does not supply them.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                The effect on what a reader sees: a Canadian junior with an
                Inferred resource will often publish a net present value. An ASX
                junior at the same stage meets the limits above before it can.
                Comparing the two companies on published NPV alone compares
                their rulebooks as much as their deposits.
              </p>
            </section>

            {/* Section 7 */}
            <section id="both-exchanges" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Companies listed on both exchanges
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                A company with a full listing on the ASX and a listing in Canada
                answers to both. A resource announcement goes to the ASX with
                Table 1, a named Competent Person and that person&apos;s
                consent. In Canada the same estimate is disclosed with a named
                Qualified Person, and a first or materially changed estimate
                still triggers the technical report within 45 days.
              </p>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Each side makes room for the other. NI 43-101 lists the JORC
                Code as an acceptable foreign code: a company incorporated
                outside Canada, or a Canadian company reporting on a property
                outside Canada, may use JORC categories, provided its technical
                report reconciles any material difference from the Canadian
                ones. On the Australian side, a company whose home exchange is
                elsewhere can be admitted as an ASX Foreign Exempt Listing,
                which follows its home rules and gives the ASX whatever it gives
                the home exchange. Outside that route, a company&apos;s own
                estimates on the ASX must be JORC estimates; an NI 43-101
                estimate made before the company bought the project can be
                published only as a foreign estimate, with its caution.
              </p>
              <AsxCompaniesList />
            </section>

            {/* Section 8 */}
            <section id="what-is-changing" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                What is changing
              </h2>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Both codes are being rewritten, and neither replacement was in
                force in December 2026.
              </p>
              <ul className="list-disc pl-6 space-y-2 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">JORC.</strong> The committee
                  has been reviewing the 2012 Edition and published a draft for
                  comment in 2024. Its update of August 2026 aims to finish the
                  new Code, a shorter Table 1 and guidance notes in the second
                  half of 2026; review by the ASX and ASIC, a consultation on
                  the listing rules and a transition period, still to be set,
                  come after that. Changes in the draft include a record of
                  relevant experience for every Competent Person and
                  environmental, social and regulatory matters named among the
                  modifying factors.
                </li>
                <li>
                  <strong className="text-gold-400">NI 43-101.</strong> The
                  Canadian Securities Administrators published a proposed
                  replacement on June 12, 2025; the comment period closed on
                  October 10, 2025, and no final rule had been adopted by
                  December 2026. The proposal would rename the preliminary
                  economic assessment a scoping study and the target for further
                  exploration an exploration target, both the JORC terms. It
                  would also remove the list of acceptable foreign codes, so
                  that an estimate disclosed in Canada would use the Canadian
                  definitions.
                </li>
              </ul>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Until a new rule takes effect on either side, the comparison in
                this guide stands. The source documents are public: the Code and
                its review updates at jorc.org, chapter 5 of the listing rules
                at asx.com.au, and NI 43-101 on the websites of the provincial
                securities commissions.
              </p>
            </section>

            {/* Section 9 */}
            <section id="reading-one" className="mb-16">
              <h2 className="text-3xl font-bold text-gold-400 mb-4">
                Reading a JORC announcement if you know NI 43-101
              </h2>
              <ol className="list-decimal pl-6 space-y-3 text-slate-300 mb-4">
                <li>
                  <strong className="text-gold-400">
                    Find the Competent Person statement.
                  </strong>{" "}
                  It is usually near the end. Note the name, the employer (the
                  company itself, or a consultancy), the professional body and
                  the consent.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Read the category split, not the total.
                  </strong>{" "}
                  The headline tonnes and grade are all categories together. The
                  table underneath says how much is Inferred.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Open Table 1, section 3.
                  </strong>{" "}
                  The cut-off grade and its basis, the estimation method, the
                  drill spacing behind each category and any metal-equivalent
                  formula are here, where a Canadian reader would look in the
                  technical report.
                </li>
                <li>
                  <strong className="text-gold-400">
                    Check the site-visit line.
                  </strong>{" "}
                  It is in Table 1. &quot;No site visit was undertaken&quot;
                  with a reason is allowed under JORC and would not be in
                  Canada.
                </li>
                <li>
                  <strong className="text-gold-400">
                    If there is a production target, find the Inferred share.
                  </strong>{" "}
                  A scoping study must state it, and where in the mine life that
                  material is scheduled.
                </li>
              </ol>
              <p className="text-slate-300 mb-4 leading-relaxed">
                Going the other way, an Australian reader of a Canadian junior
                should expect the release first and the report weeks later,
                should look for the words &quot;preliminary economic
                assessment&quot; before trusting an early NPV, and can read the
                full report free on the company&apos;s website or on SEDAR+, the
                Canadian regulators&apos; filing system. Our{" "}
                <Link
                  href="/guides/how-to-read-ni-43-101-report"
                  className="text-gold-400 hover:underline"
                >
                  NI 43-101 guide
                </Link>{" "}
                lists the five sections worth reading first.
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
                    href="/guides/how-to-read-ni-43-101-report"
                    className="text-gold-400 hover:underline"
                  >
                    NI 43-101 Explained: How to Read a Mining Technical Report →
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
                    href="/glossary/category/regulation-and-standards"
                    className="text-gold-400 hover:underline"
                  >
                    Glossary: Regulation and Standards →
                  </Link>
                </li>
                <li>
                  <Link
                    href="/companies/commodity/lithium"
                    className="text-gold-400 hover:underline"
                  >
                    Lithium companies on file →
                  </Link>
                </li>
              </ul>
            </section>

            <AskSocratesBlock
              guide="jorc-vs-ni-43-101"
              prompts={SOCRATES_PROMPTS}
              compact
            />

            <RelatedResources
              slugs={["grade-ranker", "resource-growth", "peer-comparison"]}
              extra={[COMPANY_DATABASE]}
              intro={`The categories mean the same under both codes, so estimates can be set side by side. These work from the resource estimates of the ${FLOORS.companies} companies on file:`}
            />
          </article>
        </div>
      </div>
    </>
  );
}

import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { fetchMonthList } from "@/lib/financingMonth";
import { routeModifiedLong } from "@/lib/routeLastModified";
import { SITE_DISCLAIMER } from "@/lib/siteDisclaimer";

const CANONICAL = "https://juniorminingintelligence.com/methods";

/*
 * Data sources and methods (SEO plan, 2026-12-09, section C "Trust
 * elements"): one block per dataset, each saying where it comes from, how
 * and how often it is read, what a person checks and what is known to be
 * missing. Written from what the pipelines do. Two of the owner's decisions
 * of that day bind the wording: insider trades are named as SEDI filings,
 * and SEDAR+ is never named as a source, because it is not crawled.
 * Move "/methods" in lib/routeLastModified.ts when a pipeline's description
 * here changes.
 */

// The newest monthly report's method box is linked by its month.
export const revalidate = 21600;

export const metadata: Metadata = {
  title: "Data Sources and Methods",
  description:
    "Where the releases, technical reports, financings, insider trades, prices and index levels on this site come from, and how each is read and checked.",
  alternates: { canonical: CANONICAL },
  openGraph: {
    title: "Data Sources and Methods | Junior Mining Intelligence",
    description:
      "One block per dataset: the source, how and how often it is read, what a person checks, and the known limits.",
    type: "website",
    url: CANONICAL,
  },
  robots: { index: true, follow: true },
};

const SECTIONS: { id: string; label: string }[] = [
  { id: "releases", label: "News releases" },
  { id: "documents", label: "Technical reports, filings and presentations" },
  { id: "financings", label: "Financings" },
  { id: "insiders", label: "Insider trades" },
  { id: "prices", label: "Prices, market value and share counts" },
  { id: "resources", label: "Resource estimates, studies and projects" },
  { id: "indexes", label: "The JMI indexes" },
  { id: "socrates", label: "Ask Socrates" },
  { id: "reports", label: "Reports and columns" },
  { id: "reuse", label: "Reusing the figures" },
  { id: "corrections", label: "Corrections" },
];

function H2({ id, children }: { id: string; children: React.ReactNode }) {
  return (
    <h2
      id={id}
      className="text-2xl font-bold text-gold-400 mt-12 mb-4 scroll-mt-24"
    >
      {children}
    </h2>
  );
}

/** One dataset's five answers, in the same order every time. */
function Facts({ rows }: { rows: { label: string; body: React.ReactNode }[] }) {
  return (
    <dl className="not-prose my-4 divide-y divide-slate-700/60 rounded-lg border border-slate-700 bg-slate-800/40">
      {rows.map((row) => (
        <div
          key={row.label}
          className="grid gap-1 px-4 py-3 sm:grid-cols-[11rem_1fr] sm:gap-4"
        >
          <dt className="text-sm font-semibold text-slate-200">{row.label}</dt>
          <dd className="text-sm leading-relaxed text-slate-300">{row.body}</dd>
        </div>
      ))}
    </dl>
  );
}

const A = "text-gold-400 hover:underline";

export default async function MethodsPage() {
  const months = await fetchMonthList(21600);
  const monthMethod = months.length
    ? `/reports/financings/${months[0].month}#how-this-is-counted`
    : "/reports/financings";
  return (
    <div className="min-h-screen bg-slate-900">
      <SiteHeader />
      <main className="max-w-3xl mx-auto px-4 sm:px-6 lg:px-8 py-12">
        <nav className="text-sm mb-6">
          <Link href="/" className="text-slate-400 hover:text-gold-400">
            Home
          </Link>
          <span className="text-slate-600 mx-2">/</span>
          <Link href="/about" className="text-slate-400 hover:text-gold-400">
            About
          </Link>
          <span className="text-slate-600 mx-2">/</span>
          <span className="text-slate-300">Data sources and methods</span>
        </nav>

        <h1 className="font-display text-3xl sm:text-4xl font-semibold text-gold-400 mb-3 tracking-tight italic">
          Data Sources and Methods
        </h1>
        <p className="text-slate-400 mb-8">
          Last reviewed {routeModifiedLong("/methods")}
        </p>

        <article className="prose prose-invert prose-slate max-w-none text-slate-300 leading-relaxed">
          <p>
            Every figure on this site is read from a company&apos;s own
            disclosure or from a public filing, by software, and some of it is
            then checked by a person. This page says, dataset by dataset, where
            the data comes from, how and how often it is read, what a person
            checks, and what is known to be missing. Each page that shows a
            figure links its source, and the source governs where the two
            differ.
          </p>

          <nav
            aria-label="On this page"
            className="not-prose my-8 rounded-lg border border-slate-700 bg-slate-800/40 p-5"
          >
            <h2 className="text-lg font-bold text-gold-400 mb-2">
              On this page
            </h2>
            <ol className="list-decimal pl-6 text-slate-300">
              {SECTIONS.map((s) => (
                <li key={s.id}>
                  <a
                    href={`#${s.id}`}
                    className="inline-flex min-h-11 items-center hover:text-gold-400 md:min-h-6 lg:min-h-0"
                  >
                    {s.label}
                  </a>
                </li>
              ))}
            </ol>
          </nav>

          <H2 id="releases">News releases</H2>
          <Facts
            rows={[
              {
                label: "Source",
                body: (
                  <>
                    Each company&apos;s own website: its news page, its feed or
                    the list its site draws. For a few companies, the
                    announcements feed of the exchange they report to. Only
                    press releases are kept: media coverage, interviews,
                    newsletters, videos and routine exchange forms are left out.
                  </>
                ),
              },
              {
                label: "How it is read",
                body: (
                  <>
                    A crawler reads every company&apos;s news list and stores
                    the headline, the date and the address of each release, then
                    reads the release&apos;s text from its page or its PDF.
                    Where a site lists a release under the day it was posted and
                    the release itself is datelined a day or more earlier, the
                    dateline is the date shown.
                  </>
                ),
              },
              {
                label: "How often",
                body: (
                  <>
                    Every morning, looking back three months. A release normally
                    appears here the morning after the company posts it.
                  </>
                ),
              },
              {
                label: "What a person checks",
                body: (
                  <>
                    Posts that do not look like the company&apos;s releases (a
                    new part of the site, a headline that does not name the
                    company) are held for the editor before they are shown,
                    which is also the guard against a compromised website. A
                    release whose listed year and dateline disagree is flagged
                    and read. Each Monday the editor gets a list of newswire
                    headlines that are on no company page.
                  </>
                ),
              },
              {
                label: "Known limits",
                body: (
                  <>
                    A release published on a newswire and never on the
                    company&apos;s site can be missing. A site that refuses
                    automated readers is read late or through its announcements
                    feed. Some older releases have a headline and a link but no
                    text, because the page no longer exists. French and German
                    versions of an English release are not stored.
                  </>
                ),
              },
            ]}
          />

          <H2 id="documents">Technical reports, filings and presentations</H2>
          <Facts
            rows={[
              {
                label: "Source",
                body: (
                  <>
                    The companies&apos; own documents, downloaded from their
                    websites: NI 43-101 technical reports and preliminary
                    economic assessments, financial statements and
                    management&apos;s discussion and analysis, annual reports,
                    management information circulars, corporate presentations
                    and fact sheets. SEDAR+ is not crawled. A document that is
                    only there is on file here only when the editor has added it
                    by hand.
                  </>
                ),
              },
              {
                label: "How it is read",
                body: (
                  <>
                    Nightly searches of each company&apos;s site find new
                    documents: a technical report after a release announces one,
                    financial filings on the company&apos;s own reporting
                    calendar, a circular ahead of its annual meeting. Each PDF
                    is converted to text, split into passages with their page
                    numbers, and indexed so that a search or an answer can point
                    to the page.
                  </>
                ),
              },
              {
                label: "How often",
                body: (
                  <>
                    Sites are searched every night; documents are converted in
                    batches three times a week, so a new report can take a few
                    days to become searchable.
                  </>
                ),
              },
              {
                label: "What a person checks",
                body: (
                  <>
                    Where the search is not sure which file is the report a
                    release announced, the editor chooses. A filing whose period
                    or kind is unclear from its link and its cover goes on a
                    review list for the editor.
                  </>
                ),
              },
              {
                label: "Known limits",
                body: (
                  <>
                    A report a company files with the regulator and does not
                    post on its own site is usually not on file. A scanned PDF
                    or one set in an unusual font can read poorly. A second copy
                    of a report at another address is attached to the first, not
                    stored twice.
                  </>
                ),
              },
            ]}
          />

          <H2 id="financings">Financings</H2>
          <Facts
            rows={[
              {
                label: "Source",
                body: (
                  <>
                    The company&apos;s own releases: the one that announces a
                    round, any that change its size, and the one that closes it.
                  </>
                ),
              },
              {
                label: "How it is read",
                body: (
                  <>
                    Each new release is tested for a financing. One that reads
                    as a financing is flagged, and software reads the terms from
                    its text: the amount, each class of security with its own
                    price (hard-dollar shares or units, flow-through shares or
                    units), and the warrants&apos; strike and expiry. A round is
                    one record from its announcement to its closing; an upsize
                    or a tranche is a dated change to it. Amounts are gross
                    proceeds in Canadian dollars; a round priced in another
                    currency is converted at the Bank of Canada&apos;s rate for
                    the day it closed.
                  </>
                ),
              },
              {
                label: "How often",
                body: (
                  <>
                    Releases are flagged the day they are stored; rounds are
                    recorded as the editor reviews the flags.
                  </>
                ),
              },
              {
                label: "What a person checks",
                body: (
                  <>
                    Every round. The editor reads the release behind each flag
                    and records, corrects or dismisses it; nothing is recorded
                    from the software&apos;s reading alone.
                  </>
                ),
              },
              {
                label: "Known limits",
                body: (
                  <>
                    A round shows as closed only once a release that says so is
                    on file, so a closing a company never announced leaves the
                    round open. A company&apos;s rounds from before it was added
                    to the site may be incomplete. Older rounds are restated to
                    today&apos;s share count only where the consolidation
                    between is on record.
                  </>
                ),
              },
            ]}
          />
          <p>
            Open rounds are on{" "}
            <Link href="/open-financings" className={A}>
              open financings
            </Link>
            , closed ones on{" "}
            <Link href="/closed-financings" className={A}>
              closed financings
            </Link>
            . The monthly financing report states its own counting rules under{" "}
            <Link href={monthMethod} className={A}>
              How this is counted
            </Link>
            .
          </p>

          <H2 id="insiders">Insider trades</H2>
          <Facts
            rows={[
              {
                label: "Source",
                body: (
                  <>
                    SEDI filings: the insider reports that directors, officers
                    and large holders of Canadian issuers file on the System for
                    Electronic Disclosure by Insiders.
                  </>
                ),
              },
              {
                label: "How it is read",
                body: (
                  <>
                    Each company&apos;s filings are fetched by its exchange
                    symbol through a market-data feed. One trade is often
                    reported by several insiders, a holding company and the
                    person who controls it for instance: every total counts such
                    a trade once, while each person&apos;s own page shows every
                    filing they made. A filed price more than 1,000 times the
                    share price is treated as a typing error: the filing is
                    shown as filed and left out of the totals.
                  </>
                ),
              },
              {
                label: "How often",
                body: <>Every evening.</>,
              },
              {
                label: "What a person checks",
                body: (
                  <>
                    A list of companies whose filings stopped arriving, usually
                    after a rename or a move between exchanges, which the editor
                    corrects; and filings the automatic rule cannot settle, read
                    on SEDI itself.
                  </>
                ),
              },
              {
                label: "Known limits",
                body: (
                  <>
                    Only companies listed on the TSX, the TSX Venture Exchange
                    or the CSE. A trade appears after the insider files it,
                    which the rules require within five days of the trade. A
                    renamed company can have a gap until its symbol is
                    corrected. The form states what was bought or sold, never
                    why.
                  </>
                ),
              },
            ]}
          />

          <H2 id="prices">Prices, market value and share counts</H2>
          <Facts
            rows={[
              {
                label: "Source",
                body: (
                  <>
                    Closing prices from market-data feeds for the TSX, the TSX
                    Venture Exchange, the CSE, the ASX and US markets. Shares
                    outstanding as the exchange reports them for Canadian
                    listings, and from a market-data feed for ASX and US
                    listings.
                  </>
                ),
              },
              {
                label: "How it is read",
                body: (
                  <>
                    Market value is the close multiplied by the shares
                    outstanding, in the currency of the listing, with a
                    US-dollar figure at the same day&apos;s exchange rate. A
                    company&apos;s US trading symbol is taken from its own
                    releases, where two of them state it beside the home ticker.
                  </>
                ),
              },
              {
                label: "How often",
                body: (
                  <>
                    Closes after each trading day; share counts and US symbols
                    once a week.
                  </>
                ),
              },
              {
                label: "What a person checks",
                body: (
                  <>
                    A close that moves fivefold or more from one day to the
                    next, which is nearly always a share consolidation, is
                    reported to the editor, who restates the price history;
                    until then the indexes price that company at its last close
                    before the move. A share count that doubles or halves, or
                    that differs by more than a quarter from the count in the
                    company&apos;s latest MD&amp;A, is reported to the editor.
                  </>
                ),
              },
              {
                label: "Known limits",
                body: (
                  <>
                    End-of-day prices only. A day without a trade has no price.
                    A consolidation of less than five to one can sit unrestated
                    until it is noticed. Prices are the feeds&apos; and are not
                    offered for reuse.
                  </>
                ),
              },
            ]}
          />

          <H2 id="resources">Resource estimates, studies and projects</H2>
          <Facts
            rows={[
              {
                label: "Source",
                body: (
                  <>
                    The technical reports on file and the companies&apos; own
                    descriptions of their projects.
                  </>
                ),
              },
              {
                label: "How it is read",
                body: (
                  <>
                    Software reads each report&apos;s resource and reserve
                    tables (tonnes, grade and contained metal by category) and
                    its study results (net present value, capital cost, the
                    metal price assumed) and stores them with the report they
                    came from. Net present value and capital cost are kept in
                    the currency the report states, Canadian or US dollars. A
                    project&apos;s province or state goes into a page title only
                    when a sentence in the company&apos;s own text names the
                    project and that place together.
                  </>
                ),
              },
              {
                label: "How often",
                body: (
                  <>
                    As each report is converted; project locations are checked
                    again every week.
                  </>
                ),
              },
              {
                label: "What a person checks",
                body: (
                  <>
                    Locations the check finds contradicted are read and
                    corrected by hand. Estimates are not re-read line by line by
                    a person.
                  </>
                ),
              },
              {
                label: "Known limits",
                body: (
                  <>
                    The figures are extracted, not re-estimated: an error in
                    reading a table is possible, and the report is the
                    authority. Cut-off grades are shown as the report states
                    them, without a unit. An estimate here can be older than a
                    company&apos;s newest one when the newer report is not on
                    file.
                  </>
                ),
              },
            ]}
          />
          <p>
            What the categories mean is in the guides to{" "}
            <Link
              href="/guides/inferred-vs-indicated-vs-measured-resources"
              className={A}
            >
              inferred, indicated and measured resources
            </Link>{" "}
            and to{" "}
            <Link href="/guides/how-to-read-ni-43-101-report" className={A}>
              reading an NI 43-101 report
            </Link>
            .
          </p>

          <H2 id="indexes">The JMI indexes</H2>
          <p>
            The Junior Mining Index and its four sub-indexes are calculated each
            trading day from closing prices and share counts, by rules published
            in full on the{" "}
            <Link href="/indexes/methodology" className={A}>
              index methodology
            </Link>{" "}
            page: which companies qualify, how weights are capped, the quarterly
            reviews, and what happens to a member whose price is held. Levels
            before the indexes went live on October 13, 2026 are reconstructed
            from the share counts on file when the indexes were built, and the
            charts mark that stretch. Each index page offers its daily levels as
            a CSV file.
          </p>

          <H2 id="socrates">Ask Socrates</H2>
          <p>
            Ask Socrates is the site&apos;s research assistant, an AI model. He
            answers from the releases, documents, financings and insider filings
            described above, and, where a question needs it, from a
            company&apos;s own website and a short list of outside sites
            (newswires, trade press, exchanges and regulators), and lists what
            he read under each answer. He does not recommend a security. An
            answer is written by the model at the moment it is asked and is not
            reviewed by a person before the reader sees it; the answers
            published on the site are chosen one by one by the editor, and each
            is labelled as his. Questions may be read by the editor, as the{" "}
            <Link href="/privacy" className={A}>
              privacy policy
            </Link>{" "}
            says.
          </p>

          <H2 id="reports">Reports and columns</H2>
          <p>
            The{" "}
            <Link href="/reports/weekly" className={A}>
              Weekly Snapshot
            </Link>
            , the{" "}
            <Link href="/reports/financings" className={A}>
              financing reports
            </Link>{" "}
            and the JMI year in review are counted from the tables above and
            stored when they are published, so a figure recorded later does not
            change a published report; a monthly report that is counted again
            says so, with the date. The columns signed &ldquo;The Editor&rdquo;
            (
            <Link href="/phrase-of-the-week" className={A}>
              Phrase of the Week
            </Link>
            ,{" "}
            <Link href="/release-record" className={A}>
              the Release and the Record
            </Link>
            ) state figures and quote releases word for word; each is published
            by the editor, never automatically. The technical guides a
            professional geologist (P.Geo.) has reviewed carry the date of the
            review.
          </p>

          <H2 id="reuse">Reusing the figures</H2>
          <p>
            The index levels and the summary figures of the published reports
            may be republished under{" "}
            <a
              href="https://creativecommons.org/licenses/by/4.0/"
              rel="license noopener"
              target="_blank"
              className={A}
            >
              CC BY 4.0
            </a>
            : credit Junior Mining Intelligence with a link to the page the
            figure came from. The licence does not cover the closing prices
            underneath, which belong to the data feeds, or the companies&apos;
            own documents. The{" "}
            <Link href="/terms" className={A}>
              terms of use
            </Link>{" "}
            govern everything else.
          </p>

          <H2 id="corrections">Corrections</H2>
          <p>
            A wrong figure is corrected once the source has been checked. The
            published columns print each correction under the piece with its
            date. To report an error, write to{" "}
            <a href="mailto:info@juniorminingintelligence.com" className={A}>
              info@juniorminingintelligence.com
            </a>{" "}
            with the page and the source.
          </p>
          <p>{SITE_DISCLAIMER}</p>
        </article>
      </main>
    </div>
  );
}

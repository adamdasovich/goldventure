import type { Metadata } from "next";
import {
  routeModifiedIso,
  routeModifiedLong,
} from "@/lib/routeLastModified";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { RelatedResources } from "@/components/guides/RelatedResources";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import type { ExportCatalog } from "@/lib/dataExportsApi";
import { jsonLd } from "@/lib/jsonLd";

const CANONICAL = "https://juniorminingintelligence.com/guides/data-exports";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const revalidate = 86400;

export const metadata: Metadata = {
  title: {
    absolute: "Downloading Junior Mining Data as CSV: A Guide to Data Exports",
  },
  description:
    "Download company, financing, insider, price, project and index data as CSV: what each export holds, how to filter it and open it in Excel, and the daily limits.",
  alternates: { canonical: CANONICAL },
  openGraph: {
    title: "Downloading Junior Mining Data as CSV",
    description:
      "Ten CSV exports of junior mining data: what each holds, how to filter and open them, and the limits.",
    type: "article",
    url: CANONICAL,
    siteName: "Junior Mining Intelligence",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Junior Mining Data Exports",
      },
    ],
  },
};

/**
 * The exports and the limits on this page come from GET /api/exports/
 * (core/views/exports.py), so the guide cannot drift from the catalog or
 * settings.EXPORT_LIMITS. These literals stand in only when that fetch
 * fails; they mirror the catalog and EXPORT_LIMITS as of 2026-11-04.
 * The full staff reference is the Data Exports Guide doc.
 */
type GuideExport = Pick<
  ExportCatalog["exports"][number],
  "key" | "title" | "summary" | "covers"
> & { columns?: Record<string, string[]> };

const FALLBACK_LIMITS: ExportCatalog["limits"] = {
  daily_max: 20,
  monthly_max: 200,
  fulltext_daily_max: 3,
  burst_per_minute: 5,
  fulltext_max_rows: 1000,
};

const FALLBACK_EXPORTS: GuideExport[] = [
  ["companies", "Company snapshot", "Every company"],
  ["releases", "Press releases", "The last 12 months"],
  ["financings", "Financings", "Every round"],
  ["projects", "Projects, resources and studies", "Every project"],
  ["cash", "Cash and working capital", "Every balance sheet read"],
  ["insiders", "Insider activity", "The last 12 months, open-market trades"],
  ["prices", "Price history", "The last 12 months, daily"],
  ["management", "Management and board", "Everyone current"],
  ["metals", "Metal prices", "Full history"],
  ["indexes", "JMI indexes", "Full history"],
].map(([key, title, covers]) => ({ key, title, covers, summary: "" }));

async function loadCatalog(): Promise<ExportCatalog | null> {
  try {
    return await fetchJsonOr404<ExportCatalog>(`${API_BASE_URL}/exports/`, {
      next: { revalidate: 86400 },
    });
  } catch {
    return null;
  }
}

function faq(l: ExportCatalog["limits"], count: number) {
  const qa = (name: string, text: string) => ({
    "@type": "Question",
    name,
    acceptedAnswer: { "@type": "Answer", text },
  });
  return {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: [
      qa(
        "Is downloading junior mining data free?",
        `Yes during the beta: any signed-in account can download all ${count} exports. After the beta, exports are part of the Prospector plan.`,
      ),
      qa(
        `Why does my press release file stop at ${l.fulltext_max_rows.toLocaleString("en-US")} rows?`,
        `A file with full release text holds up to ${l.fulltext_max_rows.toLocaleString("en-US")} releases unless you narrow it to companies you pick or your watchlist, at most 200 companies. Without full text there is no row cap.`,
      ),
      qa(
        "Can I choose which columns are in the file?",
        "No. Each export has fixed columns, listed on the page before you download. Some exports have a second layout, chosen with One row per, such as a financing round or each security class in it.",
      ),
      qa(
        "Does an investor tool's CSV count toward my limit?",
        `Yes. The Export CSV button on each investor tool counts toward the same ${l.daily_max} files a day as the exports page.`,
      ),
      qa(
        "Why do some cells start with an apostrophe?",
        "Text that starts with =, +, - or @ gets an apostrophe in front so a spreadsheet shows it as text instead of running it as a formula. Excel and Google Sheets hide the apostrophe. Numbers are never changed.",
      ),
    ],
  };
}

const H2 = "text-3xl font-bold text-gold-400 mb-4";
const P = "text-slate-300 mb-4 leading-relaxed";
const TH = "py-2 pr-4 text-left text-sm font-semibold text-slate-200";
const TD = "py-2 pr-4 align-top text-sm text-slate-300";

export default async function DataExportsGuide() {
  const catalog = await loadCatalog();
  const limits = catalog?.limits ?? FALLBACK_LIMITS;
  const exports: GuideExport[] = catalog?.exports.length
    ? catalog.exports
    : FALLBACK_EXPORTS;
  const faqSchema = faq(limits, exports.length);

  const articleSchema = {
    "@context": "https://schema.org",
    "@type": "Article",
    headline: "Downloading Junior Mining Data as CSV",
    description: metadata.description,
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
    datePublished: "2026-11-04",
    dateModified: routeModifiedIso("/guides/data-exports"),
    mainEntityOfPage: { "@type": "WebPage", "@id": CANONICAL },
  };

  const troubles = [
    [
      `You have reached today's maximum of ${limits.daily_max} exports.`,
      `Wait for midnight Eastern time, or fit what you need into fewer files.`,
    ],
    [
      `You have reached this month's maximum of ${limits.monthly_max} exports.`,
      "Wait for the 1st of the month, or write to us if you need more.",
    ],
    [
      `You have reached today's maximum of ${limits.fulltext_daily_max} full-text release files.`,
      "Untick Include full text, or wait for midnight Eastern time.",
    ],
    [
      "Too many exports in a minute.",
      "Wait the seconds the message shows, then try again.",
    ],
    [
      "Another export is still running on this account.",
      "Let the download in your other tab or window finish, or cancel it there.",
    ],
    [
      "A filter name followed by “unknown value”, “expected a date” or “out of range”",
      "Press Reset filters and set the filter again.",
    ],
    [
      "The download failed. Check your connection and try again.",
      "The connection dropped part-way. Try again; a partial file is not saved.",
    ],
    [
      "Exports are suspended on this account.",
      "An administrator stopped your exports. Write to us if you think it is a mistake.",
    ],
  ];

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
                <li className="text-slate-300">Data Exports</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              Downloading Junior Mining Data as CSV
            </h1>
            <p className="text-xl text-slate-300 mb-4">
              {exports.length} downloadable datasets, from company snapshots to
              insider trades: what each holds, how to narrow it, and how to open
              the file.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-slate-400">
              <span>Updated: {routeModifiedLong("/guides/data-exports")}</span>
              <span>6 min read</span>
            </div>
          </div>
        </div>

        <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
          <div className="bg-gradient-to-br from-gold-500/10 to-gold-500/5 border border-gold-500/30 rounded-lg p-6 mb-12">
            <h2 className="text-lg font-bold text-gold-400 mb-3">
              The 30-second answer
            </h2>
            <ul className="list-disc pl-6 space-y-1 text-slate-200">
              <li>
                Sign in, open{" "}
                <Link
                  href="/data-exports"
                  className="text-gold-400 hover:underline"
                >
                  Data Exports
                </Link>
                , pick a dataset, set the filters you want and press Download
                CSV.
              </li>
              <li>
                Every file opens in Excel, Google Sheets or Numbers: plain
                comma-separated values with one header row.
              </li>
              <li>
                You can download {limits.daily_max} files a day and{" "}
                {limits.monthly_max} a month. During the beta it is free for
                every signed-in account.
              </li>
            </ul>
          </div>

          <article className="prose prose-invert prose-slate max-w-none">
            <section id="what-you-can-download" className="mb-16">
              <h2 className={H2}>What you can download</h2>
              <p className={P}>
                Each export is one file, built when you ask for it from the same
                data the site shows. They cover every live company on the
                platform.
              </p>
              <div className="not-prose overflow-x-auto">
                <table className="w-full min-w-[32rem] border-collapse">
                  <thead className="border-b border-slate-700">
                    <tr>
                      <th className={TH}>Export</th>
                      <th className={TH}>Covers by default</th>
                      <th className={TH}>Columns</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    {exports.map((e) => {
                      const layouts = e.columns
                        ? Object.keys(e.columns).length
                        : 0;
                      const cols = e.columns
                        ? (Object.values(e.columns)[0]?.length ?? 0)
                        : 0;
                      return (
                        <tr key={e.key}>
                          <td className={TD}>
                            <span className="font-medium text-slate-100">
                              {e.title}
                            </span>
                            {e.summary && (
                              <span className="block text-slate-400">
                                {e.summary}
                              </span>
                            )}
                          </td>
                          <td className={TD}>{e.covers}</td>
                          <td className={`${TD} whitespace-nowrap`}>
                            {cols ? `${cols}` : ""}
                            {layouts > 1 ? ` · ${layouts} layouts` : ""}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            <section id="first-download" className="mb-16">
              <h2 className={H2}>Your first download</h2>
              <ol className="list-decimal pl-6 space-y-2 text-slate-300">
                <li>
                  Open <strong>Data Exports</strong> from the Tools menu, or go
                  to{" "}
                  <Link
                    href="/data-exports"
                    className="text-gold-400 hover:underline"
                  >
                    /data-exports
                  </Link>
                  , and sign in.
                </li>
                <li>
                  Pick a dataset. Each card shows its column count and what it
                  covers by default.
                </li>
                <li>
                  Set the filters you want. An empty filter means all of it.
                  Open <strong>Columns in this file</strong> to see every column
                  before you download.
                </li>
                <li>
                  Press <strong>Download CSV</strong>. The page shows the file
                  arriving and names it when it is saved.{" "}
                  <strong>Your exports</strong>, lower on the page, lists your
                  last 50 requests, and <strong>Run again</strong> loads the
                  same filters back.
                </li>
              </ol>
            </section>

            <section id="opening-the-file" className="mb-16">
              <h2 className={H2}>Opening the file</h2>
              <ul className="list-disc pl-6 space-y-2 text-slate-300">
                <li>
                  <strong>Excel:</strong> double-click the file. Accented names
                  show correctly.
                </li>
                <li>
                  <strong>Google Sheets:</strong> File &gt; Import &gt; Upload.
                </li>
                <li>
                  <strong>Numbers:</strong> open it like any spreadsheet.
                </li>
              </ul>
              <p className={P}>
                Dates are written year-month-day (2026-11-04). Numbers are plain
                digits with no thousands separators or currency symbols; each
                column name carries its unit or currency, such as Market Cap
                (USD). A yes/no column holds <em>yes</em> or a blank. A blank
                cell means the value is unknown, never zero.
              </p>
            </section>

            <section id="filters" className="mb-16">
              <h2 className={H2}>Filters that matter</h2>
              <ul className="list-disc pl-6 space-y-2 text-slate-300">
                <li>
                  <strong>My watchlist only</strong> limits the file to the
                  companies you watch. <strong>Companies</strong> lets you pick
                  up to 200 by name.
                </li>
                <li>
                  Press releases, insider activity and price history start{" "}
                  <strong>12 months back</strong>. Clear the From date for all
                  history.
                </li>
                <li>
                  <strong>One row per</strong> changes the file&apos;s shape:
                  financings by round or by security class, projects by project
                  or by resource estimate line, insider trades by transaction or
                  by company and month.
                </li>
                <li>
                  <strong>Include full text</strong> adds each release&apos;s
                  full text. It holds up to{" "}
                  {limits.fulltext_max_rows.toLocaleString("en-US")} releases
                  unless you narrow it to 200 companies or fewer.
                </li>
              </ul>
            </section>

            <section id="limits" className="mb-16">
              <h2 className={H2}>Limits</h2>
              <div className="not-prose overflow-x-auto">
                <table className="w-full min-w-[24rem] border-collapse">
                  <thead className="border-b border-slate-700">
                    <tr>
                      <th className={TH}>Limit</th>
                      <th className={TH}>Amount</th>
                      <th className={TH}>Resets</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    <tr>
                      <td className={TD}>Files a day</td>
                      <td className={TD}>{limits.daily_max}</td>
                      <td className={TD}>Midnight Eastern time</td>
                    </tr>
                    <tr>
                      <td className={TD}>Files a month</td>
                      <td className={TD}>{limits.monthly_max}</td>
                      <td className={TD}>The 1st of the month</td>
                    </tr>
                    <tr>
                      <td className={TD}>Release files with full text</td>
                      <td className={TD}>{limits.fulltext_daily_max} a day</td>
                      <td className={TD}>Midnight Eastern time</td>
                    </tr>
                    <tr>
                      <td className={TD}>Downloads in one minute</td>
                      <td className={TD}>{limits.burst_per_minute}</td>
                      <td className={TD}>A minute later</td>
                    </tr>
                    <tr>
                      <td className={TD}>Downloads at once</td>
                      <td className={TD}>1</td>
                      <td className={TD}>When the running one finishes</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p className={`${P} mt-4`}>
                The CSV button on each investor tool counts toward the same
                daily total. A refused request does not count; a download you
                cancel part-way does.
              </p>
            </section>

            <section id="troubleshooting" className="mb-16">
              <h2 className={H2}>When something goes wrong</h2>
              <div className="not-prose overflow-x-auto">
                <table className="w-full min-w-[32rem] border-collapse">
                  <thead className="border-b border-slate-700">
                    <tr>
                      <th className={TH}>The page says</th>
                      <th className={TH}>What to do</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    {troubles.map(([says, todo]) => (
                      <tr key={says}>
                        <td className={TD}>{says}</td>
                        <td className={TD}>{todo}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className={`${P} mt-4`}>
                A file with a header and no rows means the filters matched
                nothing: press Reset filters and narrow step by step. Long
                numbers shown as 1.2E+08 in Excel are only Excel&apos;s display;
                widen the column and every digit is there.
              </p>
            </section>

            <section id="personal-data" className="mb-16">
              <h2 className={H2}>What is never in a file</h2>
              <p className={P}>
                No email addresses, phone numbers, biographies, LinkedIn links
                or photos. Insider files give each insider&apos;s role, such as
                Director of Issuer, never their name, insider number or
                holdings. The management file has names and titles only, as the
                company profiles show them.
              </p>
            </section>

            <div className="not-prose mb-16">
              <Link
                href="/data-exports"
                className="inline-flex min-h-11 items-center rounded-md bg-gold-500 px-5 font-semibold text-slate-900 hover:bg-gold-400"
              >
                Open Data Exports
              </Link>
            </div>

            <section id="faq" className="mb-16">
              <h2 className={H2}>Frequently Asked Questions</h2>
              {faqSchema.mainEntity.map((qa) => (
                <div
                  key={qa.name}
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

            <RelatedResources
              slugs={[
                "financing-flow",
                "peer-comparison",
                "insider-placements",
              ]}
              intro="Each investor tool also saves its own table as CSV:"
            />
          </article>
        </div>
      </div>
    </>
  );
}

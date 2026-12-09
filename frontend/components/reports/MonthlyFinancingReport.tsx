import Link from "next/link";

import EmbedSnippet from "@/components/indexes/EmbedSnippet";
import SiteHeader from "@/components/SiteHeader";
import { companyHref } from "@/lib/companyUrl";
import { jsonLd } from "@/lib/jsonLd";
import {
  SITE,
  axisMonth,
  barModel,
  citeLine,
  longDay,
  monthImageUrl,
  monthSnippet,
  shortCad,
  shortDay,
  type MonthCompany,
  type MonthGroup,
  type MonthReport,
  type MonthRound,
} from "@/lib/financingMonth";

/**
 * A month's financing report: /reports/financings/<YYYY-MM> (SEO plan,
 * 2026-12-09). Every figure is the backend's frozen snapshot
 * (core/financing_month.py); this only lays it out. A server component: the
 * whole report is in the HTML a crawler reads.
 *
 * Equity is the headline and loans, royalties and warrant exercises stand
 * apart under their own heading: one total would read as money raised from
 * investors.
 */

const API_PUBLIC = "https://juniorminingintelligence.com/api";

function CompanyLink({ company }: { company: MonthCompany }) {
  return (
    <Link
      href={companyHref({ id: company.id, slug: company.slug })}
      className="font-medium text-slate-900 underline decoration-slate-300 underline-offset-2 hover:text-amber-800"
    >
      {company.name}
    </Link>
  );
}

function GroupTable({
  title,
  head,
  rows,
  total,
}: {
  title: string;
  head: string;
  rows: MonthGroup[];
  total: number;
}) {
  if (rows.length === 0) return null;
  return (
    <section>
      <h2 className="mb-3 text-xl font-bold text-slate-900">{title}</h2>
      <table className="w-full border border-slate-200 bg-white text-sm">
        <thead className="bg-slate-50 text-left text-slate-600">
          <tr>
            <th
              scope="col"
              className="border-b border-slate-200 px-2 py-2 sm:px-3"
            >
              {head}
            </th>
            <th
              scope="col"
              className="border-b border-slate-200 px-2 py-2 sm:px-3 text-right"
            >
              Rounds
            </th>
            <th
              scope="col"
              className="border-b border-slate-200 px-2 py-2 sm:px-3 text-right"
            >
              Raised
            </th>
            <th
              scope="col"
              className="border-b border-slate-200 px-2 py-2 sm:px-3 text-right"
            >
              Share
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key || r.label}>
              <td className="border-b border-slate-100 px-2 py-2 sm:px-3 text-slate-800">
                {r.label}
              </td>
              <td className="border-b border-slate-100 px-2 py-2 sm:px-3 text-right tabular-nums text-slate-600">
                {r.rounds}
              </td>
              <td className="border-b border-slate-100 px-2 py-2 sm:px-3 text-right tabular-nums text-slate-800">
                {shortCad(r.amount)}
              </td>
              <td className="border-b border-slate-100 px-2 py-2 sm:px-3 text-right tabular-nums text-slate-500">
                {total > 0 ? `${Math.round((r.amount / total) * 100)}%` : "–"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function RoundsTable({ rows }: { rows: MonthRound[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[34rem] border border-slate-200 bg-white text-sm">
        <thead className="bg-slate-50 text-left text-slate-600">
          <tr>
            <th scope="col" className="border-b border-slate-200 px-3 py-2">
              Company
            </th>
            <th
              scope="col"
              className="border-b border-slate-200 px-3 py-2 text-right"
            >
              Amount
            </th>
            <th scope="col" className="border-b border-slate-200 px-3 py-2">
              Kind
            </th>
            <th scope="col" className="border-b border-slate-200 px-3 py-2">
              Closed
            </th>
            <th scope="col" className="border-b border-slate-200 px-3 py-2">
              Source
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.financing_id} className="align-top">
              <td className="border-b border-slate-100 px-3 py-2">
                <CompanyLink company={r.company} />
                <span className="block text-xs text-slate-500">
                  {[r.company.ticker, r.metal].filter(Boolean).join(" · ")}
                </span>
              </td>
              <td className="border-b border-slate-100 px-3 py-2 text-right tabular-nums text-slate-900">
                {shortCad(r.amount)}
              </td>
              <td className="border-b border-slate-100 px-3 py-2 text-slate-700">
                {r.type_label}
                {(r.is_life || r.flow_through) && (
                  <span className="block text-xs text-slate-500">
                    {[r.is_life && "LIFE", r.flow_through && "flow-through"]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                )}
              </td>
              <td className="border-b border-slate-100 px-3 py-2 whitespace-nowrap text-slate-600">
                {shortDay(r.closing_date)}
              </td>
              <td className="border-b border-slate-100 px-3 py-2">
                {r.release_url ? (
                  <a
                    href={r.release_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex min-h-11 items-center text-amber-800 underline underline-offset-2 hover:text-amber-900 md:min-h-6"
                  >
                    Release
                  </a>
                ) : (
                  <span className="text-slate-400">–</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The bars at one drawing size. The page shows a 380-unit drawing below
 *  640px and the 760-unit one above: scaled to a 330px phone, the wide
 *  drawing's 12-unit words came out at about 5px. */
function MonthBars({
  report,
  width,
  height,
  left,
  className,
}: {
  report: MonthReport;
  width: number;
  height: number;
  left: number;
  className: string;
}) {
  // Room above the plot: the top line's figure is centred on it.
  const TOP = 14;
  const narrow = width < 500;
  const { bars, ticks } = barModel(report.series, width - left, height);
  return (
    <svg
      viewBox={`0 -${TOP} ${width} ${height + 34 + TOP}`}
      role="img"
      aria-label={`Equity raised by month, ${report.series[0]?.label} to ${report.label}. The table under the chart gives each month's figure.`}
      className={className}
    >
      {ticks.map((t) => (
        <g key={t.value}>
          <line
            x1={left}
            x2={width}
            y1={t.y}
            y2={t.y}
            stroke="#e2e8f0"
            strokeDasharray="3 5"
          />
          <text
            x={left - 6}
            y={t.y + 4}
            textAnchor="end"
            fontSize="12"
            fill="#64748b"
          >
            {shortCad(t.value)}
          </text>
        </g>
      ))}
      <line x1={left} x2={width} y1={height} y2={height} stroke="#94a3b8" />
      {bars.map((b) => (
        <g key={b.month}>
          <rect
            x={left + b.x}
            y={b.y}
            width={b.width}
            height={Math.max(b.height, b.amount > 0 ? 1 : 0)}
            fill={b.month === report.month ? "#b45309" : "#cbd5e1"}
          >
            <title>{`${b.label}: ${shortCad(b.amount)}, ${b.rounds} rounds`}</title>
          </rect>
          <text
            x={left + b.x + b.width / 2}
            y={height + 18}
            textAnchor="middle"
            fontSize="12"
            fill="#64748b"
          >
            {/* A phone's slot holds a letter, not "Jan ’26". */}
            {narrow ? axisMonth(b.month).slice(0, 1) : axisMonth(b.month)}
          </text>
        </g>
      ))}
    </svg>
  );
}

function MonthChart({ report }: { report: MonthReport }) {
  return (
    <figure className="rounded border border-slate-200 bg-white p-4">
      <MonthBars
        report={report}
        width={380}
        height={190}
        left={58}
        className="h-auto w-full sm:hidden"
      />
      <MonthBars
        report={report}
        width={760}
        height={220}
        left={62}
        className="hidden h-auto w-full sm:block"
      />
      <figcaption className="mt-2 text-sm text-slate-500">
        Equity rounds closed, by month, in Canadian dollars, from{" "}
        {report.series[0]?.label} to {report.label} (the darker bar). Loans,
        royalties and warrant exercises are not in the bars.
      </figcaption>
    </figure>
  );
}

export function monthJsonLd(report: MonthReport) {
  const canonical = `${SITE}/reports/financings/${report.month}`;
  const published = report.generated_at || `${report.as_of}T12:00:00Z`;
  const org = {
    "@type": "Organization",
    name: "Junior Mining Intelligence",
    url: SITE,
  };
  return [
    {
      "@context": "https://schema.org",
      "@type": "Article",
      headline: `Junior Mining Financings, ${report.label}`,
      description: report.summary[0] || "",
      datePublished: published,
      dateModified: report.revised_at || published,
      author: org,
      publisher: {
        ...org,
        logo: { "@type": "ImageObject", url: `${SITE}/logo.png` },
      },
      image: monthImageUrl(report.month),
      mainEntityOfPage: { "@type": "WebPage", "@id": canonical },
    },
    {
      "@context": "https://schema.org",
      "@type": "Dataset",
      name: `Junior mining financings, ${report.label}: monthly summary`,
      description: `${report.summary[0] || ""} Equity rounds closed by metal, exchange, kind and size, with flow-through and LIFE rounds, the outcome of rounds announced as "up to" an amount, and twelve months of monthly totals. Canadian dollars.`,
      url: canonical,
      creator: org,
      temporalCoverage: `${report.from}/${report.to}`,
      spatialCoverage: "Canada",
      variableMeasured: "Equity financings closed (rounds, CAD)",
      license: "https://creativecommons.org/licenses/by/4.0/",
      isAccessibleForFree: true,
      distribution: [
        {
          "@type": "DataDownload",
          encodingFormat: "text/csv",
          contentUrl: `${API_PUBLIC}/reports/financings/monthly/${report.month}/csv/`,
        },
      ],
    },
    {
      "@context": "https://schema.org",
      "@type": "BreadcrumbList",
      itemListElement: [
        { "@type": "ListItem", position: 1, name: "Home", item: SITE },
        {
          "@type": "ListItem",
          position: 2,
          name: "Financing reports",
          item: `${SITE}/reports/financings`,
        },
        {
          "@type": "ListItem",
          position: 3,
          name: report.label,
          item: canonical,
        },
      ],
    },
  ];
}

export default function MonthlyFinancingReport({
  report,
}: {
  report: MonthReport;
}) {
  const eq = report.equity;
  const [lead, ...rest] = report.summary;
  const up = report.up_to;
  const csv = `${API_PUBLIC}/reports/financings/monthly/${report.month}/csv/`;

  return (
    <>
      {monthJsonLd(report).map((block, i) => (
        <script
          key={i}
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: jsonLd(block) }}
        />
      ))}
      <SiteHeader active="/reports/financings" />
      <div className="min-h-screen bg-slate-50">
        <main className="mx-auto max-w-5xl px-4 py-10 sm:py-14">
          <nav className="mb-6 text-sm text-slate-500">
            <Link href="/" className="hover:text-amber-800">
              Home
            </Link>
            <span className="mx-2">/</span>
            <Link href="/reports/financings" className="hover:text-amber-800">
              Financing reports
            </Link>
            <span className="mx-2">/</span>
            <span className="text-slate-700">{report.label}</span>
          </nav>

          <header className="mb-8 border-b border-amber-700/40 pb-6">
            <p className="mb-2 text-xs font-semibold uppercase tracking-[0.2em] text-amber-700">
              Monthly financing report
            </p>
            <h1 className="text-3xl font-bold text-slate-900 sm:text-4xl">
              Junior Mining Financings: {report.label}
            </h1>
            <p className="mt-3 max-w-3xl text-base leading-relaxed text-slate-700">
              {lead}
            </p>
            {rest.length > 0 && (
              <ul className="mt-3 max-w-3xl list-disc space-y-1 pl-5 text-base leading-relaxed text-slate-600">
                {rest.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            )}
            <p className="mt-4 text-sm text-slate-500">
              Figures as recorded on {longDay(report.as_of)}
              {report.revised_at
                ? `; revised ${longDay(report.revised_at)}`
                : ""}
              . By The Editor. Information only, not investment advice.
            </p>
          </header>

          <div className="mb-10 grid grid-cols-2 gap-4 sm:grid-cols-4">
            {[
              ["Equity raised", shortCad(eq.amount)],
              ["Equity rounds", String(eq.rounds)],
              ["Median round", shortCad(eq.median)],
              ["Largest round", shortCad(eq.largest)],
            ].map(([label, value]) => (
              <div
                key={label}
                className="rounded border border-slate-200 bg-white p-4"
              >
                <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                  {label}
                </p>
                <p className="mt-1 text-2xl font-bold tabular-nums text-slate-900">
                  {value}
                </p>
              </div>
            ))}
          </div>

          <section className="mb-10">
            <h2 className="mb-3 text-xl font-bold text-slate-900">
              Twelve months of equity raised
            </h2>
            <MonthChart report={report} />
            <details className="mt-3 text-sm">
              <summary className="flex min-h-11 cursor-pointer items-center text-slate-600 hover:text-amber-800">
                The chart as a table
              </summary>
              <div className="overflow-x-auto">
                <table className="mt-2 w-full border border-slate-200 bg-white">
                  <thead className="bg-slate-50 text-left text-slate-600">
                    <tr>
                      <th scope="col" className="border-b px-2 py-2 sm:px-3">
                        Month
                      </th>
                      <th
                        scope="col"
                        className="border-b px-2 py-2 sm:px-3 text-right"
                      >
                        Rounds
                      </th>
                      <th
                        scope="col"
                        className="border-b px-2 py-2 sm:px-3 text-right"
                      >
                        Equity
                      </th>
                      <th
                        scope="col"
                        className="border-b px-2 py-2 sm:px-3 text-right"
                      >
                        Not equity
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.series.map((s) => (
                      <tr key={s.month}>
                        <td className="border-b border-slate-100 px-2 py-2 sm:px-3 text-slate-800">
                          {s.label}
                        </td>
                        <td className="border-b border-slate-100 px-2 py-2 sm:px-3 text-right tabular-nums text-slate-600">
                          {s.equity_rounds}
                        </td>
                        <td className="border-b border-slate-100 px-2 py-2 sm:px-3 text-right tabular-nums text-slate-800">
                          {shortCad(s.equity_amount)}
                        </td>
                        <td className="border-b border-slate-100 px-2 py-2 sm:px-3 text-right tabular-nums text-slate-500">
                          {shortCad(s.other_amount)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </section>

          <div className="mb-10 grid grid-cols-1 gap-8 md:grid-cols-2">
            <GroupTable
              title="By metal"
              head="Metal"
              rows={report.by_metal}
              total={eq.amount}
            />
            <GroupTable
              title="By exchange"
              head="Exchange"
              rows={report.by_exchange}
              total={eq.amount}
            />
            <GroupTable
              title="By kind of offering"
              head="Kind"
              rows={report.by_type}
              total={eq.amount}
            />
            <GroupTable
              title="By size of round"
              head="Size"
              rows={report.size_bands}
              total={eq.amount}
            />
          </div>

          <section className="mb-10 max-w-3xl">
            <h2 className="mb-3 text-xl font-bold text-slate-900">
              Flow-through and LIFE rounds
            </h2>
            <p className="leading-relaxed text-slate-700">
              {report.flow_through.rounds} of the {eq.rounds} equity rounds sold
              a flow-through class, for {shortCad(report.flow_through.amount)}{" "}
              of flow-through securities. {report.life.rounds} round
              {report.life.rounds === 1 ? "" : "s"} used the Listed Issuer
              Financing Exemption, raising {shortCad(report.life.amount)}: no
              hold period, and an offering document in place of a prospectus.
            </p>
            <p className="mt-2 text-sm text-slate-600">
              Read further:{" "}
              <Link
                href="/guides/flow-through-shares-explained"
                className="text-amber-800 underline underline-offset-2"
              >
                flow-through shares in Canada
              </Link>
              ,{" "}
              <Link
                href="/guides/life-offerings-explained"
                className="text-amber-800 underline underline-offset-2"
              >
                LIFE offerings explained
              </Link>{" "}
              and{" "}
              <Link
                href="/guides/private-placements-and-warrants"
                className="text-amber-800 underline underline-offset-2"
              >
                how private placements work
              </Link>
              .
            </p>
          </section>

          {up.rounds > 0 && (
            <section className="mb-10">
              <h2 className="mb-3 text-xl font-bold text-slate-900">
                Rounds announced as &ldquo;up to&rdquo; an amount
              </h2>
              <p className="mb-3 max-w-3xl leading-relaxed text-slate-700">
                {up.rounds} of the month&apos;s closed rounds were first
                announced as &ldquo;up to&rdquo; an amount. {up.below} closed
                below the amount first announced, {up.at} at it and {up.above}{" "}
                above it
                {up.median_ratio
                  ? `; the median closed at ${Math.round(up.median_ratio * 100)}% of the first amount`
                  : ""}
                . A round closes above its first amount when it is upsized on
                the way.
              </p>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[30rem] border border-slate-200 bg-white text-sm">
                  <thead className="bg-slate-50 text-left text-slate-600">
                    <tr>
                      <th scope="col" className="border-b px-3 py-2">
                        Company
                      </th>
                      <th scope="col" className="border-b px-3 py-2 text-right">
                        First announced
                      </th>
                      <th scope="col" className="border-b px-3 py-2 text-right">
                        Closed
                      </th>
                      <th scope="col" className="border-b px-3 py-2 text-right">
                        Of first amount
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {up.rows.map((r) => (
                      <tr key={r.financing_id}>
                        <td className="border-b border-slate-100 px-3 py-2">
                          <CompanyLink company={r.company} />
                        </td>
                        <td className="border-b border-slate-100 px-3 py-2 text-right tabular-nums text-slate-600">
                          {shortCad(r.first_announced)}
                        </td>
                        <td className="border-b border-slate-100 px-3 py-2 text-right tabular-nums text-slate-900">
                          {shortCad(r.closed)}
                        </td>
                        <td className="border-b border-slate-100 px-3 py-2 text-right tabular-nums text-slate-600">
                          {Math.round(r.ratio * 100)}%
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {report.largest.length > 0 && (
            <section className="mb-10">
              <h2 className="mb-3 text-xl font-bold text-slate-900">
                The largest equity rounds closed
              </h2>
              <RoundsTable rows={report.largest} />
            </section>
          )}

          {report.other.rounds > 0 && (
            <section className="mb-10">
              <h2 className="mb-3 text-xl font-bold text-slate-900">
                Not equity: counted separately
              </h2>
              <p className="mb-3 max-w-3xl leading-relaxed text-slate-700">
                {report.other.types
                  .map((t) => `${t.label}: ${t.rounds}, ${shortCad(t.amount)}`)
                  .join(". ")}
                . None of it is in the equity figures above: a loan is repaid, a
                royalty is a sale of future production, and a warrant exercise
                is an older round&apos;s second payment.
              </p>
              <RoundsTable rows={report.largest_other} />
            </section>
          )}

          <section className="mb-10 max-w-3xl">
            <h2 className="mb-3 text-xl font-bold text-slate-900">
              Announced in {report.label}
            </h2>
            <p className="leading-relaxed text-slate-700">
              {report.announced.companies} compan
              {report.announced.companies === 1 ? "y" : "ies"} first announced{" "}
              {report.announced.rounds} equity round
              {report.announced.rounds === 1 ? "" : "s"} in the month, for{" "}
              {shortCad(report.announced.amount)} at the amounts first
              announced. Some of them closed inside the month and are in the
              figures above; the rest are on the{" "}
              <Link
                href="/open-financings"
                className="text-amber-800 underline underline-offset-2"
              >
                open financings
              </Link>{" "}
              list until they close.
            </p>
          </section>

          <section
            id="how-this-is-counted"
            className="mb-10 max-w-3xl scroll-mt-24 rounded border border-slate-200 bg-white p-5"
          >
            <h2 className="mb-3 text-xl font-bold text-slate-900">
              How this is counted
            </h2>
            <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-slate-700">
              <li>
                A round is recorded from the company&apos;s own releases, by a
                person working a review queue. The companies are the junior
                miners on file here, nearly all listed on the TSX Venture
                Exchange, the TSX or the CSE.
              </li>
              <li>
                &ldquo;Raised&rdquo; means closed: a round counts in the month
                of its closing release. A round that closes in tranches counts
                once, in the month of its final closing, at its whole amount.
              </li>
              <li>
                Equity is private placements, bought deals and rights offerings.
                Loans, royalty and stream sales and warrant exercises are listed
                apart and never added to it.
              </li>
              <li>
                Amounts are gross proceeds in Canadian dollars. A round priced
                in another currency is converted at the Bank of Canada rate of
                its closing day.
              </li>
              <li>
                A company&apos;s metal is the one its flagship project is filed
                under, as for the{" "}
                <Link
                  href="/indexes/methodology"
                  className="text-amber-800 underline underline-offset-2"
                >
                  JMI indexes
                </Link>
                .
              </li>
              <li>
                The figures are frozen on the date above. A round recorded later
                is not added silently: a revision carries its own date.
              </li>
            </ul>
          </section>

          <section className="mb-10 max-w-3xl">
            <h2 className="mb-3 text-xl font-bold text-slate-900">
              Use these figures
            </h2>
            <p className="leading-relaxed text-slate-700">
              The summary figures and the chart are free to republish with a
              link to this page (
              <a
                href="https://creativecommons.org/licenses/by/4.0/"
                rel="license noopener noreferrer"
                target="_blank"
                className="text-amber-800 underline underline-offset-2"
              >
                CC BY 4.0
              </a>
              ).
            </p>
            <p className="mt-2 break-words rounded bg-slate-100 p-3 text-sm text-slate-700">
              Cite as: {citeLine(report)}
            </p>
            <p className="mt-3">
              <a
                href={csv}
                className="inline-flex min-h-11 items-center rounded border border-amber-700/60 px-4 font-medium text-amber-800 hover:bg-amber-50"
              >
                Download the summary (CSV)
              </a>
            </p>
            <EmbedSnippet
              kind="financings"
              tone="light"
              target={report.month}
              label="Embed the chart"
              note="A picture of the month's figures and the twelve-month chart, 1200 by 630, served from this site. The link around it is the attribution."
              image={monthImageUrl(report.month)}
              width={1200}
              height={630}
              snippet={monthSnippet(report.month, report.label)}
            />
          </section>

          {report.weeks.length > 0 && (
            <section className="mb-4">
              <h2 className="mb-3 text-xl font-bold text-slate-900">
                The month week by week
              </h2>
              <p className="mb-2 text-sm text-slate-600">
                Each weekly roundup counts the rounds announced in its week;
                this report counts the rounds closed in the month. A round
                announced in one month often closes in the next, so the weeks do
                not add up to the month.
              </p>
              <ul className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
                {report.weeks.map((w) => (
                  <li key={w}>
                    <Link
                      href={`/reports/financings/${w}`}
                      className="inline-flex min-h-11 items-center text-amber-800 underline underline-offset-2 hover:text-amber-900"
                    >
                      Week ending {shortDay(w)}
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </main>
      </div>
    </>
  );
}

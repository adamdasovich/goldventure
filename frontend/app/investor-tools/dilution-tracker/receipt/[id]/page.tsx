import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import SiteHeader from "@/components/SiteHeader";
import CardShareRow from "@/components/indexes/CardShareRow";
import EmbedSnippet from "@/components/indexes/EmbedSnippet";
import {
  hasReceipt,
  receiptHeight,
  receiptImagePath,
  receiptPageUrl,
  receiptSnippet,
  RECEIPT_W,
  RECEIPT_WIDE_H,
  type Receipt,
  type ReceiptLine,
} from "@/lib/dilutionReceipt";
import { toolTitle } from "../../../tools";

/**
 * /investor-tools/dilution-tracker/receipt/<company id>: the Dilution
 * Receipt on a page of its own (2026-12-04, the Socrates Personality Layer
 * doc, section 4). The page is the address a share carries: its share
 * picture is the receipt's 1200 x 630 card, the receipt itself is shown in
 * full, and every line is here as text with a link to its release, for a
 * screen reader and for anyone redoing the arithmetic.
 *
 * Every figure and sentence of the receipt comes from the API
 * (core/dilution_receipt.py); the page only draws them. What the page adds
 * in its own words is how to read a receipt, which is the same for every
 * company.
 *
 * noindex and out of the sitemap: 300-odd pages of the same table as the
 * Dilution Tracker's. A company with no receipt (no closed round on file,
 * or held because something is missing) is a 404.
 */

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// Rendered on every request, from the API's own ten-minute cache: the first
// reader of a shared link is often a preview fetcher, and an ISR copy is
// served stale once (the card's page, 56fbf9bc).
export const dynamic = "force-dynamic";

type Params = { params: Promise<{ id: string }> };

async function getReceipt(id: string): Promise<Receipt | null> {
  if (!/^[1-9]\d{0,6}$/.test(id)) return null;
  const receipt = await fetchJsonOr404<Receipt>(
    `${API_BASE_URL}/companies/${id}/dilution-receipt/`,
    { cache: "no-store" },
  );
  return hasReceipt(receipt) ? receipt : null;
}

export async function generateMetadata({ params }: Params): Promise<Metadata> {
  const { id } = await params;
  const r = await getReceipt(id);
  if (!r) return { title: "Dilution Receipt", robots: { index: false } };
  const title = `Dilution Receipt: ${r.company.name}`;
  const description = `${r.summary} Each round with its date, price and release. ${r.disclaimer}`;
  const url = receiptPageUrl(r.company.id);
  // The print date rides in the picture's address: a network that keeps a
  // picture by its address fetches the day's.
  const image = receiptImagePath(r.company.id, {
    wide: true,
    printed: r.printed,
  });
  return {
    // Absolute: the tool's layout above sets a plain title, which ends the
    // root's "| Junior Mining Intelligence" template for this segment.
    title: { absolute: `${title} | Junior Mining Intelligence` },
    description,
    alternates: { canonical: url },
    robots: { index: false, follow: true },
    openGraph: {
      title,
      description,
      url,
      type: "website",
      images: [
        {
          url: image,
          width: RECEIPT_W,
          height: RECEIPT_WIDE_H,
          alt: `${title}: the totals of its rounds on file`,
        },
      ],
    },
    twitter: {
      card: "summary_large_image",
      // A page's `twitter` replaces the root's whole, so the handle too.
      site: "@JuniorMini82636",
      title,
      description,
      images: [image],
    },
  };
}

function LineItem({ line }: { line: ReceiptLine }) {
  if (line.kind === "consolidation") {
    return (
      <li className="flex flex-wrap items-center justify-between gap-x-4 py-3 text-sm">
        <span className="font-semibold text-slate-100">
          <span className="mr-3 text-xs font-normal tabular-nums text-slate-400">
            {line.date_text}
          </span>
          {line.label}
        </span>
        <span className="text-slate-400">{line.note}</span>
      </li>
    );
  }
  if (line.kind === "earlier") {
    return (
      <li className="flex flex-wrap items-center justify-between gap-x-4 py-3 text-sm">
        <span className="text-slate-200">
          <span className="mr-3 text-xs tabular-nums text-slate-400">
            {line.date_text}
          </span>
          {line.label}
        </span>
        <span className="tabular-nums text-slate-200">
          {line.shares_text ? `${line.shares_text} shares` : ""}
        </span>
      </li>
    );
  }
  const left_out = line.counted === false;
  const label = line.label_text ?? line.label;
  return (
    <li className="flex flex-wrap items-center justify-between gap-x-4 py-1 text-sm">
      <span className="flex min-h-11 min-w-0 items-center">
        <span className="mr-3 shrink-0 text-xs tabular-nums text-slate-400">
          {line.date_text}
        </span>
        {line.url ? (
          <a
            href={line.url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex min-h-11 items-center text-slate-100 underline decoration-slate-600 underline-offset-4 hover:text-gold-400"
          >
            {label}
            <span className="sr-only">
              : the release of {line.date_text}, on the company&apos;s site
            </span>
          </a>
        ) : (
          <span className={left_out ? "text-slate-400" : "text-slate-100"}>
            {label}
          </span>
        )}
      </span>
      <span
        className={`shrink-0 tabular-nums ${left_out ? "text-slate-400" : "text-slate-200"}`}
      >
        {line.shares_text ? `${line.shares_text} ` : ""}
        {line.price_text ? `at ${line.price_text}` : ""}
        {left_out && line.excluded_text ? (
          <span className="ml-2 text-slate-500">({line.excluded_text})</span>
        ) : null}
      </span>
    </li>
  );
}

export default async function DilutionReceiptPage({ params }: Params) {
  const { id } = await params;
  const r = await getReceipt(id);
  if (!r) notFound();
  const company = r.company;
  const height = receiptHeight(r);
  const tracker = toolTitle("dilution-tracker");

  return (
    <div className="min-h-screen">
      <SiteHeader active="/investor-tools" />
      <main className="mx-auto max-w-3xl px-4 py-8 sm:px-6 lg:px-8">
        <p className="mb-2 text-sm">
          <Link
            href={`/investor-tools/dilution-tracker?company_id=${company.id}`}
            className="inline-flex min-h-11 items-center text-slate-400 hover:text-white md:min-h-9"
          >
            ← {tracker}: {company.name}
          </Link>
        </p>
        <h1 className="font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
          Dilution Receipt
        </h1>
        <p className="mt-2 text-lg text-slate-100">
          <Link
            href={company.path}
            className="inline-flex min-h-11 items-center hover:text-gold-400 md:min-h-9"
          >
            {company.name}
          </Link>
          {company.listing ? (
            <span className="ml-2 text-sm text-slate-400">
              {company.listing}
            </span>
          ) : null}
        </p>
        <p className="mt-2 text-slate-300">{r.summary}</p>

        {/* The receipt as it travels: the same picture a share or an embed
            shows, at half its drawn size. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={receiptImagePath(company.id, { printed: r.printed })}
          alt={`Dilution receipt for ${company.name}, ${r.header.window}. Every line follows as text.`}
          width={RECEIPT_W}
          height={height}
          className="mx-auto mt-6 h-auto w-full max-w-[600px] rounded-sm border border-slate-700"
        />
        <CardShareRow
          kind="receipt"
          code={String(company.id)}
          url={receiptPageUrl(company.id)}
          text={r.caption}
        />

        <section className="mt-8" aria-labelledby="receipt-lines">
          <h2
            id="receipt-lines"
            className="mb-3 text-xl font-bold text-gold-400"
          >
            The rounds, each with its release
          </h2>
          <ol className="divide-y divide-slate-800 rounded-lg bg-slate-900/50 px-4">
            {r.lines.map((line, i) => (
              <LineItem key={`${line.kind}-${line.date}-${i}`} line={line} />
            ))}
          </ol>
        </section>

        <section className="mt-8" aria-labelledby="receipt-totals">
          <h2
            id="receipt-totals"
            className="mb-3 text-xl font-bold text-gold-400"
          >
            The totals
          </h2>
          <dl className="divide-y divide-slate-800 rounded-lg bg-slate-900/50 px-4">
            {r.totals_lines.map((row) => (
              <div
                key={row.label}
                className="flex flex-wrap items-baseline justify-between gap-x-4 py-3 text-sm"
              >
                <dt className="text-xs uppercase tracking-wider text-slate-400">
                  {row.label}
                  {row.note ? (
                    <span className="ml-2 normal-case tracking-normal text-slate-500">
                      {row.note}
                    </span>
                  ) : null}
                </dt>
                <dd className="font-semibold tabular-nums text-slate-100">
                  {row.value}
                </dd>
              </div>
            ))}
          </dl>
          {r.notes.map((note) => (
            <p key={note} className="mt-2 text-sm text-slate-400">
              {note}
            </p>
          ))}
        </section>

        <section className="mt-8" aria-labelledby="receipt-reading">
          <h2
            id="receipt-reading"
            className="mb-3 text-xl font-bold text-gold-400"
          >
            How to read it
          </h2>
          <p className="text-sm text-slate-300">
            A receipt lists the closed financing rounds this site has on file
            for a company, each from its own release, with the securities sold
            and the price paid. A round sold in two classes is one line at its
            average price. Counts and prices from before a share consolidation
            are restated into today&apos;s shares.
          </p>
          <p className="mt-3 text-sm text-slate-300">
            Shares issued any other way are not on it: property payments,
            warrant and option exercises, and everything issued before the first
            round on file. So the rounds are set against today&apos;s share
            count; they do not add up to it. A round with no release on file, or
            whose count does not agree with its amount and price, is printed and
            left out of the totals. Warrants are the live ones of the rounds
            counted. Amounts are in Canadian dollars.
          </p>
          <p className="mt-3 text-sm text-slate-400">{r.disclaimer}</p>
          <p className="mt-3 text-sm">
            <Link
              href={`/investor-tools/dilution-tracker?company_id=${company.id}`}
              className="inline-flex min-h-11 items-center text-gold-400 hover:underline md:min-h-9"
            >
              {company.name} in the {tracker}: every round on file, open ones
              and insider take-up included
            </Link>
          </p>
        </section>

        <EmbedSnippet
          kind="receipt"
          target={String(company.id)}
          label="Embed this receipt on your site or newsletter"
          note="Paste the code where the receipt should appear. The picture follows the rounds on file and links back to this page. It is free to use with the link kept."
          image={receiptImagePath(company.id)}
          width={600}
          height={Math.round(height / 2)}
          snippet={receiptSnippet(company.id, company.name, height)}
        />
      </main>
    </div>
  );
}

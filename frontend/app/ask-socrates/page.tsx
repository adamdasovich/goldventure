import { Suspense } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import AskSocratesClient from "./AskSocratesClient";

const BASE = "https://juniorminingintelligence.com";

export const metadata: Metadata = {
  title: {
    absolute: "Ask Socrates: Junior Mining Research That Cites Its Sources",
  },
  description:
    "Ask Socrates, the research assistant of Junior Mining Intelligence, about any junior mining company: releases, financings, insider filings and NI 43-101 reports, with every source shown so you can check him.",
  openGraph: {
    title: "Ask Socrates - Junior Mining Intelligence",
    description:
      "A research assistant that reads the filings and shows its sources. Ask about a company, a financing, a resource or a technical report.",
    url: `${BASE}/ask-socrates`,
    type: "website",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Ask Socrates - Junior Mining Intelligence",
      },
    ],
  },
  alternates: { canonical: `${BASE}/ask-socrates` },
};

/**
 * The home of the assistant. The client component reads the query string
 * (?q, ?company, ?dialogue), which is what the Suspense boundary is for.
 */
export default function AskSocratesPage() {
  return (
    <Suspense fallback={<AskSocratesIntro />}>
      <AskSocratesClient />
    </Suspense>
  );
}

/**
 * What the server sends before the client mounts. The client reads the
 * query string, so without this the HTML of the page was an empty div:
 * 13 words and no h1 (crawl of 2026-11-17). A reader sees it for the
 * moment the assistant takes to load.
 */
function AskSocratesIntro() {
  return (
    <div className="min-h-screen bg-slate-900">
      <div className="mx-auto max-w-3xl px-4 py-16 sm:px-6">
        <h1 className="font-display text-2xl font-semibold italic tracking-tight text-gold-400 sm:text-3xl">
          Ask Socrates
        </h1>
        <p className="mt-4 text-lg leading-relaxed text-slate-300">
          Socrates is the research assistant of Junior Mining Intelligence. Ask
          about any junior mining company on the TSX, TSXV or CSE and he reads
          the record before answering: news releases, financings, insider
          filings, financial statements and NI 43-101 technical reports.
        </p>
        <p className="mt-4 leading-relaxed text-slate-300">
          Every answer lists the sources it was built from, so you can open the
          release or the filing and check it. He can pull one company&apos;s
          full dossier, screen the database by commodity, stage or market value,
          compare a stock with its JMI index, and read a release or a report in
          full.
        </p>
        <p className="mt-4 leading-relaxed text-slate-300">
          See{" "}
          <Link
            href="/ask-socrates/answers"
            className="text-gold-400 hover:underline"
          >
            answers Socrates has published
          </Link>
          , or browse the{" "}
          <Link href="/companies" className="text-gold-400 hover:underline">
            company database
          </Link>{" "}
          he reads from.
        </p>
        <p className="mt-8 text-sm text-slate-500">Loading the assistant…</p>
      </div>
    </div>
  );
}

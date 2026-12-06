import type { Metadata } from "next";
import InsidersClient from "./InsidersClient";

export const metadata: Metadata = {
  title: "Insider Buying & Selling",
  description:
    "Which junior mining insiders are buying their own stock. Open-market insider purchases and sales from SEDI filings, summed per TSX, TSX-V and CSE company.",
  openGraph: {
    title: "Who Bought, Who Sold: Junior Mining Insider Buying | Junior Mining Intelligence",
    description:
      "Open-market insider purchases and sales from SEDI filings, summed per TSX, TSX-V and CSE company, each trade counted once.",
    type: "website",
    url: "/insiders",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Who Bought, Who Sold: insider buying and selling at junior miners",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "Who Bought, Who Sold: Junior Mining Insider Buying",
    description:
      "Open-market insider purchases and sales from SEDI filings, summed per TSX, TSX-V and CSE company, each trade counted once.",
    images: ["/og-image.png"],
  },
  alternates: { canonical: "/insiders" },
};

export default function InsidersPage() {
  return (
    <>
      <InsidersClient />
      {/*
        The board is a client component; this static block gives the crawler
        a description of the page and how to read it. data-socrates-content:
        the text `manage.py import_guides` copies for Socrates.
      */}
      <section data-socrates-content className="max-w-6xl mx-auto px-4 pb-16">
        <h2 className="text-2xl font-semibold text-slate-100 mb-3">
          How to read insider filings
        </h2>
        <div className="grid md:grid-cols-3 gap-4 text-sm text-slate-400">
          <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-4">
            <h3 className="text-slate-200 font-medium mb-1">
              Open-market buys are the signal
            </h3>
            <p>
              An officer or director paying market price with their own cash is
              the clearest statement they can make. Grants, option exercises and
              share-plan purchases are compensation, not conviction, and are
              excluded from the board.
            </p>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-4">
            <h3 className="text-slate-200 font-medium mb-1">
              Placements count separately
            </h3>
            <p>
              Insiders taking up a private placement are buying, but at a
              negotiated price and often with warrants attached. Each
              company&apos;s Insider Activity tab shows placement participation
              on its own line.
            </p>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-4">
            <h3 className="text-slate-200 font-medium mb-1">
              Five days to file
            </h3>
            <p>
              Canadian insiders must report within five calendar days of a
              trade. Filings are collected every evening, so a trade can appear
              up to a week after it happened. The official record is SEDI.
            </p>
          </div>
        </div>
      </section>
    </>
  );
}

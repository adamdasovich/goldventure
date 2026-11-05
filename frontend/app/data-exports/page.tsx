import { Metadata } from "next";

import SiteHeader from "@/components/SiteHeader";
import {
  DATA_EXPORTS_GUIDE_SUMMARY,
  DATA_EXPORTS_GUIDE_URL,
} from "@/lib/dataExportsGuide";
import DataExportsClient from "./DataExportsClient";

export const metadata: Metadata = {
  title: "Data Exports - Junior Mining Data as CSV",
  description:
    "Download junior mining data as CSV: the company universe, financings, press releases, insider activity, projects and resources, cash positions, prices, metals and the JMI indexes.",
};

/**
 * /data-exports: the subscriber CSV exports (docs/DATA_EXPORTS.md). The
 * catalog, the filters, the download and the history are client-side
 * (DataExportsClient); the backend is core/views/exports.py.
 */
export default function DataExportsPage() {
  return (
    <div className="min-h-screen bg-slate-900">
      <SiteHeader active="/data-exports" />
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <header className="mb-8">
          <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
            Download the data · CSV for Excel and Sheets
          </p>
          <h1 className="mt-1 font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
            Data Exports
          </h1>
          <p className="mt-2 max-w-3xl text-slate-300">
            Ten datasets from the platform, each with its own filters. Every
            file opens straight into a spreadsheet: one header row, plain
            numbers, dates as YYYY-MM-DD.
          </p>
          <aside
            aria-label="New: Data Exports Guide"
            className="mt-5 max-w-3xl rounded-lg border border-gold-500/40 bg-gold-500/10 p-4 text-sm text-slate-200"
          >
            <span className="mr-2 rounded-full bg-gold-500 px-2 py-0.5 text-xs font-semibold uppercase tracking-wide text-slate-900">
              New
            </span>
            <strong className="text-gold-300">Data Exports Guide</strong>.{" "}
            {DATA_EXPORTS_GUIDE_SUMMARY}{" "}
            <a
              href={DATA_EXPORTS_GUIDE_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="text-gold-400 underline hover:text-gold-300"
            >
              Read the guide
              <span className="sr-only"> (opens in a new tab)</span> ↗
            </a>
          </aside>
        </header>
        <DataExportsClient />
      </main>
    </div>
  );
}

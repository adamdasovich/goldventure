import { Suspense } from "react";
import type { Metadata } from "next";
import AskSocratesClient from "./AskSocratesClient";

const BASE = "https://juniorminingintelligence.com";

export const metadata: Metadata = {
  title: "Ask Socrates: Junior Mining Research That Cites Its Sources",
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
    <Suspense fallback={<div className="min-h-screen" />}>
      <AskSocratesClient />
    </Suspense>
  );
}

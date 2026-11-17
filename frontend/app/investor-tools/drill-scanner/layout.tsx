import { Metadata } from "next";

const url = "https://juniorminingintelligence.com/investor-tools/drill-scanner";
// Worded as a search tool: for "understanding mining drill results" this
// page was shown at position 16 beside the guide at 14.5 (2026-11-17).
const description =
  "A search tool, not a guide: find the press releases that report drilling across 390+ junior mining companies, see the most active drillers, and filter by commodity.";

export const metadata: Metadata = {
  title: "Drill Result Scanner: Search Drilling Press Releases",
  description,
  keywords: [
    "drill result scanner",
    "mining drill results",
    "exploration news",
    "drill intercepts",
    "junior mining exploration",
  ],
  openGraph: {
    title:
      "Drill Result Scanner - Search Junior Mining Drill Results | Junior Mining Intelligence",
    description,
    type: "website",
    url,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Drill Result Scanner",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "Drill Result Scanner - Search Junior Mining Drill Results",
    description,
    images: ["/og-image.png"],
  },
  alternates: {
    canonical: url,
  },
};

export default function DrillScannerLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}

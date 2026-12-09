import { Metadata } from "next";
import { FLOORS } from "@/lib/countFloors";

const url = "https://juniorminingintelligence.com/investor-tools/drill-scanner";
// Worded as a search tool: for "understanding mining drill results" this
// page was shown at position 16 beside the guide at 14.5 (2026-11-17).
// Since 2026-12-09 the title says it is a screener (SEO plan): the 90 days
// to Dec 6 still showed it at 17 to 30 for "understanding / how to read
// drill results", none clicked, searches the guide is written for.
const description =
  `A search tool, not a guide: the press releases that report drilling across ${FLOORS.companies} junior mining companies, the most active drillers, filtered by commodity.`;

export const metadata: Metadata = {
  title: "Drill Result Scanner: Screen Drilling Press Releases by Metal",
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
      "Drill Result Scanner: Screen Drilling Press Releases by Metal | Junior Mining Intelligence",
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
    title: "Drill Result Scanner: Screen Drilling Press Releases by Metal",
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

import type { Metadata } from "next";
import { FLOORS } from "@/lib/countFloors";

export const metadata: Metadata = {
  title: {
    absolute: "Junior Mining Companies & Stocks on the TSX, TSXV and CSE",
  },
  description:
    `Browse ${FLOORS.companies} junior mining companies exploring gold, silver, lithium, copper, rare earths & critical minerals on TSXV and TSX, with resources and projects.`,
  keywords: [
    "junior mining companies",
    "gold mining companies",
    "silver mining stocks",
    "lithium exploration companies",
    "critical minerals companies",
    "rare earth mining",
    "copper mining stocks",
    "TSXV mining stocks",
    "TSX mining companies",
    "battery metals companies",
    "mining stock database",
    "mineral exploration companies",
    "Canadian mining companies",
    "mining resource estimates",
    "mining company analysis",
  ],
  openGraph: {
    title:
      "Junior Mining Companies: Gold, Silver & Critical Minerals | Junior Mining Intelligence",
    description:
      `Comprehensive database of ${FLOORS.companies} junior mining companies exploring gold, silver, lithium, copper, rare earths & critical minerals with detailed resource estimates.`,
    url: "https://juniorminingintelligence.com/companies",
    type: "website",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Junior Mining Companies Database",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "Junior Mining Companies: Gold, Silver & Critical Minerals",
    description:
      `Browse ${FLOORS.companies} junior mining companies with AI-powered analysis. Track gold, silver, lithium, copper, rare earths & critical minerals.`,
    images: ["/og-image.png"],
  },
  alternates: {
    canonical: "https://juniorminingintelligence.com/companies",
  },
};

export default function CompaniesLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  // No breadcrumb here: a layout wraps every profile and commodity page too,
  // and each of those emits its own full trail. The directory trail lives in
  // page.tsx, where it applies to exactly one URL.
  return children;
}

import type { Metadata } from "next";

export const metadata: Metadata = {
  title: {
    absolute: "JMI Junior Mining Indexes: Gold, Silver, Copper & Lithium",
  },
  description:
    "Daily market-cap-weighted indexes of Canadian-listed junior mining companies: the JMI Junior Mining Index and its gold, silver, copper and lithium sub-indexes, with members, weights and methodology.",
  alternates: { canonical: "https://juniorminingintelligence.com/indexes" },
  openGraph: {
    title: "JMI Junior Mining Indexes",
    description:
      "Benchmarks for the junior mining sector, calculated every trading day from the platform's own price feed.",
    url: "https://juniorminingintelligence.com/indexes",
    type: "website",
    // The master index's chart, the picture other sites embed
    // (app/embed/chart): a shared link shows the level and the year's line.
    // Until 2026-12-04 this block had no image, which drops the root's.
    images: [
      {
        url: "/embed/chart/jmi",
        width: 1200,
        height: 630,
        alt: "JMI Junior Mining Index: level and one-year chart",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    // A page's `twitter` replaces the root's whole, so the handle too.
    site: "@JuniorMini82636",
    title: "JMI Junior Mining Indexes",
    description:
      "Benchmarks for the junior mining sector, calculated every trading day from the platform's own price feed.",
    images: ["/embed/chart/jmi"],
  },
};

export default function IndexesLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}

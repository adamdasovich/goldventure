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
  },
};

export default function IndexesLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}

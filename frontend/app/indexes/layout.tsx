import type { Metadata } from "next";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import type { IndexSummary } from "@/lib/indexes";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

const DESCRIPTION =
  "Benchmarks for the junior mining sector, calculated every trading day from the platform's own price feed.";

/** The master index's last close, for the share picture's address; null
 *  when the API cannot say (the picture then goes without it). */
async function masterClose(): Promise<string | null> {
  try {
    const list = await fetchJsonOr404<{ indexes: IndexSummary[] }>(
      `${API_BASE_URL}/indexes/`,
      { next: { revalidate: 600 } },
    );
    return list?.indexes.find((i) => i.code === "jmi")?.latest?.date ?? null;
  } catch {
    return null;
  }
}

export async function generateMetadata(): Promise<Metadata> {
  // The master index's chart, the picture other sites embed
  // (app/embed/chart): a shared link shows the level and the year's line.
  // Until 2026-12-04 this block had no image, which drops the root's. The
  // close's date rides in the address, as on /indexes/<code>, so a network
  // that keeps a picture by its address fetches the new one after each
  // close; the route ignores it.
  const close = await masterClose();
  const card = `/embed/chart/jmi${close ? `?d=${close}` : ""}`;
  return {
    title: {
      absolute: "JMI Junior Mining Indexes: Gold, Silver, Copper & Lithium",
    },
    description:
      "Daily market-cap-weighted indexes of Canadian-listed junior mining companies: the JMI Junior Mining Index and its gold, silver, copper and lithium sub-indexes, with members, weights and methodology.",
    alternates: { canonical: "https://juniorminingintelligence.com/indexes" },
    openGraph: {
      title: "JMI Junior Mining Indexes",
      description: DESCRIPTION,
      url: "https://juniorminingintelligence.com/indexes",
      type: "website",
      images: [
        {
          url: card,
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
      description: DESCRIPTION,
      images: [card],
    },
  };
}

export default function IndexesLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}

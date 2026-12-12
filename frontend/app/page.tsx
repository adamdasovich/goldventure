import type { ComponentProps } from "react";
import { FLOORS } from "@/lib/countFloors";
import HomeClient from "./HomeClient";
import { isCard, type CoreShackCard } from "@/lib/coreShack";
import { todayToronto } from "@/lib/format";
import { fetchPlatformStats } from "@/lib/platformStats";
import { fetchSignupOffer } from "@/lib/signupOffer";
import { fetchPublicAnswers } from "@/lib/publicAnswers";
import type { HeroData } from "@/components/HeroCards";
import { jsonLd } from "@/lib/jsonLd";
import {
  ALL_FACETS,
  MIN_INDEXABLE,
  fetchFacetCompanies,
} from "@/lib/commodityFacets";
import HomeBrowseLinks, {
  type BrowseFacet,
} from "@/components/home/HomeBrowseLinks";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

const faqPageJsonLd = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: [
    {
      "@type": "Question",
      name: "What is a junior mining company?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "A junior mining company is a small to mid-sized exploration or development company focused on discovering and developing mineral deposits including gold, silver, lithium, copper, rare earths, and other critical minerals. These companies typically have market capitalizations under $500 million and are listed on exchanges like the TSX Venture Exchange (TSXV) or TSX.",
      },
    },
    {
      "@type": "Question",
      name: "What is NI 43-101?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "NI 43-101 is a Canadian National Instrument that sets standards for disclosure of scientific and technical information about mineral projects. It requires all public disclosures of mineral resources and reserves to be prepared or supervised by a Qualified Person and to follow strict reporting standards.",
      },
    },
    {
      "@type": "Question",
      name: "How do I track junior mining stocks?",
      acceptedAnswer: {
        "@type": "Answer",
        text: `Junior Mining Intelligence provides a comprehensive platform to track ${FLOORS.companies} junior mining companies exploring gold, silver, lithium, copper, rare earths, and critical minerals. Features include lightning-fast exploration data, NI 43-101 technical reports, mineral resource estimates, project financings, and AI-powered analysis. Our database includes companies listed on TSXV, TSX, and other major exchanges.`,
      },
    },
    {
      "@type": "Question",
      name: "What data does the platform provide?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Our platform provides comprehensive data including: company profiles and management teams, NI 43-101 technical reports, mineral resource estimates (gold, silver, copper, lithium, rare earths, nickel), exploration project details and locations, financing history and market data, news releases and press announcements, AI-powered company analysis, and lightning-fast precious metals and critical minerals pricing.",
      },
    },
    {
      "@type": "Question",
      name: "What are mineral resource categories?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Under NI 43-101, mineral resources are classified into three categories based on geological confidence: Inferred Resources (lowest confidence), Indicated Resources (moderate confidence), and Measured Resources (highest confidence). Measured and Indicated Resources can be converted to Mineral Reserves after economic feasibility is demonstrated.",
      },
    },
  ],
};

async function fetchCoreShack(): Promise<CoreShackCard | null> {
  try {
    const res = await fetch(`${API_BASE_URL}/core-shack/current/`, {
      next: { revalidate: 600 },
    });
    if (!res.ok) return null;
    const data = await res.json();
    return isCard(data) ? data : null;
  } catch {
    return null;
  }
}

/* The Live Now section (events, open financings, the featured property).
   Fetched here so the section is in the first HTML instead of inserting
   ~800px once a client fetch returned, which every visitor saw as a
   jump. Two-minute ISR matches the endpoint's own cache; undefined on a
   failure, and HeroCards then fetches on the client as before. */
async function fetchHeroData(): Promise<HeroData | undefined> {
  try {
    const res = await fetch(`${API_BASE_URL}/hero-section/`, {
      next: { revalidate: 120 },
    });
    if (!res.ok) return undefined;
    return (await res.json()) as HeroData;
  } catch {
    return undefined;
  }
}

/* Each commodity page with its count, for the link block (SEO plan,
   2026-12-09). The same fetches the commodity pages make (an hour's cache,
   shared). A facet too thin to be indexed is not linked; one whose fetch
   failed is linked without a count rather than failing the homepage. */
async function fetchBrowseFacets(): Promise<BrowseFacet[]> {
  const rows = await Promise.all(
    ALL_FACETS.map(async (f) => {
      try {
        const count = (await fetchFacetCompanies(f.query)).length;
        return { slug: f.slug, label: f.label, count };
      } catch {
        return { slug: f.slug, label: f.label, count: null };
      }
    }),
  );
  return rows.filter((r) => r.count === null || r.count >= MIN_INDEXABLE);
}

export default async function Home() {
  let initialArticles: NonNullable<
    ComponentProps<typeof HomeClient>["initialArticles"]
  > = [];
  let initialArticlesTotal = 0;
  // Live counts for the platform map's Socrates card; falls back to floors.
  const stats = await fetchPlatformStats();
  // The Core Shack: today's paid featured company, or nothing. Ten-minute
  // ISR matches the backend cache; the card itself is the platform's data.
  // Independent of each other: fetched together, one round-trip not two.
  // The offer too: the hero's question box states how many questions a new
  // account gets, and that number is the server's to say.
  // Published answers: the hero's A/B arm B′ (lib/experiments.ts, home1)
  // opens the one published to a dropdown question, when there is one.
  const [coreShack, hero, offer, browseFacets, published] = await Promise.all([
    fetchCoreShack(),
    fetchHeroData(),
    fetchSignupOffer(),
    fetchBrowseFacets(),
    fetchPublicAnswers(),
  ]);

  try {
    const res = await fetch(
      `${API_BASE_URL}/news/articles/?limit=8&offset=0&days=7`,
      // 15-min ISR: news is fresh enough for crawlers; saves per-request
      // round-trips to the Django API on the homepage.
      { next: { revalidate: 900 } },
    );
    if (res.ok) {
      const data = await res.json();
      initialArticles = data.articles || [];
      initialArticlesTotal = data.total || initialArticles.length;
    }
  } catch {
    // Fall back to client-side fetch
  }

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(faqPageJsonLd) }}
      />
      <HomeClient
        initialArticles={initialArticles}
        coreShack={coreShack}
        hero={hero}
        initialArticlesTotal={initialArticlesTotal}
        stats={stats}
        today={todayToronto()}
        signupChatLimit={offer.signup_chat_limit}
        publishedAnswers={published.map((a) => ({
          slug: a.slug,
          question: a.question,
        }))}
        browse={
          <HomeBrowseLinks
            facets={browseFacets}
            companies={stats.companies}
          />
        }
      />
    </>
  );
}

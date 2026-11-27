import type { ComponentProps } from "react";
import HomeClient from "./HomeClient";
import { isCard, type CoreShackCard } from "@/lib/coreShack";
import { todayToronto } from "@/lib/format";
import { fetchPlatformStats } from "@/lib/platformStats";
import { fetchSignupOffer } from "@/lib/signupOffer";
import type { HeroData } from "@/components/HeroCards";
import { jsonLd } from "@/lib/jsonLd";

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
        text: "Junior Mining Intelligence provides a comprehensive platform to track 400+ junior mining companies exploring gold, silver, lithium, copper, rare earths, and critical minerals. Features include lightning-fast exploration data, NI 43-101 technical reports, mineral resource estimates, project financings, and AI-powered analysis. Our database includes companies listed on TSXV, TSX, and other major exchanges.",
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

/* The newest published Socrates answer, for the hero's "Read an answer"
   link: what an answer looks like, readable without an account. */
async function fetchLatestAnswer(): Promise<{
  slug: string;
  title: string;
} | null> {
  try {
    const res = await fetch(`${API_BASE_URL}/socrates/public/`, {
      next: { revalidate: 600 },
    });
    if (!res.ok) return null;
    const data = (await res.json()) as {
      results?: { slug: string; title: string; published_at?: string | null }[];
    };
    // The newest published, not the list's first row: the list is in the
    // order the questions were asked, so an answer published today to an
    // older question never showed here (code review of 2026-11-23).
    const latest = (data.results ?? []).reduce<{
      slug: string;
      title: string;
      published_at?: string | null;
    } | null>(
      (best, r) =>
        !best || (r.published_at ?? "") > (best.published_at ?? "") ? r : best,
      null,
    );
    return latest ? { slug: latest.slug, title: latest.title } : null;
  } catch {
    return null;
  }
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
  const [coreShack, hero, latestAnswer, offer] = await Promise.all([
    fetchCoreShack(),
    fetchHeroData(),
    fetchLatestAnswer(),
    fetchSignupOffer(),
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
        latestAnswer={latestAnswer}
        today={todayToronto()}
        signupChatLimit={offer.signup_chat_limit}
      />
    </>
  );
}

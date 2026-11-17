import { Metadata } from "next";
import Link from "next/link";
import { Badge } from "@/components/ui/Badge";
import SiteHeader from "@/components/SiteHeader";
import PlatformMap from "@/components/PlatformMap";
import AskSocratesPanel from "@/components/socrates/AskSocratesPanel";
import AskEditorMount from "@/components/AskEditorMount";
import { todayToronto } from "@/lib/format";
import { fetchPlatformStats, fmtCount, fmtRefresh } from "@/lib/platformStats";

import { jsonLd } from "@/lib/jsonLd";
const BASE = "https://juniorminingintelligence.com";

export const metadata: Metadata = {
  title: {
    absolute: "Platform Map: The Junior Mining Database Behind Every Feature",
  },
  description:
    "Everything Junior Mining Intelligence does, in one view: a private database of the junior mining sector refreshed every morning, Ask Socrates, a research assistant that cites its sources, open and closed financings, investor tools, market indexes, briefings, events and a property marketplace.",
  openGraph: {
    title: "Platform Map - Junior Mining Intelligence",
    description:
      "One library, everything you need: how the database powers Ask Socrates, Open and Closed Financings, the investor tools and the rest of the platform.",
    url: `${BASE}/platform`,
    type: "website",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Junior Mining Intelligence Platform",
      },
    ],
  },
  alternates: {
    canonical: `${BASE}/platform`,
  },
};

// The stats endpoint is cached ten minutes server-side; match it here.
export const revalidate = 600;

const breadcrumbJsonLd = {
  "@context": "https://schema.org",
  "@type": "BreadcrumbList",
  itemListElement: [
    { "@type": "ListItem", position: 1, name: "Home", item: BASE },
    {
      "@type": "ListItem",
      position: 2,
      name: "Platform Map",
      item: `${BASE}/platform`,
    },
  ],
};

/**
 * The shareable home of the platform map — the landing spot for "what is
 * this site?" referrals. The map itself is the same component the homepage
 * renders; this page adds the explanation of the database that powers it,
 * with live figures rather than adjectives, and a panel that runs the
 * assistant on three preset questions.
 */
/** "Today, 9:47 AM ET" -> "today, 9:47 AM ET" for mid-sentence use. */
const lcFirst = (t: string) => (t ? t.charAt(0).toLowerCase() + t.slice(1) : t);

export default async function PlatformPage() {
  const s = await fetchPlatformStats();

  const steps = [
    {
      n: "1",
      title: "Every morning, the crawl",
      body: `At 7 AM ET the software visits every company's website and files each new press release. Industry media is read three times a day, metal prices twice, and share prices at every close. ${fmtCount(s.news_releases)} releases so far${s.last_release_added ? `; the latest was filed ${lcFirst(fmtRefresh(s.last_release_added))}` : ""}.`,
    },
    {
      n: "2",
      title: "Then, the reading",
      body: `Each release is fetched in full, split into passages and indexed for meaning, not just keywords: ${fmtCount(s.searchable_passages)} passages today. Technical reports get the same treatment, so a 400-page NI 43-101 is searchable down to the page. ${fmtCount(s.documents)} documents and ${fmtCount(s.resource_estimates)} resource estimates are on file.`,
    },
    {
      n: "3",
      title: "Then, the summaries",
      body: `Every release with a readable body gets a two- or three-sentence summary written by Claude, numbers kept exactly as stated: ${fmtCount(s.news_summaries)} so far; each morning's new releases are summarised the following morning, once their full text has been fetched overnight. They appear on the news pages and on every company profile.`,
    },
    {
      n: "4",
      title: "Then, the answers",
      body: `When you ask Socrates a question, he searches those passages, reads the best matches and answers from them, naming the companies, releases and reports it drew on. The investor tools compute from the same tables; the briefings and the weekly snapshot are compiled from them.`,
    },
  ];

  return (
    <div className="min-h-screen bg-slate-900">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />

      <SiteHeader />

      {/* Header */}
      <section className="py-12 px-4 sm:px-6 lg:px-8 bg-gradient-to-b from-[#0a0e1a] to-slate-900">
        <div className="max-w-3xl mx-auto text-center">
          <Badge variant="gold" className="mb-4">
            How it works
          </Badge>
          <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-5 tracking-tight italic">
            One library. Everything you need.
          </h1>
          <p className="text-lg text-slate-300 leading-relaxed">
            Everything on this platform draws from one private database of the
            junior mining sector, refreshed every morning. This is the whole
            product in one view — tap any feature to go straight to it.
          </p>
        </div>
      </section>

      <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 pb-14 flex flex-col gap-16">
        <PlatformMap stats={s} today={todayToronto()} />

        {/* ============ How the library works ============ */}
        {/* The id predates the 2026-11-03 rename; kept so inbound links hold. */}
        <section id="the-engine" className="scroll-mt-20">
          <div className="max-w-3xl mx-auto">
            <h2 className="text-3xl font-bold text-gold-400 mb-3">
              How the junior mining database works
            </h2>
            <p className="text-slate-300 leading-relaxed mb-8">
              A web search finds what companies chose to put on the front page.
              This library holds what {fmtCount(s.companies)} junior miners have
              published, going back years, read in full and kept current on a
              schedule you can check. The figures below are live counts from the
              database, not copy.
            </p>
          </div>

          <ol className="grid grid-cols-1 gap-4 md:grid-cols-2">
            {steps.map((st) => (
              <li
                key={st.n}
                className="rounded-2xl border border-slate-700 bg-slate-800/40 p-5"
              >
                <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
                  Step {st.n}
                </p>
                <h3 className="mt-1 text-lg font-semibold text-slate-100">
                  {st.title}
                </h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-300">
                  {st.body}
                </p>
              </li>
            ))}
          </ol>

          <p className="mt-6 max-w-3xl mx-auto text-sm leading-relaxed text-slate-400">
            Why the schedule matters: a press release announced at 9 AM is in
            the library by the next morning&rsquo;s crawl, summarised the
            morning after, and searchable through Ask Socrates from then on. The
            library follows that daily schedule, and the stamps on the Socrates
            card above show when the latest release was filed and the latest
            close recorded.
          </p>
        </section>

        {/* ============ Ask it ============ */}
        {/* data-editor-launcher-avoid here and on "Where to start": the
            Message the Editor launcher hides rather than sit on the
            composer's send button or, at the end of the page, the last row
            of links. */}
        <section
          id="ask"
          data-editor-launcher-avoid
          className="scroll-mt-20 max-w-3xl mx-auto w-full"
        >
          <AskSocratesPanel />
        </section>

        {/* ============ Where to start ============ */}
        <section id="start" data-editor-launcher-avoid className="scroll-mt-20">
          <h2 className="text-3xl font-bold text-gold-400 mb-6 text-center">
            Where to start
          </h2>
          <div className="flex flex-wrap justify-center gap-3">
            {[
              { href: "/companies", label: "Browse the companies" },
              { href: "/news", label: "This week's press releases" },
              { href: "/open-financings", label: "See Open Financings" },
              { href: "/insiders", label: "Who is buying their own stock" },
              { href: "/investor-tools", label: "Try the investor tools" },
              { href: "/guides", label: "New to mining? Start here" },
            ].map((l) => (
              <Link
                key={l.href}
                href={l.href}
                className="px-4 py-2.5 min-h-11 inline-flex items-center rounded-lg border border-gold-500/30 text-gold-300 hover:bg-gold-500/10 transition-colors text-sm"
              >
                {l.label} →
              </Link>
            ))}
          </div>
        </section>
      </div>

      {/* The map's "Message the Editor" card opens this. */}
      <AskEditorMount />
    </div>
  );
}

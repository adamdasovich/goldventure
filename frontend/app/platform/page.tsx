import { Metadata } from "next";
import Link from "next/link";
import { Badge } from "@/components/ui/Badge";
import SiteHeader from "@/components/SiteHeader";
import PlatformMap from "@/components/PlatformMap";

const BASE = "https://juniorminingintelligence.com";

export const metadata: Metadata = {
  title: "Platform Map - Junior Mining Intelligence",
  description:
    "Everything Junior Mining Intelligence does, in one view: a proprietary database fed daily by crawlers, an AI mining assistant, live financing tracking, investor tools, briefings, events, forums and a property marketplace.",
  openGraph: {
    title: "Platform Map - Junior Mining Intelligence",
    description:
      "One engine, everything you need: how the proprietary database powers the AI assistant, financing tracker, investor tools and the rest of the platform.",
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
 * renders; this page adds the plain-language explanation of the database
 * that powers it.
 */
export default function PlatformPage() {
  return (
    <div className="min-h-screen bg-slate-900">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(breadcrumbJsonLd) }}
      />

      <SiteHeader />

      {/* Header */}
      <section className="py-12 px-4 sm:px-6 lg:px-8 bg-gradient-to-b from-[#0a0e1a] to-slate-900">
        <div className="max-w-3xl mx-auto text-center">
          <Badge variant="gold" className="mb-4">
            How it works
          </Badge>
          <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-5 tracking-tight italic">
            One engine. Everything you need.
          </h1>
          <p className="text-lg text-slate-300 leading-relaxed">
            Everything on this platform draws from one continuously growing
            database of the junior mining sector. This is the whole product in
            one view — tap any feature to see what it does and jump straight to
            it.
          </p>
        </div>
      </section>

      <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 pb-14 flex flex-col gap-16">
        <PlatformMap />

        {/* ============ The database, in plain language ============ */}
        <section id="the-engine" className="scroll-mt-20 max-w-3xl mx-auto">
          <h2 className="text-3xl font-bold text-gold-400 mb-4">
            What powers it
          </h2>
          <p className="text-slate-300 leading-relaxed mb-4">
            <strong className="text-slate-100">
              Think of the Intelligence Engine as a research team that never
              sleeps.
            </strong>{" "}
            Every day, our software reads what the junior mining world publishes
            — every press release, every financing announcement, financial
            statements, technical reports, daily share prices, metal prices and
            industry news — and files it all into one organized, searchable
            library.
          </p>
          <p className="text-slate-300 leading-relaxed mb-4">
            Even 400-page technical reports get read cover to cover by AI, so
            when you ask a question, the platform finds the exact page — in
            seconds, not hours.
          </p>
          <p className="text-slate-300 leading-relaxed">
            The library grows every single day, and it is why the answers you
            get here can&apos;t be found with a web search. The assistant
            answers from it, the investor tools compute from it, the briefings
            and weekly snapshot are compiled from it, and the financing tracker
            watches it in real time.
          </p>
        </section>

        {/* ============ Where to start ============ */}
        <section id="start" className="scroll-mt-20">
          <h2 className="text-3xl font-bold text-gold-400 mb-6 text-center">
            Where to start
          </h2>
          <div className="flex flex-wrap justify-center gap-3">
            {[
              { href: "/companies", label: "Browse the companies" },
              { href: "/open-financings", label: "See open financings" },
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
    </div>
  );
}

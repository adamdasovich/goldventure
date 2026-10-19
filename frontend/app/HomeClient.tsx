"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import AskEditorWidget from "@/components/AskEditorWidget";
import SocratesMascot from "@/components/socrates/SocratesMascot";
import CoreShackTeaser from "@/components/core-shack/CoreShackTeaser";
import type { CoreShackCard as CoreShackCardData } from "@/lib/coreShack";
import NewsArticles from "@/components/NewsArticles";
import LogoMono from "@/components/LogoMono";
import SiteHeader, { PRIMARY_NAV, TOOLS_MENU } from "@/components/SiteHeader";
import HeroCards from "@/components/HeroCards";
import SectionHeading from "@/components/SectionHeading";
import { FreeAccountCTA } from "@/components/FreeAccountCTA";
import { LoginModal, RegisterModal } from "@/components/auth";
import { useAuth } from "@/contexts/AuthContext";
import IndexTicker from "@/components/indexes/IndexTicker";
import PlatformMap from "@/components/PlatformMap";
import { BETA_FREE_ACCESS } from "@/lib/beta";
import type { PlatformStats } from "@/lib/platformStats";

interface HomeClientProps {
  initialArticles?: any[];
  initialArticlesTotal?: number;
  /** Live counts for the platform map's engine card (server-fetched). */
  stats?: PlatformStats;
  /** Today's Core Shack feature (server-fetched), null when the shack is empty. */
  coreShack?: CoreShackCardData | null;
}

export default function HomeClient({
  initialArticles,
  initialArticlesTotal,
  stats,
  coreShack,
}: HomeClientProps) {
  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);
  const { user, isLoading: authLoading } = useAuth();
  /* Arriving with a section hash from another page (the Live Now and Media
     nav items, the platform map, /news): the browser scrolls to the section
     on commit, then HeroCards finishes its fetch and inserts ~800px, leaving
     the visitor mid-page; and #happening-now IS HeroCards, which does not
     exist until that fetch returns. Re-align on each growth until the
     visitor scrolls themselves or the page has had 5 s to settle. */
  useEffect(() => {
    const id = window.location.hash.slice(1);
    if (!id) return;
    // Where the last re-alignment left the page. A scroll that moves away
    // from it is the visitor's (a scrollbar drag, a window resize) and
    // ends the re-alignment; wheel, touch and keys end it before they
    // move anything.
    let placed: number | null = null;
    const observer = new ResizeObserver(() => {
      const target = document.getElementById(id);
      if (!target) return;
      target.scrollIntoView({ block: "start" });
      placed = window.scrollY;
    });
    const onScroll = () => {
      if (placed !== null && Math.abs(window.scrollY - placed) > 2) stop();
    };
    const stop = () => {
      observer.disconnect();
      window.clearTimeout(timer);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("wheel", stop);
      window.removeEventListener("touchstart", stop);
      window.removeEventListener("keydown", stop);
    };
    const timer = window.setTimeout(stop, 5000);
    observer.observe(document.body);
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("wheel", stop, { passive: true });
    window.addEventListener("touchstart", stop, { passive: true });
    window.addEventListener("keydown", stop);
    return stop;
  }, []);

  /* "Live Now" and "Media" are this page's own sections, so the nav items
     scroll to them rather than routing. The hash href is the no-JS fallback,
     and what a click falls back to while the section has not rendered yet. */
  const navLinks = PRIMARY_NAV.map((link) => {
    const id = link.href.split("#")[1];
    if (!id) return link;
    return {
      ...link,
      onClick: (e: React.MouseEvent<HTMLAnchorElement>) => {
        const target = document.getElementById(id);
        if (!target) return;
        e.preventDefault();
        // After the mobile panel closes: its body overflow lock lifts on
        // the next render, and a scroll issued under the lock is dropped.
        requestAnimationFrame(() => {
          target.scrollIntoView({ behavior: "smooth", block: "start" });
        });
      },
    };
  });

  return (
    <div className="min-h-screen">
      {/* ════════ Navigation ════════ */}
      <SiteHeader
        links={navLinks}
        onLoginClick={() => setShowLogin(true)}
        onRegisterClick={() => setShowRegister(true)}
      />

      {/* Auth Modals */}
      {showLogin && (
        <LoginModal
          onClose={() => setShowLogin(false)}
          onSwitchToRegister={() => {
            setShowLogin(false);
            setShowRegister(true);
          }}
        />
      )}
      {showRegister && (
        <RegisterModal
          onClose={() => setShowRegister(false)}
          onSwitchToLogin={() => {
            setShowRegister(false);
            setShowLogin(true);
          }}
        />
      )}

      {/* ════════ Indexes and metals ticker ════════ */}
      <div className="bg-slate-900/80 border-b border-slate-700/30 px-4 sm:px-6 lg:px-8">
        <div className="max-w-7xl mx-auto md:py-1.5">
          <IndexTicker />
          {/* 44px tall and 14px: the 11px / 21px link failed the mobile
              suite's WCAG 2.5.8 floor on 2026-10-17, and it was the only
              place the homepage explained the strip above it. The 44px rows
              are the band's only vertical padding on a phone; from md the
              floor comes off (the mobile suite's widest viewport is 667px)
              and the band is two text lines with 6px around them and 4px between. */}
          <div className="flex flex-wrap items-center justify-between gap-x-4 md:mt-1">
            <p className="text-sm text-slate-400">
              <span className="font-semibold text-gold-400">JMI</span> is the
              Junior Mining Intelligence Index: the price of Canada&apos;s
              listed juniors, 1,000 on March 2, 2026.
            </p>
            <Link
              href="/guides/junior-mining-index"
              className="inline-flex min-h-11 items-center gap-1 text-sm text-slate-300 transition-colors hover:text-gold-300 md:min-h-0"
            >
              What the JMI indexes measure
              <span aria-hidden="true">&rarr;</span>
            </Link>
          </div>
        </div>
      </div>

      {/* ════════ Hero Section ════════ */}
      {/* Four stacked decorative layers came off here — a grid overlay, a
          pulsing radial wash and a particle field. Depth now comes from
          spacing and scale, which is what the 2026 reference work does. */}
      <section className="relative pt-6 md:pt-8 pb-4 md:pb-6 px-4 sm:px-6 lg:px-8 overflow-hidden">
        <div className="absolute inset-0 bg-linear-to-b from-[#0a0e1a] via-slate-900 to-slate-900"></div>

        {/* One composition filling the zone between the ticker and the map
            frame: Socrates on the left, vertically centred against the whole
            text stack — badge, headline, CTA and the map section's heading —
            which shares one left edge. Stacks centred on mobile. */}
        <div className="relative max-w-4xl mx-auto flex flex-col items-center gap-6 text-center sm:flex-row sm:justify-center sm:gap-12 lg:gap-16 sm:text-left">
          {/* Left click: /ask-socrates. Right click (or a long press on a
              phone): the easter egg — he vibrates and farts. */}
          <SocratesMascot priority surface="home" />

          <div className="flex flex-col items-center sm:items-start">
            {BETA_FREE_ACCESS && (
              <div className="mb-4">
                <span className="inline-flex items-center gap-2 rounded-full border border-gold-500/40 bg-gold-500/10 px-4 py-1.5 text-xs font-bold uppercase tracking-widest text-gold-300">
                  <span
                    className="h-2 w-2 animate-pulse rounded-full bg-gold-400"
                    aria-hidden="true"
                  ></span>
                  Open Beta · 100% Free
                </span>
                <p className="mt-2 text-sm text-slate-400">
                  Every Prospector tool, unlocked while we build.
                </p>
              </div>
            )}
            <h1 className="font-display text-xl sm:text-2xl md:text-3xl font-semibold mb-4 text-gold-400 leading-tight text-balance italic tracking-tight">
              Junior mining research, in minutes
            </h1>
            <div className="flex flex-wrap items-center justify-center gap-2 sm:justify-start">
              <Link
                href="/ask-socrates"
                className="inline-flex min-h-11 items-center rounded-lg border border-gold-500/60 bg-gold-500/10 px-5 py-2.5 text-sm font-semibold text-gold-200 transition-colors hover:bg-gold-500/20"
              >
                Ask Socrates →
              </Link>
              <Link
                href="/news"
                className="inline-flex min-h-11 items-center rounded-lg border border-gold-500/30 px-5 py-2.5 text-sm font-semibold text-gold-300 transition-colors hover:bg-gold-500/10"
              >
                Recent Company News →
              </Link>
            </div>
          </div>
        </div>
      </section>

      {/* ════════ The Core Shack (paid featured company) ════════ */}
      {coreShack && (
        <section
          aria-label="The Core Shack"
          className="px-4 sm:px-6 lg:px-8 pb-2 md:pb-4"
        >
          <div className="max-w-5xl mx-auto">
            <CoreShackTeaser card={coreShack} />
          </div>
        </section>
      )}

      {/* ════════ The Platform Map ════════ */}
      {/* Replaced the tabbed feature directory 2026-09-06. Same slot, same
          job, one difference: the map leads with WHY the features exist — the
          database at the centre — instead of listing them flat. Every card
          links straight to its page. */}
      <section
        id="features"
        className="pt-4 md:pt-6 pb-10 md:pb-14 px-4 sm:px-6 lg:px-8 scroll-mt-24"
      >
        <div className="max-w-5xl mx-auto">
          <PlatformMap stats={stats} />
          <div className="mt-6 flex justify-center">
            <Link
              href="/platform"
              className="inline-flex min-h-11 items-center rounded-lg border border-gold-500/30 px-5 py-2.5 text-sm font-semibold text-gold-300 transition-colors hover:bg-gold-500/10"
            >
              Explore the full platform map →
            </Link>
          </div>
        </div>
      </section>

      {/* Section Divider */}
      <div className="section-divider"></div>

      {/* ════════ Live Platform Data (events / financings / property) ════════ */}
      <HeroCards
        onLoginClick={() => setShowLogin(true)}
        onRegisterClick={() => setShowRegister(true)}
      />

      {/* ════════ News Articles Section ════════ */}
      <section
        id="news-section"
        className="py-10 md:py-14 px-4 sm:px-6 lg:px-8 bg-gradient-slate scroll-mt-16 lg:scroll-mt-24"
      >
        <div className="max-w-4xl mx-auto">
          <SectionHeading
            eyebrow="Updated 3&times; daily"
            title="In the Media"
            description="Discoveries, market moves and industry developments across gold, silver, lithium, copper and critical minerals."
          />

          {/* The articles are already cards; wrapping them in a second bordered
              panel just added a frame around a frame. */}
          <NewsArticles
            initialLimit={5}
            showLoadMore={true}
            initialArticles={initialArticles?.slice(0, 5)}
            initialTotal={initialArticlesTotal}
          />
          {/* The feed above is outside coverage; the companies' own press
              releases have their own page. */}
          <p className="mt-6 text-center">
            <Link
              href="/news"
              className="text-gold-400 hover:text-gold-300 text-sm font-medium"
            >
              This week&rsquo;s company press releases &rarr;
            </Link>
          </p>
        </div>
      </section>

      {/* Section Divider */}
      <div className="section-divider"></div>

      {/* ════════ Sign-up CTA ════════ */}
      {/* The banner /companies uses, rather than a section of its own with a
          heading, a paragraph and two large buttons. Logged-out only, and
          held back until auth has resolved so a signed-in user never sees it
          flash in and out. */}
      {!authLoading && !user && (
        <section className="py-10 md:py-14 px-4 sm:px-6 lg:px-8">
          <FreeAccountCTA
            variant="banner"
            className="max-w-3xl mx-auto"
            onRegister={() => setShowRegister(true)}
            onSignIn={() => setShowLogin(true)}
          />
        </section>
      )}

      {/* ════════ Footer ════════ */}
      <footer className="glass-nav py-12 px-4 sm:px-6 lg:px-8">
        <div className="max-w-7xl mx-auto">
          {/* Top: logo + nav + social */}
          <div className="flex flex-col md:flex-row items-center justify-between gap-8 mb-8">
            <div className="flex items-center">
              <LogoMono className="h-12 lg:h-16" />
            </div>

            <div className="flex flex-wrap gap-4 justify-center">
              {[...PRIMARY_NAV, ...TOOLS_MENU].map((link) => (
                <Link
                  key={link.href}
                  href={link.href}
                  className="inline-block py-3 -my-3 text-sm text-slate-400 hover:text-gold-400 transition-colors"
                >
                  {link.label}
                </Link>
              ))}
              {!BETA_FREE_ACCESS && (
                <Link
                  href="/pricing"
                  className="inline-block py-3 -my-3 text-sm text-slate-400 hover:text-gold-400 transition-colors"
                >
                  Pricing
                </Link>
              )}
            </div>

            {/* Social */}
            <div className="flex space-x-4">
              <a
                href="https://www.linkedin.com/company/juniorminingintelligence"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center justify-center min-h-11 min-w-11 rounded-lg text-slate-400 hover:text-gold-400 hover:bg-slate-800/50 transition-colors"
                aria-label="LinkedIn"
              >
                <svg
                  className="w-5 h-5"
                  fill="currentColor"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path d="M20.447 20.452h-3.554v-5.569c0-1.328-.027-3.037-1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.351V9h3.414v1.561h.046c.477-.9 1.637-1.85 3.37-1.85 3.601 0 4.267 2.37 4.267 5.455v6.286zM5.337 7.433c-1.144 0-2.063-.926-2.063-2.065 0-1.138.92-2.063 2.063-2.063 1.14 0 2.064.925 2.064 2.063 0 1.139-.925 2.065-2.064 2.065zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H1.771C.792 0 0 .774 0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C23.2 24 24 23.227 24 22.271V1.729C24 .774 23.2 0 22.222 0h.003z" />
                </svg>
              </a>
              <a
                href="https://twitter.com/JuniorMini82636"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center justify-center min-h-11 min-w-11 rounded-lg text-slate-400 hover:text-gold-400 hover:bg-slate-800/50 transition-colors"
                aria-label="X (Twitter)"
              >
                <svg
                  className="w-5 h-5"
                  fill="currentColor"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
                </svg>
              </a>
              <a
                href="https://www.facebook.com/profile.php?id=61586276247045"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center justify-center min-h-11 min-w-11 rounded-lg text-slate-400 hover:text-gold-400 hover:bg-slate-800/50 transition-colors"
                aria-label="Facebook"
              >
                <svg
                  className="w-5 h-5"
                  fill="currentColor"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path
                    fillRule="evenodd"
                    d="M22 12c0-5.523-4.477-10-10-10S2 6.477 2 12c0 4.991 3.657 9.128 8.438 9.878v-6.987h-2.54V12h2.54V9.797c0-2.506 1.492-3.89 3.777-3.89 1.094 0 2.238.195 2.238.195v2.46h-1.26c-1.243 0-1.63.771-1.63 1.562V12h2.773l-.443 2.89h-2.33v6.988C18.343 21.128 22 16.991 22 12z"
                    clipRule="evenodd"
                  />
                </svg>
              </a>
            </div>
          </div>

          <div className="section-divider mb-6"></div>

          <div className="flex flex-col sm:flex-row items-center justify-between gap-4">
            <p className="text-sm text-slate-500">
              &copy; {new Date().getFullYear()} Junior Mining Intelligence. All
              rights reserved.
            </p>
            <div className="flex gap-4 text-sm text-slate-500">
              <Link
                href="/about"
                className="inline-block py-3 -my-3 hover:text-gold-400 transition-colors"
              >
                About
              </Link>
              <Link
                href="/privacy"
                className="inline-block py-3 -my-3 hover:text-gold-400 transition-colors"
              >
                Privacy
              </Link>
              <Link
                href="/glossary"
                className="inline-block py-3 -my-3 hover:text-gold-400 transition-colors"
              >
                Glossary
              </Link>
              <Link
                href="/guides"
                className="inline-block py-3 -my-3 hover:text-gold-400 transition-colors"
              >
                Guides
              </Link>
            </div>
          </div>
        </div>
      </footer>

      {/* Live line to a human, distinct from the AI assistant in the hero.
          Floats bottom-right; the homepage has no other fixed UI there. */}
      <AskEditorWidget onSignInClick={() => setShowLogin(true)} />
    </div>
  );
}

"use client";

import {
  useMemo,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from "react";
import { matchPublishedAnswers } from "@/lib/experiments";
import Link from "next/link";
import AskEditorWidget from "@/components/AskEditorWidget";
import SocratesMascot from "@/components/socrates/SocratesMascot";
import CoreShackTeaser from "@/components/core-shack/CoreShackTeaser";
import type { CoreShackCard as CoreShackCardData } from "@/lib/coreShack";
import NewsArticles from "@/components/NewsArticles";
import LogoMono from "@/components/LogoMono";
import SiteHeader, {
  ABOUT_HREF,
  PRIMARY_NAV,
  TOOLS_MENU,
} from "@/components/SiteHeader";
import HeroCards, { type HeroData } from "@/components/HeroCards";
import SectionHeading from "@/components/SectionHeading";
import { FreeAccountCTA } from "@/components/FreeAccountCTA";
import { LoginModal, RegisterModal } from "@/components/auth";
import { useAuth } from "@/contexts/AuthContext";
import IndexTicker from "@/components/indexes/IndexTicker";
import IndexContextCard from "@/components/indexes/IndexContextCard";
import MemberBriefingLine from "@/components/home/MemberBriefingLine";
import PlatformMap from "@/components/PlatformMap";
import { BETA_FREE_ACCESS } from "@/lib/beta";
import { useBetaBannerShowing } from "@/lib/betaBanner";
import type { PlatformStats } from "@/lib/platformStats";
import { CHIP_SHAPE } from "@/components/socrates/AskSocratesLink";
import HeroAskBox, {
  HeroExamplePicker,
  type HeroAskBoxHandle,
} from "@/components/socrates/HeroAskBox";
import { ASK_SOCRATES_PATH, SOCRATES_ANSWERS_PATH } from "@/lib/socrates";
import { trackHeroClick, trackMapClick } from "@/lib/analytics";

interface HomeClientProps {
  initialArticles?: ComponentProps<typeof NewsArticles>["initialArticles"];
  initialArticlesTotal?: number;
  /** Live counts for the platform map's Socrates card (server-fetched). */
  stats?: PlatformStats;
  /** Today's Core Shack feature (server-fetched), null when the shack is empty. */
  coreShack?: CoreShackCardData | null;
  /** The Live Now section's data (server-fetched); HeroCards fetches it
   *  itself when absent. */
  hero?: HeroData;
  /** Toronto's date (server), for the platform map's "New" labels. */
  today?: string;
  /** Socrates questions a day a new account gets, from the offer payload
   *  (server-fetched): the line under the hero's question box. */
  signupChatLimit?: number;
  /** The server-rendered link block (components/home/HomeBrowseLinks),
   *  drawn after the news. */
  browse?: ReactNode;
  /** Published answers (slug and first question, newest first), for the
   *  hero's A/B arm B′ (lib/experiments.ts, home1). */
  publishedAnswers?: { slug: string; question?: string }[];
}

/* The hero's example questions: answerable from data the library always
   has (insider filings, the month's placements, the JMI Gold index), so
   they do not go stale. Since 2026-12-01 they are one dropdown
   (HeroExamplePicker) at every width, where they had been a row of chips:
   a member's pick fills the hero's own box, to read and send. Two consts
   because tools/socrates-presets.mjs names their places by them
   (home.hero.N, home.menu.N). */
const HERO_QUESTIONS = [
  {
    label: "Who is buying their own stock?",
    question:
      "Which companies had the most net insider buying in the last 90 days?",
  },
  {
    label: "Private placements, past 7 days",
    question:
      "What private placements were announced in the past 7 days, and at what price per share?",
  },
  {
    label: "How are gold juniors doing?",
    question:
      "How is the JMI Gold index doing this month, and which members moved it?",
  },
];

/* The dropdown has room for more than the three chips had: these follow
   them there. Each is a wording that had already passed the preset check
   (the prospector's "Best recent drill results": 20.7 s, 8 sources, no web
   search on 2026-11-27); a new one goes through `npm run presets` and
   `check_socrates_presets --new --ask` first. A plain literal:
   tools/socrates-presets.mjs reads it. */
const HERO_MENU_EXTRA = [
  {
    label: "Best recent drill results",
    question:
      "What were the most notable drill results announced by junior miners in the last 30 days?",
  },
];

const HERO_MENU = [...HERO_QUESTIONS, ...HERO_MENU_EXTRA];

/* The open-beta badge and its line. From sm it heads the text column, as it
   always has; below sm it stands to the right of Socrates with the headline
   under it (2026-12-01), where the three had been stacked under him. The
   phone's pill is tracked tighter so it fits beside him on a 320px
   screen. The pill stands down while the site's beta banner shows: one
   beta message at a time, the banner until dismissed, then the pill (the
   owner, 2026-12-11; lib/betaBanner.ts). Its line stays. */
function BetaNote({ phone = false }: { phone?: boolean }) {
  const bannerShowing = useBetaBannerShowing();
  return (
    <div className={phone ? "mb-2 sm:hidden" : "mb-4 max-sm:hidden"}>
      {!bannerShowing && (
        <span
          className={
            phone
              ? "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border border-gold-500/40 bg-gold-500/10 px-3 py-1 text-xs font-bold uppercase tracking-wide text-gold-300"
              : "inline-flex items-center gap-2 rounded-full border border-gold-500/40 bg-gold-500/10 px-4 py-1.5 text-xs font-bold uppercase tracking-widest text-gold-300"
          }
        >
          <span
            className="h-2 w-2 animate-pulse rounded-full bg-gold-400"
            aria-hidden="true"
          ></span>
          Open Beta · 100% Free
        </span>
      )}
      <p
        data-testid="beta-note-line"
        className={
          bannerShowing
            ? phone
              ? "text-sm leading-snug text-slate-400"
              : "text-sm text-slate-400"
            : phone
              ? "mt-1.5 text-sm leading-snug text-slate-400"
              : "mt-2 text-sm text-slate-400"
        }
      >
        {/* On a phone the line breaks where it is told to (see the hero's
            grid), on one line from 480px. */}
        Every Prospector tool, {phone && <br className="min-[480px]:hidden" />}
        unlocked while we build.
      </p>
    </div>
  );
}

/* The hero's news link (2026-12-01): a filled gold pill, the key action now
   that the gold Ask button is gone. Below sm first, at every width later
   that day (the owner); until then it had the chips' slate outline. Slate
   950 on gold 500 is 8.6:1, on gold 400 (hover) 12.1:1, on gold 600
   (pressed) 6.2:1. */
const NEWS_PILL =
  "border-gold-400 bg-gold-500 font-semibold text-slate-950 shadow-md shadow-gold-500/25 hover:bg-gold-400 active:bg-gold-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold-200";

export default function HomeClient({
  initialArticles,
  initialArticlesTotal,
  stats,
  coreShack,
  hero,
  today,
  signupChatLimit = 3,
  browse,
  publishedAnswers = [],
}: HomeClientProps) {
  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);
  const { user, isLoading: authLoading } = useAuth();
  // The dropdown's questions that have a published answer (home1, B′).
  const heroAnswers = useMemo(
    () =>
      matchPublishedAnswers(
        HERO_MENU.map((q) => q.question),
        publishedAnswers,
      ),
    [publishedAnswers],
  );
  // The hero's box, for the phone's example picker to fill.
  const heroBox = useRef<HeroAskBoxHandle>(null);
  // The live count floored to the nearest 50, so the hero's sentence reads
  // "400+" at 415 companies and never names more than the database holds.
  const companyFloor = Math.floor((stats?.companies ?? 400) / 50) * 50;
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
              suite's 44px touch-target goal (WCAG 2.5.5; 2.5.8 is the 24px
              floor) on 2026-10-17. The sentence beside it shows from md
              only (hidden on phones since 2026-11-14, where the link is the
              one thing that explains the strip above it). The link's 44px
              row is the band's only vertical padding on a phone; from md the
              44px goal comes off (it is phone-only by design) but the link
              keeps the 24px floor the suite checks at every width, 820px
              tablets included (20px failed there on 2026-11-04).
              Below sm (2026-12-01, the owner wanted the height back) the
              words sit at the top of the 44px target and its lower 12px hang
              into the hero's empty top padding, over it (z-10): the row is
              32px. Not upward: the ticker's own links are 44px targets, and
              the suite fails two targets that overlap. */}
          <div className="flex flex-wrap items-center justify-between gap-x-4 md:mt-1">
            <p className="hidden text-sm text-slate-400 md:block">
              <span className="font-semibold text-gold-400">JMI</span> is the
              Junior Mining Index: the price of Canada&apos;s listed juniors,
              1,000 on March 2, 2026.
            </p>
            <Link
              href="/guides/junior-mining-index"
              className="inline-flex min-h-11 items-center gap-1 text-sm text-slate-300 transition-colors hover:text-gold-300 md:min-h-6 max-sm:relative max-sm:z-10 max-sm:-mb-3 max-sm:items-start max-sm:pt-1"
            >
              What the JMI indexes measure
              <span aria-hidden="true">&rarr;</span>
            </Link>
          </div>
        </div>
      </div>

      {/* Members only (2026-12-02): what is new at their companies, or the
          metal picker when they watch none. Nothing renders for a visitor,
          so the hero below keeps its measured layout. */}
      <MemberBriefingLine />

      {/* Hero, Core Shack and platform map: the gaps between them are this
          wrapper's, not three sibling paddings that each moved the next gap
          (16px, 24px from md; 4px more under the Core Shack card from md;
          8px below sm since 2026-12-01). */}
      <div className="flex flex-col gap-2 sm:gap-4 md:gap-6">
        {/* ════════ Hero Section ════════ */}
        {/* Four stacked decorative layers came off here — a grid overlay, a
          pulsing radial wash and a particle field. Depth now comes from
          spacing and scale, which is what the 2026 reference work does. */}
        <section className="relative pt-4 sm:pt-6 md:pt-8 px-4 sm:px-6 lg:px-8 overflow-hidden">
          <div className="absolute inset-0 bg-linear-to-b from-[#0a0e1a] via-slate-900 to-slate-900"></div>

          {/* One composition filling the zone between the ticker and the map
            frame: Socrates on the left, vertically centred against the whole
            text stack — badge, headline, question chips and the latest
            answer — which shares one left edge.
            Below sm (2026-12-01) a grid: Socrates, smaller, in a fixed
            column at the foot of the first row, the beta badge and the
            headline beside him, and the rest centred across the full width
            under them. The pair is centred on the page as one: an empty
            flexible column either side splits what the pair leaves. For that
            the text's column must be as wide as its longest line, and a
            column of wrapped text is as wide as the room it has, its lines
            ending short of it (at 440px the pair sat 17px from the left
            edge and 40px from the right: the owner, 2026-12-01). So below
            480px the badge's line and the headline break where they are told
            to and do not wrap (max-sm:whitespace-nowrap), and the column is
            their longest line; from 480px each is one line. Socrates is no
            longer 8px into the gutter, which put the pair off centre too.
            The three wrappers between here and the paragraph are
            display: contents from sm, so the row there is the one it always
            was. No column is sized by the spanning row: a long unbroken
            child (the "Read an answer" link was one, until 2026-12-01)
            cannot widen a track. */}
          <div className="relative max-w-4xl mx-auto grid grid-cols-[minmax(0,1fr)_5rem_minmax(0,max-content)_minmax(0,1fr)] min-[360px]:grid-cols-[minmax(0,1fr)_6rem_minmax(0,max-content)_minmax(0,1fr)] items-center gap-y-4 text-center sm:flex sm:flex-row sm:justify-center sm:gap-12 lg:gap-16 sm:text-left">
            {/* Below sm: level with the headline's last line. flex, so the
              inline-block link sits with no line gap under it. */}
            <div className="col-start-2 row-start-1 flex self-end sm:contents">
              {/* Left click: /ask-socrates with an empty box whose grey hint
                suggests the capabilities question (nothing is typed for the
                visitor). Right click (or a long press on a phone): the easter
                egg — he vibrates and farts. */}
              <SocratesMascot
                priority
                surface="home"
                capabilitiesHint
                className="w-20 min-[360px]:w-24 sm:w-40 lg:w-48"
              />
            </div>

            {/* max-w-full and min-w-0: without them this column is as wide as
              its widest unbreakable child, which was the "Read an answer" link
              until 2026-12-01 (a label that does not shrink plus the whole
              title). With a
              54-character title on 2026-11-26 the column was 434px in a 358px
              container: the chips and that link ran 22px past each edge of a
              390px phone (57px at 320px), cut off by the section's
              overflow-hidden, and nothing measured it. Below sm the column
              is display: contents and its two parts are grid cells. */}
            <div className="contents sm:flex sm:min-w-0 sm:max-w-full sm:flex-col sm:items-start">
              {/* Below sm: the cell beside Socrates; its left padding is the
                gap between them (no column gap: the empty side columns would
                take it on a narrow phone). 16px under 360px, where 20px put
                the headline on three lines. */}
              <div className="col-start-3 row-start-1 min-w-0 pl-4 min-[360px]:pl-5 text-left max-sm:whitespace-nowrap sm:contents">
                {BETA_FREE_ACCESS && <BetaNote phone />}
                {BETA_FREE_ACCESS && <BetaNote />}
                {/* 19px under 360px: at 20px "research, in minutes" is
                    about 198px and a 320px screen leaves the column 192px,
                    and text-balance (text-wrap: balance) wraps it whatever
                    the cell's nowrap says: three lines, the pair 25px
                    taller. */}
                <h1 className="font-display text-[19px] min-[360px]:text-xl sm:text-2xl md:text-3xl font-semibold sm:mb-4 text-gold-400 leading-tight text-balance italic tracking-tight">
                  Junior mining <br className="min-[480px]:hidden" />
                  research, in minutes
                </h1>
              </div>
              {/* Below sm: the rest, centred across the full width. */}
              <div className="col-span-full flex min-w-0 max-w-full flex-col items-center sm:contents">
                {/* Who Socrates is, said where a visitor first meets his name:
                until 2026-11-26 the hero named him and never said what he
                was. */}
                <p className="mb-4 max-w-xl text-sm leading-relaxed text-slate-300 sm:text-base">
                  Ask Socrates, the site&apos;s research assistant, about any of{" "}
                  {companyFloor}+ TSX, TSXV and CSE juniors. He reads the
                  releases, filings and insider reports, and shows his sources.
                </p>
                {/* The box to type a question in (2026-11-26), where the gold
                "See what Socrates can do!" pill stood from 2026-11-09: see
                HeroAskBox for why. Under it: the example questions in one
                dropdown and the news link. The "Read an answer: <the newest
                published answer>" link under them came off on 2026-12-01 (the
                owner); "Read published answers" stays under the map. */}
                <HeroAskBox ref={heroBox} dailyLimit={signupChatLimit} />
                <div className="flex flex-wrap items-center justify-center gap-2 sm:justify-start">
                  <HeroExamplePicker
                    examples={HERO_MENU}
                    onFill={(q) => heroBox.current?.fill(q)}
                    answers={heroAnswers}
                  />
                  <Link
                    href="/news"
                    onClick={() => trackHeroClick("news")}
                    className={`${CHIP_SHAPE} ${NEWS_PILL}`}
                  >
                    Recent Company News
                    <span aria-hidden="true">&rarr;</span>
                  </Link>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* ════════ The Core Shack (paid featured company) ════════ */}
        {coreShack && (
          <section
            aria-label="The Core Shack"
            className="px-4 sm:px-6 lg:px-8 md:mb-1"
          >
            <div className="max-w-5xl mx-auto">
              <CoreShackTeaser card={coreShack} />
            </div>
          </section>
        )}

        {/* ════════ The Platform Map ════════ */}
        {/* Replaced the tabbed feature directory 2026-09-06. Same slot, same
          job, one difference: the map leads with WHY the features exist — the
          library at the top, through Socrates's card since 2026-11-03 —
          instead of listing them flat. Every card links straight to its
          page. Here the Socrates card is off since 2026-11-09 (the hero's
          button does its job); /platform keeps it. */}
        <section
          id="features"
          className="pb-10 md:pb-14 px-4 sm:px-6 lg:px-8 scroll-mt-24"
        >
          <div className="max-w-5xl mx-auto">
            <PlatformMap stats={stats} today={today} socratesCard={false} />
            <div className="mt-6 flex flex-col items-center gap-1">
              <Link
                href="/platform"
                className="inline-flex min-h-11 items-center rounded-lg border border-gold-500/30 px-5 py-2.5 text-sm font-semibold text-gold-300 transition-colors hover:bg-gold-500/10"
              >
                Explore the full platform map →
              </Link>
              {/* From the map's Socrates card, which the homepage no longer
                shows; same analytics key. */}
              <Link
                href={SOCRATES_ANSWERS_PATH}
                onClick={() => trackMapClick("socrates_answers")}
                className="inline-flex min-h-11 items-center text-sm font-medium text-gold-400 transition-colors hover:text-gold-300"
              >
                Read published answers &rarr;
              </Link>
            </div>
          </div>
        </section>

        {/* ════════ The Junior Mining Index, with its chart ════════ */}
        {/* 2026-12-04, the owner: the chart wherever it helps a reader. The
          strip at the top of the page gives five levels and no shape; this
          is the master index's table row and its past year, below the map
          so the hero's measured heights are untouched. The card draws
          nothing until its numbers arrive (GA4 placement "home"). */}
        <section className="pb-10 md:pb-14 px-4 sm:px-6 lg:px-8">
          <div className="max-w-4xl mx-auto">
            <IndexContextCard
              codes={["jmi"]}
              placement="home"
              heading="How the junior sector is doing"
            />
          </div>
        </section>
      </div>

      {/* Section Divider */}
      <div className="section-divider"></div>

      {/* ════════ Live Platform Data (events / financings / property) ════════ */}
      <HeroCards
        initialData={hero}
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

      {/* ════════ Browse: companies by metal, news, guides ════════ */}
      {browse && (
        <>
          <div className="section-divider"></div>
          {browse}
        </>
      )}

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

            {/* gap-y-6: each link's tap box is 44px (py-3 around a 20px
                line, cancelled by -my-3), so wrapped rows 44px apart touch
                without overlapping; gap-4 left them 8px into each other. */}
            <div className="flex flex-wrap gap-x-4 gap-y-6 justify-center">
              {/* A plain link to the assistant's page: the header's "Ask
                  Socrates" is a button that opens the pop-up, so until
                  2026-11-27 (item 15 of the engagement plan) no page linked
                  /ask-socrates in a form a crawler follows. */}
              <Link
                href={ASK_SOCRATES_PATH}
                className="inline-block py-3 -my-3 text-sm text-slate-400 hover:text-gold-400 transition-colors"
              >
                Ask Socrates
              </Link>
              {/* About has its own link in the row below. */}
              {[...PRIMARY_NAV, ...TOOLS_MENU]
                .filter((link) => link.href !== ABOUT_HREF)
                .map((link) => (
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
            {/* The year is the reader's clock: an ISR page built on Dec 31
                hydrates on Jan 1 with another year. The server's text stays. */}
            <p className="text-sm text-slate-500" suppressHydrationWarning>
              &copy; {new Date().getFullYear()} Junior Mining Intelligence. All
              rights reserved.
            </p>
            <div className="flex flex-wrap justify-center gap-x-4 gap-y-6 text-sm text-slate-500">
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
                href="/terms"
                className="inline-block py-3 -my-3 hover:text-gold-400 transition-colors"
              >
                Terms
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
              <Link
                href="/advertise"
                className="inline-block py-3 -my-3 hover:text-gold-400 transition-colors"
              >
                Advertise
              </Link>
            </div>
          </div>
        </div>
      </footer>

      {/* Live line to a human, distinct from the AI assistant in the hero.
          Floats bottom-right and is always shown (the owner, 2026-12-11;
          see AskEditorWidget). */}
      <AskEditorWidget onSignInClick={() => setShowLogin(true)} />
    </div>
  );
}

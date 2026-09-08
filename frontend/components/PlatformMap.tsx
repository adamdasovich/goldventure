"use client";

import { useState } from "react";
import Link from "next/link";
import { useAssistant } from "@/contexts/AssistantContext";
import { useAuth } from "@/contexts/AuthContext";
import { LoginModal, RegisterModal } from "@/components/auth";
import { AVAILABLE_COUNT } from "@/app/investor-tools/tools";

/* ─── The Platform Map ───
   One diagram for the whole product: sources pour in at the top, the
   database sits at the centre as "The Intelligence Engine", and every
   user-facing feature hangs below it in five job-based clusters. The shape
   is the argument — everything on the site draws from the one library.

   Clicking a node explains it in the detail panel; the panel's links are the
   real routes, so the map doubles as navigation. Used on the homepage and on
   /platform. */

const SOURCES = [
  "press releases",
  "open & closed financings",
  "financial statements",
  "technical reports",
  "daily stock data",
  "metal prices",
  "industry media",
];

const CLUSTERS = [
  "Ask & Analyze",
  "Invest",
  "Stay Current",
  "Connect",
  "Learn",
] as const;

type Cluster = (typeof CLUSTERS)[number];

interface MapNode {
  key: string;
  cluster: Cluster;
  title: string;
  sub: string;
  flagship?: boolean;
  detail: string;
  /** Real destinations, rendered in the detail panel. */
  links: { href: string; label: string }[];
  /** Renders an "Ask the assistant" action instead of / alongside links. */
  assistant?: boolean;
}

const ENGINE = {
  key: "engine",
  title: "The Intelligence Engine",
  detail:
    "Think of it as a research team that never sleeps. Every day, our software reads what the junior mining world publishes — every press release, every financing announcement, financial statements, technical reports, daily share prices, metal prices and industry news — and files it all into one organized, searchable library. Even 400-page technical reports get read cover to cover by AI, so answers come back in seconds. Every feature below draws from this library.",
};

const NODES: MapNode[] = [
  {
    key: "chat",
    cluster: "Ask & Analyze",
    title: "Claude Mining Assistant",
    sub: "Ask anything, get sourced answers",
    flagship: true,
    detail:
      "An AI analyst wired directly into the Engine. Ask a question in plain English and it searches the database — including inside large technical reports and annual filings — and answers with sources.",
    links: [],
    assistant: true,
  },
  {
    key: "tools",
    cluster: "Ask & Analyze",
    title: "Investor Tools Suite",
    sub: `${AVAILABLE_COUNT} purpose-built screeners`,
    detail: `${AVAILABLE_COUNT} purpose-built tools — drill scanner, dilution tracker, warrant radar, peer comparison and more — each one a different lens on the same proprietary data.`,
    links: [{ href: "/investor-tools", label: "Open the tools" }],
  },
  {
    key: "csv",
    cluster: "Ask & Analyze",
    title: "Data Export",
    sub: "Your dataset, as CSV",
    detail:
      "Build a custom dataset from the Engine and download it as CSV for your own models and spreadsheets.",
    links: [{ href: "/companies", label: "Export from the company directory" }],
  },
  {
    key: "financings",
    cluster: "Invest",
    title: "Open Financing Tracker",
    sub: "Participate in live rounds",
    flagship: true,
    detail:
      "Live tracking of open junior mining financings with a step-by-step path to participate — access that used to be limited to insiders, opened to everyone.",
    links: [
      { href: "/open-financings", label: "See open financings" },
      { href: "/closed-financings", label: "Closed deals archive" },
    ],
  },
  {
    key: "exchange",
    cluster: "Invest",
    title: "Prospector's Exchange",
    sub: "Buy & sell mineral claims",
    detail:
      "A marketplace for mineral claims and exploration properties, with direct messaging to negotiate with owners.",
    links: [{ href: "/properties", label: "Browse listings" }],
  },
  {
    key: "briefing",
    cluster: "Stay Current",
    title: "Daily Briefing",
    sub: "Your companies, each morning",
    detail:
      "Follow the companies you care about; get one custom report each morning covering exactly what happened to them.",
    links: [{ href: "/daily-briefing", label: "Set up your briefing" }],
  },
  {
    key: "weekly",
    cluster: "Stay Current",
    title: "Weekly Snapshot",
    sub: "Fridays after close",
    detail:
      "A comprehensive digest of the week in junior mining, compiled from the Engine and delivered every Friday after market close. Opt-in.",
    links: [{ href: "/reports/weekly", label: "Read the latest snapshot" }],
  },
  {
    key: "events",
    cluster: "Connect",
    title: "Live Company Events",
    sub: "Management Q&A, archived",
    detail:
      "Live video presentations from company management with real-time Q&A. Every event is archived for on-demand viewing.",
    links: [{ href: "/#happening-now", label: "See what's live now" }],
  },
  {
    key: "forums",
    cluster: "Connect",
    title: "Company Forums",
    sub: "Talk directly to management",
    detail:
      "A real-time discussion board for each company where investors and management talk directly, with instant updates.",
    links: [{ href: "/companies", label: "Pick a company" }],
  },
  {
    key: "guide",
    cluster: "Learn",
    title: "Investment Guides",
    sub: "From first trade to NI 43-101",
    detail:
      "Plain-language guides — how financings work, how to read drill results and NI 43-101 reports. A course for new investors, a reference for veterans.",
    links: [
      { href: "/guides", label: "Open the guides" },
      { href: "/glossary", label: "Mining glossary" },
    ],
  },
];

export default function PlatformMap() {
  const [selected, setSelected] = useState<string>(ENGINE.key);
  const { open: openAssistant } = useAssistant();
  const { user } = useAuth();

  /* Signed-out visitors get the sign-in prompt on any card click instead of
     the detail panel. Self-managed modals, same pattern as SiteHeader, so
     the map behaves identically on the homepage and /platform. */
  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);

  const selectNode = (key: string) => {
    if (!user) {
      setShowLogin(true);
      return;
    }
    setSelected(key);
  };

  const active =
    selected === ENGINE.key
      ? {
          title: ENGINE.title,
          detail: ENGINE.detail,
          links: [],
          assistant: false,
        }
      : (() => {
          const n = NODES.find((x) => x.key === selected)!;
          return {
            title: n.title,
            detail: n.detail,
            links: n.links,
            assistant: n.assistant ?? false,
          };
        })();

  return (
    <>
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
      <div className="relative overflow-hidden rounded-2xl border border-slate-700/50 bg-[#0a1120] px-4 py-8 sm:px-7">
        {/* Faint gold wash behind the engine, echoing the hero's mascot glow. */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -top-1/3 left-1/2 h-2/3 w-[120%] -translate-x-1/2 bg-[radial-gradient(ellipse_at_center,rgba(212,161,42,0.10),transparent_65%)]"
        />

        {/* ── What flows in ── */}
        <p className="mb-3 text-center text-[11px] font-semibold uppercase tracking-[0.14em] text-slate-500">
          Collected continuously, every day
        </p>
        <ul
          aria-label="Data sources"
          className="relative flex flex-wrap justify-center gap-2"
        >
          {SOURCES.map((s) => (
            <li
              key={s}
              className="rounded-full border border-slate-700/60 bg-white/3 px-3 py-1 font-mono text-xs text-slate-400"
            >
              {s}
            </li>
          ))}
        </ul>

        <div
          aria-hidden="true"
          className="mx-auto my-3 h-8 w-px bg-linear-to-b from-slate-700 to-gold-500/70"
        />

        {/* ── The Engine ── */}
        <button
          type="button"
          onClick={() => selectNode(ENGINE.key)}
          aria-pressed={selected === ENGINE.key}
          className={`relative mx-auto block max-w-xl rounded-2xl border bg-linear-to-br from-gold-500/15 to-gold-500/5 px-6 py-5 text-center shadow-[0_4px_30px_rgba(212,161,42,0.18)] transition-all hover:-translate-y-px hover:shadow-[0_6px_40px_rgba(212,161,42,0.3)] ${
            selected === ENGINE.key ? "border-gold-400" : "border-gold-500/50"
          }`}
        >
          <span className="font-display text-lg font-bold tracking-tight text-gold-400 sm:text-xl">
            <span
              aria-hidden="true"
              className="mr-2 inline-block h-2 w-2 rounded-full bg-emerald-500 align-[1px] animate-pulse motion-reduce:animate-none"
            />
            The Intelligence Engine
          </span>
          <span className="mt-1.5 block text-sm text-slate-400">
            A research library that never sleeps — everything the junior mining
            world publishes, read, organized and made searchable for you.
          </span>
        </button>

        <div
          aria-hidden="true"
          className="mx-auto my-3 h-8 w-px bg-linear-to-b from-gold-500/70 to-slate-700"
        />

        {/* ── The features, grouped by what you want to do ── */}
        <div className="relative grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5 lg:gap-3.5">
          {CLUSTERS.map((cluster) => (
            <div key={cluster} className="flex flex-col gap-2">
              <p className="border-b border-slate-700/60 pb-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-slate-500">
                {cluster}
              </p>
              {NODES.filter((n) => n.cluster === cluster).map((n) => (
                <button
                  key={n.key}
                  type="button"
                  onClick={() => selectNode(n.key)}
                  aria-pressed={selected === n.key}
                  className={`rounded-xl border px-3 py-2.5 text-left text-sm font-medium text-slate-100 transition-all hover:-translate-y-px ${
                    selected === n.key
                      ? "border-gold-400"
                      : n.flagship
                        ? "border-gold-500/50"
                        : "border-slate-700/60"
                  } ${
                    n.flagship
                      ? "bg-gold-500/10 hover:bg-gold-500/15"
                      : "bg-white/5 hover:bg-white/9 hover:border-gold-500/40"
                  }`}
                >
                  {n.flagship && (
                    <span className="mb-0.5 block font-mono text-[10px] uppercase tracking-widest text-gold-400">
                      Flagship
                    </span>
                  )}
                  {n.title}
                  <span className="mt-0.5 block text-xs font-normal text-slate-500">
                    {n.sub}
                  </span>
                </button>
              ))}
            </div>
          ))}
        </div>

        {/* ── Detail panel ── */}
        <div
          aria-live="polite"
          className="mt-5 min-h-28 rounded-lg border border-slate-700/60 border-l-2 border-l-gold-500 bg-white/4 px-5 py-4"
        >
          <p className="font-display font-semibold text-slate-100">
            {active.title}
          </p>
          <p className="mt-1.5 text-sm text-slate-400">{active.detail}</p>
          <div className="mt-2.5 flex flex-wrap gap-x-5 gap-y-1">
            {active.assistant && (
              <button
                type="button"
                onClick={() => openAssistant()}
                className="inline-flex min-h-11 items-center text-sm text-gold-400 hover:underline"
              >
                Ask the assistant now →
              </button>
            )}
            {active.links.map((l) => (
              <Link
                key={l.href}
                href={l.href}
                className="inline-flex min-h-11 items-center text-sm text-gold-400 hover:underline"
              >
                {l.label} →
              </Link>
            ))}
          </div>
        </div>
      </div>
    </>
  );
}

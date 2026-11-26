"use client";

import { Fragment, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import LogoMono from "@/components/LogoMono";
import { Button, buttonClasses } from "@/components/ui/Button";
import { LoginModal, RegisterModal } from "@/components/auth";
import { useAuth } from "@/contexts/AuthContext";
import AskAssistantButton from "@/components/AskAssistantButton";
import { useAssistant } from "@/contexts/AssistantContext";
import { BETA_FREE_ACCESS } from "@/lib/beta";
import { apiFetch } from "@/lib/api";
import { trackToolsMenuClick } from "@/lib/analytics";
import dynamic from "next/dynamic";

/* The tool count and the question column read the investor-tools
   registry; loaded with the menu's first opening (ToolsMenuExtras), so the
   registry is not in every page's bundle. The fallbacks show meanwhile. */
const ToolCountDesc = dynamic(
  () => import("@/components/ToolsMenuExtras").then((m) => m.ToolCountDesc),
  { ssr: false, loading: () => <>Screeners &amp; analyzers</> },
);
const MenuQuestions = dynamic(
  () => import("@/components/ToolsMenuExtras").then((m) => m.MenuQuestions),
  { ssr: false, loading: () => null },
);

export interface NavLink {
  href: string;
  label: string;
  /** An in-page item (the homepage's "Live Now", "Media") scrolls instead of routing. */
  onClick?: (e: React.MouseEvent<HTMLAnchorElement>) => void;
}

/** The Tools menu's headings, in the order they render. */
export const TOOLS_GROUPS = [
  "Markets",
  "Financings",
  "Research",
  "Learn",
] as const;

export type ToolsGroup = (typeof TOOLS_GROUPS)[number];

export interface ToolsLink extends NavLink {
  desc: string;
  group: ToolsGroup;
}

/* Top-level nav is kept to four items. Secondary destinations live in the
   "Tools" dropdown so a first-time visitor isn't faced with 15 choices.
   This is the one nav for the whole site: the server-rendered guide, report
   and insider pages render it too, so every page offers the same places. */
export const PRIMARY_NAV: NavLink[] = [
  { href: "/companies", label: "Companies" },
  { href: "/news", label: "News" },
  { href: "/properties", label: "Prospectors EX" },
  // Two homepage sections: the live events / financings / property cards
  // and the "In the Media" feed. Elsewhere they route home and land on the
  // section; the homepage itself swaps in a smooth scroll.
  { href: "/#happening-now", label: "Live Now" },
  { href: "/#news-section", label: "Media" },
];

/* One flat list, because the homepage footer maps PRIMARY_NAV and this
   together; `group` decides only where an item sits in the menu. Eleven
   items in one column read as a pile, and the four financing pages were
   scattered through it under three unrelated names. They now sit together
   in the order a round lives (raising, subscribing, closed, the week's
   report), each named for what it lists. */
export const TOOLS_MENU: ToolsLink[] = [
  {
    href: "/metals",
    label: "Metals Prices",
    desc: "Gold, silver, copper & more",
    group: "Markets",
  },
  {
    href: "/indexes",
    label: "JMI Indexes",
    desc: "Junior mining benchmarks by metal",
    group: "Markets",
  },
  {
    href: "/insiders",
    label: "Insider Activity",
    desc: "Who is buying their own stock",
    group: "Markets",
  },
  {
    href: "/open-financings",
    label: "Open Financings",
    desc: "Rounds still raising money",
    group: "Financings",
  },
  {
    href: "/financial-hub",
    label: "Placement Portal",
    desc: "Accredited investors: qualify and subscribe",
    group: "Financings",
  },
  {
    href: "/closed-financings",
    label: "Closed Financings",
    desc: "Every closed round, with its terms",
    group: "Financings",
  },
  {
    href: "/reports/financings",
    label: "Weekly Financing Roundup",
    desc: "The week's raises in one report",
    group: "Financings",
  },
  {
    href: "/investor-tools",
    label: "Investor Tools",
    // The desktop menu shows the registry's count in place of this
    // (ToolCountDesc): the typed "10" sat here while it held 21.
    desc: "Screeners & analyzers",
    group: "Research",
  },
  {
    href: "/data-exports",
    label: "Data Exports",
    desc: "Download the data as CSV",
    group: "Research",
  },
  {
    href: "/services",
    label: "Service Directory",
    desc: "Labs, drillers, consultants and dealers",
    group: "Research",
  },
  {
    href: "/platform",
    label: "Platform Map",
    desc: "Everything on the platform, in one view",
    group: "Research",
  },
  {
    href: "/reports/weekly",
    label: "Weekly Snapshot",
    desc: "The industry's week in one report",
    group: "Research",
  },
  {
    href: "/guides",
    label: "Guides",
    desc: "How junior mining investing works",
    group: "Learn",
  },
  {
    href: "/glossary",
    label: "Glossary",
    desc: "Mining and financing terms explained",
    group: "Learn",
  },
];

/** Where the investor tools page lists every question with its tool
 *  (also in ToolsMenuExtras, which the menu loads on first opening). */
const ALL_QUESTIONS_HREF = "/investor-tools#questions";

/* The Dashboard link's count of watchlist items since the user last opened
   the dashboard. Every page renders its own header, so a fetch per mount
   would fire on every click; this keeps it to one per page load. Failure
   (signed out, endpoint missing, network) reads as zero: the pill is a
   hint, and a header that throws is worse than one without it. */
let sinceLastVisit: Promise<number> | null = null;

function loadSinceLastVisit(): Promise<number> {
  sinceLastVisit ??= apiFetch<{ count: number; since: string | null }>(
    "/dashboard/since-last-visit/",
  )
    .then((d) => (typeof d?.count === "number" && d.count > 0 ? d.count : 0))
    .catch(() => 0);
  return sinceLastVisit;
}

function newItemsLabel(n: number): string {
  return `${n} new item${n === 1 ? "" : "s"} for your watchlist since your last visit`;
}

export interface SiteHeaderProps {
  links?: NavLink[];
  toolsMenu?: ToolsLink[];
  /** Route that should render as the active item, e.g. "/companies". */
  active?: string;
  /** Signed-in-only destinations for the current area (Watchlist, Inbox). */
  userLinks?: NavLink[];
  /**
   * Pages that trigger login from elsewhere on the page (a watch button, a
   * gated panel) pass their own handlers and keep owning the modals. Omit
   * both and the header manages its own.
   */
  onLoginClick?: () => void;
  onRegisterClick?: () => void;
}

/**
 * The single navigation header for the whole site.
 *
 * Every page used to hand-roll this as one unbreakable flex row, which
 * overflowed the viewport by 60-460px on a phone and pushed Login and
 * Register off-screen. Below `lg` the links collapse into a panel behind a
 * 44px trigger; above it, nothing about the desktop layout changed.
 */
export default function SiteHeader({
  links = PRIMARY_NAV,
  toolsMenu = TOOLS_MENU,
  active,
  userLinks = [],
  onLoginClick,
  onRegisterClick,
}: SiteHeaderProps) {
  const { user, logout } = useAuth();
  const { open: openAssistant } = useAssistant();
  const pathname = usePathname();

  const [menuOpen, setMenuOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const toolsRef = useRef<HTMLDivElement>(null);

  // Only used when the page didn't pass its own handlers.
  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);
  const selfManaged = !onLoginClick && !onRegisterClick;

  const openLogin = onLoginClick ?? (() => setShowLogin(true));
  const openRegister = onRegisterClick ?? (() => setShowRegister(true));

  /* Close on navigation. React's "adjusting state when a prop changes"
     pattern rather than an effect: setState during render of the same
     component is sanctioned and re-runs before the browser paints, where an
     effect renders the stale value first and then immediately re-renders.
     https://react.dev/learn/you-might-not-need-an-effect */
  const [lastPath, setLastPath] = useState(pathname);
  if (pathname !== lastPath) {
    setLastPath(pathname);
    setMenuOpen(false);
    setToolsOpen(false);
  }

  // Crossing into desktop leaves the panel orphaned; drop it.
  useEffect(() => {
    const onResize = () => {
      if (window.innerWidth >= 1024) setMenuOpen(false);
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useEffect(() => {
    if (!menuOpen) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previous;
    };
  }, [menuOpen]);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (toolsRef.current && !toolsRef.current.contains(e.target as Node)) {
        setToolsOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  /* The dashboard is where those items are listed, so on it the pill goes,
     and stays gone for the rest of the page load. */
  const signedIn = !!user;
  const onDashboard = pathname === "/dashboard";
  const [newCount, setNewCount] = useState(0);
  useEffect(() => {
    if (!signedIn) return;
    if (onDashboard) {
      sinceLastVisit = Promise.resolve(0);
      return;
    }
    let live = true;
    loadSinceLastVisit().then((n) => {
      if (live) setNewCount(n);
    });
    return () => {
      live = false;
    };
  }, [signedIn, onDashboard]);
  const badgeCount = signedIn && !onDashboard ? newCount : 0;
  const badgeText = badgeCount > 99 ? "99+" : String(badgeCount);

  const closeMenu = () => setMenuOpen(false);

  // A page inside the Tools menu lights the Tools button, the way a
  // top-level page lights its own.
  const toolsActive = toolsMenu.some((item) => item.href === active);
  const toolsGroups = TOOLS_GROUPS.filter((g) =>
    toolsMenu.some((item) => item.group === g),
  );
  const onToolsClick = (href: string, group: string) => {
    trackToolsMenuClick(href, { group });
  };

  return (
    <>
      <nav
        className="glass-nav sticky top-0 z-50"
        role="navigation"
        aria-label="Main navigation"
      >
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="flex items-center justify-between h-16 lg:h-24">
            <Link href="/" className="flex items-center shrink-0 min-h-11">
              <LogoMono className="h-10 lg:h-14" />
            </Link>

            {/* ── Desktop ── */}
            <div className="hidden lg:flex items-center space-x-1">
              {/* Links styled as buttons, not buttons inside links: a
                  <button> nested in an <a> is invalid HTML and browsers
                  disagree about whether the click reaches the link. */}
              {links.map((link) => (
                <Link
                  key={link.href}
                  href={link.href}
                  onClick={link.onClick}
                  className={buttonClasses(
                    active === link.href ? "primary" : "ghost",
                    "sm",
                    "whitespace-nowrap",
                  )}
                >
                  {link.label}
                </Link>
              ))}

              {toolsMenu.length > 0 && (
                <div className="relative" ref={toolsRef}>
                  <Button
                    variant={toolsActive ? "primary" : "ghost"}
                    size="sm"
                    onClick={() => setToolsOpen((o) => !o)}
                    aria-expanded={toolsOpen}
                    aria-haspopup="true"
                  >
                    Tools
                    <svg
                      className={`w-4 h-4 ml-1 transition-transform ${
                        toolsOpen ? "rotate-180" : ""
                      }`}
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                      aria-hidden="true"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M19 9l-7 7-7-7"
                      />
                    </svg>
                  </Button>
                  {/* Anchored at the button's right edge: the panel is wider
                      than the space to Tools' right at 1024px, and opening
                      leftward keeps it on screen whoever is signed in. */}
                  {toolsOpen && (
                    <div className="absolute right-0 mt-2 flex w-[40rem] bg-slate-800/95 border border-slate-700/50 rounded-xl shadow-2xl backdrop-blur-sm overflow-hidden">
                      <div className="grid flex-1 grid-cols-2 content-start gap-x-1 p-2">
                        {toolsGroups.map((group) => (
                          <div key={group} className="pb-1">
                            <p className="px-3 pt-2 pb-1 font-mono text-[10px] uppercase tracking-[0.12em] text-slate-500">
                              {group}
                            </p>
                            {toolsMenu
                              .filter((item) => item.group === group)
                              .map((item) => (
                                <Link
                                  key={item.href}
                                  href={item.href}
                                  onClick={() => {
                                    onToolsClick(item.href, group);
                                    setToolsOpen(false);
                                  }}
                                  className="block rounded-lg px-3 py-2 hover:bg-gold-500/10 transition-colors"
                                >
                                  <p className="text-sm font-medium text-slate-200">
                                    {item.label}
                                  </p>
                                  <p className="text-xs text-slate-400">
                                    {item.href === "/investor-tools" ? (
                                      <ToolCountDesc />
                                    ) : (
                                      item.desc
                                    )}
                                  </p>
                                </Link>
                              ))}
                          </div>
                        ))}
                      </div>
                      <div className="flex w-44 shrink-0 flex-col border-l border-slate-700/50 bg-slate-900/40 p-2">
                        <p className="px-3 pt-2 pb-1 font-mono text-[10px] uppercase tracking-[0.12em] text-slate-500">
                          Start from a question
                        </p>
                        <MenuQuestions
                          onPick={(href) => {
                            onToolsClick(href, "question");
                            setToolsOpen(false);
                          }}
                        />
                        <Link
                          href={ALL_QUESTIONS_HREF}
                          onClick={() => {
                            onToolsClick(ALL_QUESTIONS_HREF, "question");
                            setToolsOpen(false);
                          }}
                          className="mt-auto block rounded-lg px-3 py-2 text-sm font-medium text-gold-400 hover:bg-gold-500/10 hover:text-gold-300 transition-colors"
                        >
                          All questions &rarr;
                        </Link>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {!BETA_FREE_ACCESS && (
                <Link href="/pricing" className={buttonClasses("ghost", "sm")}>
                  Pricing
                </Link>
              )}

              {/* The count sits over the link's corner rather than beside
                  the word: the row has ~20px to spare at 1024px. */}
              {user && (
                <Link
                  href="/dashboard"
                  className={buttonClasses("ghost", "sm", "relative")}
                  aria-label={
                    badgeCount > 0
                      ? `Dashboard, ${newItemsLabel(badgeCount)}`
                      : undefined
                  }
                  title={badgeCount > 0 ? newItemsLabel(badgeCount) : undefined}
                >
                  Dashboard
                  {badgeCount > 0 && (
                    <span
                      aria-hidden="true"
                      className="absolute -top-2 -right-1 z-10 h-[18px] min-w-[18px] rounded-full bg-gold-500 px-1 text-center text-[10px] font-bold leading-[18px] text-slate-900"
                    >
                      {badgeText}
                    </span>
                  )}
                </Link>
              )}

              {user &&
                userLinks.map((link) => (
                  <Link
                    key={link.href}
                    href={link.href}
                    className={buttonClasses("ghost", "sm")}
                  >
                    {link.label}
                  </Link>
                ))}

              <AskAssistantButton className="mr-1" compact />

              {user ? (
                <div className="flex items-center space-x-3 ml-3 pl-3 border-l border-slate-700">
                  <span className="text-sm text-slate-300">
                    {user.full_name || user.username}
                  </span>
                  <Button variant="ghost" size="sm" onClick={() => logout()}>
                    Logout
                  </Button>
                </div>
              ) : (
                <div className="flex items-center space-x-2 ml-3 pl-3 border-l border-slate-700">
                  <Button variant="ghost" size="sm" onClick={openLogin}>
                    Login
                  </Button>
                  <Button variant="primary" size="sm" onClick={openRegister}>
                    Register
                  </Button>
                </div>
              )}
            </div>

            {/* ── Mobile: trigger ── */}
            <div className="flex items-center gap-1 lg:hidden">
              <button
                onClick={() => setMenuOpen((o) => !o)}
                className="-mr-2 p-3 rounded-lg cursor-pointer text-slate-300 hover:text-gold-400 hover:bg-slate-800/50 transition-colors"
                aria-label={menuOpen ? "Close menu" : "Open menu"}
                aria-expanded={menuOpen}
                aria-controls="site-menu"
              >
                <svg
                  className="w-6 h-6"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d={
                      menuOpen
                        ? "M6 18L18 6M6 6l12 12"
                        : "M4 6h16M4 12h16M4 18h16"
                    }
                  />
                </svg>
              </button>
            </div>
          </div>
        </div>

        {/* ── Mobile panel ── */}
        {menuOpen && (
          <div
            id="site-menu"
            className="lg:hidden mobile-nav-overlay border-t border-slate-700/50 animate-slide-in-up"
          >
            <div className="px-4 py-4 space-y-1 max-h-[calc(100dvh-4rem)] overflow-y-auto overscroll-contain">
              {/* First item in the panel: the assistant is the reason most
                  people are here, so it should not be below Pricing. */}
              <button
                type="button"
                onClick={() => {
                  openAssistant(undefined, "mobile_menu");
                  closeMenu();
                }}
                className="mb-2 flex w-full items-center gap-2 rounded-lg border border-gold-500/50 bg-gold-500/10 px-4 py-3 min-h-11 text-gold-300 transition-colors hover:bg-gold-500/20"
              >
                <svg
                  className="h-5 w-5 shrink-0"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M8 10h.01M12 10h.01M16 10h.01M9 16H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-5l-5 5v-5z"
                  />
                </svg>
                Ask Socrates
              </button>
              {/* The logo is the only other way home, and with the panel
                  open people read the list, not the logo. */}
              {pathname !== "/" && (
                <Link
                  href="/"
                  onClick={closeMenu}
                  className="block px-4 py-3 rounded-lg text-slate-300 hover:text-gold-400 hover:bg-slate-800/50 transition-colors"
                >
                  Home
                </Link>
              )}
              {links.map((link) => (
                <Link
                  key={link.href}
                  href={link.href}
                  onClick={(e) => {
                    closeMenu();
                    link.onClick?.(e);
                  }}
                  className="block px-4 py-3 rounded-lg text-slate-300 hover:text-gold-400 hover:bg-slate-800/50 transition-colors"
                >
                  {link.label}
                </Link>
              ))}

              {toolsMenu.length > 0 && (
                <>
                  {toolsGroups.map((group) => (
                    <Fragment key={group}>
                      <p className="px-4 pt-3 pb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                        {group}
                      </p>
                      {toolsMenu
                        .filter((item) => item.group === group)
                        .map((item) => (
                          <Link
                            key={item.href}
                            href={item.href}
                            onClick={() => {
                              onToolsClick(item.href, group);
                              closeMenu();
                            }}
                            className="block px-4 py-3 rounded-lg text-slate-300 hover:text-gold-400 hover:bg-slate-800/50 transition-colors"
                          >
                            {item.label}
                          </Link>
                        ))}
                    </Fragment>
                  ))}
                  <p className="px-4 pt-3 pb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Start from a question
                  </p>
                  <Link
                    href={ALL_QUESTIONS_HREF}
                    onClick={() => {
                      onToolsClick(ALL_QUESTIONS_HREF, "question");
                      closeMenu();
                    }}
                    className="block px-4 py-3 rounded-lg text-gold-400 hover:text-gold-300 hover:bg-slate-800/50 transition-colors"
                  >
                    All questions &rarr;
                  </Link>
                </>
              )}

              {!BETA_FREE_ACCESS && (
                <Link
                  href="/pricing"
                  onClick={closeMenu}
                  className="block px-4 py-3 mt-1 rounded-lg text-gold-400 hover:bg-slate-800/50 transition-colors"
                >
                  Pricing
                </Link>
              )}

              {user && (
                <Link
                  href="/dashboard"
                  onClick={closeMenu}
                  aria-label={
                    badgeCount > 0
                      ? `Dashboard, ${newItemsLabel(badgeCount)}`
                      : undefined
                  }
                  className="flex items-center gap-2 px-4 py-3 rounded-lg text-slate-300 hover:text-gold-400 hover:bg-slate-800/50 transition-colors"
                >
                  Dashboard
                  {badgeCount > 0 && (
                    <span
                      aria-hidden="true"
                      className="h-[18px] min-w-[18px] rounded-full bg-gold-500 px-1 text-center text-[10px] font-bold leading-[18px] text-slate-900"
                    >
                      {badgeText}
                    </span>
                  )}
                </Link>
              )}

              {user &&
                userLinks.map((link) => (
                  <Link
                    key={link.href}
                    href={link.href}
                    onClick={closeMenu}
                    className="block px-4 py-3 rounded-lg text-slate-300 hover:text-gold-400 hover:bg-slate-800/50 transition-colors"
                  >
                    {link.label}
                  </Link>
                ))}

              <div className="pt-3 mt-3 border-t border-slate-700/50 space-y-2">
                {user ? (
                  <>
                    <p className="px-4 text-sm text-slate-400">
                      Welcome, {user.full_name || user.username}
                    </p>
                    <button
                      onClick={() => {
                        logout();
                        closeMenu();
                      }}
                      className="block w-full text-left px-4 py-3 rounded-lg text-slate-300 hover:text-gold-400 hover:bg-slate-800/50 transition-colors"
                    >
                      Logout
                    </button>
                  </>
                ) : (
                  <div className="flex gap-2 px-4">
                    <Button
                      variant="ghost"
                      size="md"
                      className="flex-1"
                      onClick={() => {
                        openLogin();
                        closeMenu();
                      }}
                    >
                      Login
                    </Button>
                    <Button
                      variant="primary"
                      size="md"
                      className="flex-1"
                      onClick={() => {
                        openRegister();
                        closeMenu();
                      }}
                    >
                      Register
                    </Button>
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
      </nav>

      {selfManaged && showLogin && (
        <LoginModal
          onClose={() => setShowLogin(false)}
          onSwitchToRegister={() => {
            setShowLogin(false);
            setShowRegister(true);
          }}
        />
      )}
      {selfManaged && showRegister && (
        <RegisterModal
          onClose={() => setShowRegister(false)}
          onSwitchToLogin={() => {
            setShowRegister(false);
            setShowLogin(true);
          }}
        />
      )}
    </>
  );
}

"use client";

import { useEffect, useState, useCallback, useRef } from "react";
import Link from "next/link";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/Card";
import { Badge } from "@/components/ui/Badge";
import InsiderActivityBadge from "@/components/insiders/InsiderActivityBadge";
import WatchButton from "@/components/WatchButton";
import { Button } from "@/components/ui/Button";
import { companyAPI, type Company } from "@/lib/api";
import { convictionTone } from "@/lib/insiders";
import SiteHeader from "@/components/SiteHeader";
import { useAuth } from "@/contexts/AuthContext";
import { companyHref } from "@/lib/companyUrl";
import { LoginModal, RegisterModal } from "@/components/auth";
import { FreeAccountCTA } from "@/components/FreeAccountCTA";
import type { SignupOffer } from "@/lib/signupOffer";
import ExportCompaniesButton from "@/components/ExportCompaniesButton";
import AskBox, { type AskBoxChip } from "@/components/socrates/AskBox";

// The Socrates box's chips: screens of the directory, each asked on
// production before it was put here (see the box in the hero below).
const COMPANIES_ASK_CHIPS: AskBoxChip[] = [
  {
    label: "Copper juniors in BC under C$50M",
    prompt:
      "Which copper juniors in British Columbia have a market cap under C$50 million?",
  },
  {
    label: "Most insider buying, 90 days",
    prompt:
      "Which companies had the most net insider buying in the last 90 days?",
  },
];

// Commodity filter options grouped by category
const COMMODITY_GROUPS = {
  "Precious Metals": [
    { value: "gold", label: "Gold" },
    { value: "silver", label: "Silver" },
    { value: "platinum", label: "Platinum Group Metals" },
    { value: "palladium", label: "Palladium" },
  ],
  "Critical/Battery Minerals": [
    { value: "lithium", label: "Lithium" },
    { value: "cobalt", label: "Cobalt" },
    { value: "nickel", label: "Nickel" },
    { value: "graphite", label: "Graphite" },
    { value: "manganese", label: "Manganese" },
    { value: "rare_earths", label: "Rare Earth Elements" },
  ],
  "Base Metals": [
    { value: "copper", label: "Copper" },
    { value: "zinc", label: "Zinc" },
    { value: "lead", label: "Lead" },
    { value: "iron_ore", label: "Iron Ore" },
    { value: "tin", label: "Tin" },
  ],
  "Energy/Specialty": [
    { value: "uranium", label: "Uranium" },
    { value: "vanadium", label: "Vanadium" },
    { value: "tungsten", label: "Tungsten" },
    { value: "molybdenum", label: "Molybdenum" },
    { value: "antimony", label: "Antimony" },
    { value: "niobium", label: "Niobium" },
    { value: "tantalum", label: "Tantalum" },
  ],
  Other: [
    { value: "multi_metal", label: "Multi-Metal" },
    { value: "other", label: "Other" },
  ],
};

// Legacy spellings stored beside the model keys above (16 rows on
// 2026-09-28: ree 8, pgm 5, base metals 2, moly 1). The API matches each
// value whole (ignoring case only), so without these "Rare Earth Elements"
// missed every "ree" company. Sent alongside the key; the chip still shows
// the key's label.
const COMMODITY_ALIASES: Record<string, string[]> = {
  rare_earths: ["ree", "rare earths", "rare earth", "rare earth elements"],
  platinum: ["pgm", "pge"],
  molybdenum: ["moly"],
  multi_metal: ["base metals"],
};

function commodityQuery(selected: string[]): string {
  return selected
    .flatMap((c) => [c, ...(COMMODITY_ALIASES[c] ?? [])])
    .join(",");
}

const PAGE_SIZE = 9;

/** The list payload's conviction score with its label, labelled server-side
 *  by core/insider_conviction.py (CompanySerializer.insider_conviction) so
 *  the directory, the profile and /insiders name a score the same way. */
type DirectoryCompany = Company & {
  insider_conviction?: { score: number; label: string } | null;
};

const CONVICTION_TITLE =
  "Insider conviction, 0-100 with 50 neutral: open-market buying and selling by insiders over the last 90 days (SEDI)";

/** "62 · Buying", coloured like the /insiders board's conviction column. */
function ConvictionValue({ company }: { company: DirectoryCompany }) {
  const c = company.insider_conviction;
  if (!c) return <span className="text-slate-600">—</span>;
  return (
    <span
      className={`whitespace-nowrap font-medium ${convictionTone(c.score)}`}
      title={CONVICTION_TITLE}
    >
      <span className="font-mono">{c.score}</span> · {c.label}
    </span>
  );
}

interface CompaniesClientProps {
  /** null when the server fetch failed: the client fetches on mount. */
  initialCompanies?: Company[] | null;
  initialTotalCount?: number;
  /** Fetched server-side in page.tsx so the CTA copy is right on first paint. */
  signupOffer?: SignupOffer;
}

export default function CompaniesClient({
  initialCompanies,
  initialTotalCount,
  signupOffer,
}: CompaniesClientProps) {
  const { user, accessToken } = useAuth();
  const [companies, setCompanies] = useState<DirectoryCompany[]>(
    initialCompanies || [],
  );
  const [loading, setLoading] = useState(!initialCompanies);
  const [error, setError] = useState<string | null>(null);
  // Auth modals, so the free-account CTAs below have somewhere to go. This page
  // is the top paid-search landing page and had no registration path at all.
  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedCommodities, setSelectedCommodities] = useState<string[]>([]);
  const [viewMode, setViewMode] = useState<"grid" | "table">("grid");
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [showCommodityDropdown, setShowCommodityDropdown] = useState(false);

  // Pagination state
  const [currentPage, setCurrentPage] = useState(1);
  const [totalCount, setTotalCount] = useState(initialTotalCount || 0);

  // Monotonic request counter: every keystroke fires a fetch and, without
  // this, whichever response resolved LAST won — typing fast could leave a
  // stale (often empty) result set on screen under a fresh filter.
  const fetchSeq = useRef(0);

  const fetchCompanies = useCallback(async () => {
    const seq = ++fetchSeq.current;
    try {
      setLoading(true);
      const response = await companyAPI.getAll({
        search: searchQuery || undefined,
        commodity:
          selectedCommodities.length > 0
            ? commodityQuery(selectedCommodities)
            : undefined,
        page: currentPage,
        page_size: PAGE_SIZE,
      });
      if (seq !== fetchSeq.current) return; // stale response
      setCompanies(response.results || []);
      setTotalCount(response.count || 0);
      setError(null);
    } catch (err) {
      if (seq !== fetchSeq.current) return;
      setError(
        err instanceof Error ? err.message : "Failed to fetch companies",
      );
    } finally {
      if (seq === fetchSeq.current) setLoading(false);
    }
  }, [searchQuery, selectedCommodities, currentPage]);

  const skipInitialFetch = useRef(!!initialCompanies);
  useEffect(() => {
    if (skipInitialFetch.current) {
      skipInitialFetch.current = false;
      return;
    }
    fetchCompanies();
  }, [fetchCompanies]);

  // Seed the search box from ?search= so the sitelinks SearchAction in
  // app/layout.tsx (urlTemplate /companies?search={search_term_string})
  // lands on a filtered directory rather than the default grid. Read off
  // window.location: useSearchParams would force a Suspense boundary on
  // this prerendered page.
  useEffect(() => {
    const q = new URLSearchParams(window.location.search).get("search");
    if (q && q.trim()) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- the query string is client-only; it seeds the filter once on mount
      setSearchQuery(q.trim());
    }
  }, []);

  const handleDelete = async (
    companyId: number,
    companyName: string,
    e: React.MouseEvent,
  ) => {
    e.stopPropagation();

    if (
      !confirm(
        `Are you sure you want to delete ${companyName}? This action cannot be undone.`,
      )
    ) {
      return;
    }

    setDeletingId(companyId);
    try {
      const response = await fetch(`/api/companies/${companyId}/`, {
        method: "DELETE",
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.error || "Failed to delete company");
      }

      // Refresh the list
      fetchCompanies();
      alert(`${companyName} has been deleted successfully.`);
    } catch (err) {
      alert(err instanceof Error ? err.message : "Failed to delete company");
    } finally {
      setDeletingId(null);
    }
  };

  // Every filter change goes back to page 1 in the same update (the fetch
  // effect then runs once, for the new filters on the first page).
  const toggleCommodity = (commodity: string) => {
    setSelectedCommodities((prev) =>
      prev.includes(commodity)
        ? prev.filter((c) => c !== commodity)
        : [...prev, commodity],
    );
    setCurrentPage(1);
  };

  const clearCommodities = () => {
    setSelectedCommodities([]);
    setCurrentPage(1);
  };

  const getExchangeBadgeVariant = (exchange: string) => {
    const variants: Record<string, "gold" | "copper" | "slate"> = {
      TSX: "gold",
      TSXV: "copper",
      NYSE: "gold",
      NASDAQ: "gold",
    };
    return variants[exchange.toUpperCase()] || "slate";
  };

  const totalPages = Math.ceil(totalCount / PAGE_SIZE);

  // `contents`, not a box: the route renders server content after this
  // component (a directory index, the profile's facts, the glossary's term
  // list), and a sticky header's containing block is its parent, so a
  // wrapper that ended there took the header off the screen below it
  // (2026-12-03). <body> paints the slate-900 background.
  return (
    <div className="contents">
      {/* Navigation */}
      <SiteHeader active="/companies" />

      {/* Hero Section */}
      <section className="relative py-10 sm:py-14 lg:py-20 px-4 sm:px-6 lg:px-8">
        <div className="absolute inset-0 bg-linear-to-b from-slate-900 via-slate-900 to-slate-800 opacity-50"></div>
        <div
          className="absolute inset-0"
          style={{
            backgroundImage:
              "radial-gradient(circle at 50% 50%, rgba(212, 161, 42, 0.1) 0%, transparent 50%)",
          }}
        ></div>

        <div className="relative max-w-7xl mx-auto text-center">
          {/* The badge repeated the H1 word for word, so it cost a line of
              screen and said nothing. */}
          <h1 className="font-display text-xl sm:text-2xl md:text-3xl font-semibold mb-4 text-gold-400 animate-fade-in leading-tight text-balance tracking-tight italic">
            Junior Mining Companies: Gold, Silver &amp; Critical Minerals Stocks
          </h1>
          <p className="text-base sm:text-lg md:text-xl text-slate-300 max-w-2xl mx-auto mb-6 animate-slide-in-up">
            400+ juniors exploring gold, silver, lithium, copper and critical
            minerals — with resource estimates, financings and project data.
          </p>

          {/* A question for Socrates, the first thing under the headline
              (2026-11-26): 159 visitors in 28 days, 5 to 7 pressed Ask, and
              nothing on the page named him but the header button. A
              member's chip fills the box and nothing is sent until Ask is
              pressed; a visitor with no session gets the chip's question
              asked in the pop-up, with the account card (AskBox). Both
              chips' questions were asked on production that day (8.5 s and
              7.1 s). A third, "which gold juniors closed a financing in
              the last 30 days", took 103 s and 19 tool calls and was left
              out: test a chip before adding it here. */}
          <AskBox
            id="companies-ask-box"
            via="companies_ask_box"
            hint="Ask Socrates to screen these companies…"
            hintShort="Screen these companies…"
            chips={COMPANIES_ASK_CHIPS}
            align="center"
            className="mx-auto mb-8 animate-slide-in-up"
          />

          {/* The "Browse by commodity" chips stood here until 2026-12-11:
              the owner took them out as a repeat of Filter by Commodity just
              below. The /companies/commodity/* pages keep their links from
              the home page (HomeBrowseLinks), the profiles, the guides and
              the sitemap. */}

          {!user && (
            <FreeAccountCTA
              variant="banner"
              className="max-w-3xl mx-auto animate-slide-in-up"
              offer={signupOffer}
              onRegister={() => setShowRegister(true)}
            />
          )}
        </div>
      </section>

      {/* Search and Filters */}
      <section className="py-8 px-4 sm:px-6 lg:px-8 bg-gradient-slate">
        <div className="max-w-7xl mx-auto">
          <div className="flex flex-col gap-4">
            {/* Top row: Search, Commodity Filter, View Toggle. Until
                2026-12-11 one flex row from md: below it the filter button
                sat centred on a line of its own, Export CSV and the count
                wrapped to two lines and, signed in, the actions ran past
                the screen; at 768px the search box was 95px wide. Now the
                search and the filter are one group (stacked below sm, side
                by side above) and the actions another, which wraps with the
                view toggle kept at the right; the two groups share a row
                from xl only, where the search keeps its width. */}
            <div className="flex flex-col xl:flex-row gap-3 xl:gap-4 xl:items-center xl:justify-between">
              <div className="flex flex-col sm:flex-row gap-3 xl:flex-1 xl:max-w-3xl">
                {/* Search Bar */}
                <div className="w-full sm:flex-1 sm:min-w-0">
                  <div className="relative">
                    <input
                      type="text"
                      placeholder="Search by name or ticker..."
                      value={searchQuery}
                      onChange={(e) => {
                        setSearchQuery(e.target.value);
                        setCurrentPage(1);
                      }}
                      className="w-full px-4 py-3 bg-slate-800/50 border border-slate-700 rounded-lg text-white placeholder-slate-400 focus:outline-none focus:border-gold-400 transition-colors"
                    />
                    <svg
                      className="absolute right-3 top-3.5 w-5 h-5 text-slate-400"
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"
                      />
                    </svg>
                  </div>
                </div>

                {/* Commodity Filter Dropdown: the button is the row's width
                  below sm, and so is its menu, which as a fixed 320px from
                  the button's left edge ran 13 to 41px past a phone. From
                  sm the button ends its group, so the menu hangs from its
                  right edge. */}
                <div className="relative w-full sm:w-auto">
                  <button
                    type="button"
                    onClick={() =>
                      setShowCommodityDropdown(!showCommodityDropdown)
                    }
                    aria-expanded={showCommodityDropdown}
                    className="flex w-full sm:w-auto items-center gap-2 px-4 py-3 bg-slate-800/50 border border-slate-700 rounded-lg text-white whitespace-nowrap hover:border-gold-400 transition-colors"
                  >
                    <svg
                      className="w-5 h-5 text-gold-400"
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M3 4a1 1 0 011-1h16a1 1 0 011 1v2.586a1 1 0 01-.293.707l-6.414 6.414a1 1 0 00-.293.707V17l-4 4v-6.586a1 1 0 00-.293-.707L3.293 7.293A1 1 0 013 6.586V4z"
                      />
                    </svg>
                    <span className="flex-1 text-left">
                      {selectedCommodities.length > 0
                        ? `${selectedCommodities.length} Commodity${selectedCommodities.length > 1 ? " Types" : ""}`
                        : "Filter by Commodity"}
                    </span>
                    <svg
                      className={`w-4 h-4 transition-transform ${showCommodityDropdown ? "rotate-180" : ""}`}
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M19 9l-7 7-7-7"
                      />
                    </svg>
                  </button>

                  {showCommodityDropdown && (
                    <div className="absolute top-full left-0 right-0 sm:left-auto mt-2 sm:w-80 max-h-96 overflow-y-auto bg-slate-800 border border-slate-700 rounded-lg shadow-xl z-50">
                      <div className="p-3 border-b border-slate-700 flex justify-between items-center">
                        <span className="text-sm text-slate-400">
                          Select Commodities
                        </span>
                        {selectedCommodities.length > 0 && (
                          <button
                            type="button"
                            onClick={clearCommodities}
                            className="text-xs text-gold-400 hover:text-gold-300"
                          >
                            Clear All
                          </button>
                        )}
                      </div>
                      {Object.entries(COMMODITY_GROUPS).map(
                        ([group, commodities]) => (
                          <div key={group} className="p-2">
                            <div className="text-xs font-semibold text-gold-400 uppercase tracking-wide px-2 py-1">
                              {group}
                            </div>
                            {commodities.map(({ value, label }) => (
                              <label
                                key={value}
                                className="flex items-center gap-2 px-2 py-3 lg:py-1.5 hover:bg-slate-700/50 rounded cursor-pointer"
                              >
                                <input
                                  type="checkbox"
                                  checked={selectedCommodities.includes(value)}
                                  onChange={() => toggleCommodity(value)}
                                  className="w-4 h-4 rounded border-slate-600 text-gold-500 focus:ring-gold-500 bg-slate-700"
                                />
                                <span className="text-sm text-slate-300">
                                  {label}
                                </span>
                              </label>
                            ))}
                          </div>
                        ),
                      )}
                    </div>
                  )}
                </div>
              </div>

              {/* View Toggle and Stats: below sm the buttons on one line and
                  the count with the view toggle on the next (one line of
                  all four needs 346px and wrapped on a 375px phone); from
                  sm one line, the view toggle at its right end. */}
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center xl:gap-4">
                <div className="flex items-center gap-3 xl:gap-4">
                  {/* Shown to everyone, including logged-out visitors: a download
                    they can see and cannot use converts better than one they
                    never knew existed. The server enforces the gate. */}
                  <ExportCompaniesButton />
                  {user && (
                    <Link href="/companies/new">
                      <Button
                        variant="primary"
                        size="sm"
                        className="flex items-center gap-2 whitespace-nowrap"
                      >
                        <svg
                          className="w-4 h-4"
                          fill="none"
                          stroke="currentColor"
                          viewBox="0 0 24 24"
                        >
                          <path
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            strokeWidth={2}
                            d="M12 6v6m0 0v6m0-6h6m-6 0H6"
                          />
                        </svg>
                        Add Company
                      </Button>
                    </Link>
                  )}
                </div>
                <div className="flex items-center justify-between gap-3 sm:flex-1 xl:flex-none xl:gap-4">
                  <div className="text-slate-400 text-sm whitespace-nowrap">
                    {totalCount} {totalCount === 1 ? "company" : "companies"}
                  </div>
                  <div className="flex gap-2">
                    <Button
                      variant={viewMode === "grid" ? "primary" : "secondary"}
                      size="sm"
                      onClick={() => setViewMode("grid")}
                    >
                      <svg
                        className="w-4 h-4"
                        fill="none"
                        stroke="currentColor"
                        viewBox="0 0 24 24"
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth={2}
                          d="M4 6a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2V6zM14 6a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2h-2a2 2 0 01-2-2V6zM4 16a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2v-2zM14 16a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2h-2a2 2 0 01-2-2v-2z"
                        />
                      </svg>
                    </Button>
                    <Button
                      variant={viewMode === "table" ? "primary" : "secondary"}
                      size="sm"
                      onClick={() => setViewMode("table")}
                    >
                      <svg
                        className="w-4 h-4"
                        fill="none"
                        stroke="currentColor"
                        viewBox="0 0 24 24"
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth={2}
                          d="M4 6h16M4 10h16M4 14h16M4 18h16"
                        />
                      </svg>
                    </Button>
                  </div>
                </div>
              </div>
            </div>

            {/* Selected commodity tags. Below lg each tag's × is a 44px
                square at the pill's right end (it was the bare 12px icon,
                2026-12-11); from lg the pill is as before. */}
            {selectedCommodities.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {selectedCommodities.map((commodity) => {
                  const commodityLabel =
                    Object.values(COMMODITY_GROUPS)
                      .flat()
                      .find((c) => c.value === commodity)?.label || commodity;
                  return (
                    <span
                      key={commodity}
                      className="inline-flex items-center gap-1 pl-3 lg:pr-3 lg:py-1 bg-gold-500/20 text-gold-400 rounded-full text-sm"
                    >
                      {commodityLabel}
                      <button
                        type="button"
                        onClick={() => toggleCommodity(commodity)}
                        className="inline-flex items-center justify-center w-11 h-11 lg:w-auto lg:h-auto rounded-full hover:text-gold-300"
                        title={`Remove ${commodityLabel} filter`}
                        aria-label={`Remove ${commodityLabel} filter`}
                      >
                        <svg
                          className="w-4 h-4 lg:w-3 lg:h-3"
                          fill="none"
                          stroke="currentColor"
                          viewBox="0 0 24 24"
                        >
                          <path
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            strokeWidth={2}
                            d="M6 18L18 6M6 6l12 12"
                          />
                        </svg>
                      </button>
                    </span>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </section>

      {/* Click outside to close dropdown */}
      {showCommodityDropdown && (
        <div
          className="fixed inset-0 z-40"
          onClick={() => setShowCommodityDropdown(false)}
        />
      )}

      {/* Companies List */}
      <section className="py-16 px-4 sm:px-6 lg:px-8">
        <div className="max-w-7xl mx-auto">
          {error && (
            <div className="text-center text-red-400 mb-8">{error}</div>
          )}

          {loading ? (
            // Loading State
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
              {Array.from({ length: PAGE_SIZE }).map((_, idx) => (
                <Card key={idx} variant="glass-card">
                  <CardContent className="py-6">
                    <div className="h-6 bg-slate-700 rounded w-32 mb-3 animate-pulse"></div>
                    <div className="h-4 bg-slate-700 rounded w-24 mb-4 animate-pulse"></div>
                    <div className="h-4 bg-slate-700 rounded w-full mb-2 animate-pulse"></div>
                    <div className="h-4 bg-slate-700 rounded w-3/4 animate-pulse"></div>
                  </CardContent>
                </Card>
              ))}
            </div>
          ) : viewMode === "grid" ? (
            // Grid View
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
              {companies.length > 0 ? (
                companies.map((company, idx) => (
                  <Card
                    key={company.id}
                    variant="glass-card"
                    className="animate-slide-in-up hover:scale-105 transition-transform cursor-pointer"
                    style={{ animationDelay: `${idx * 50}ms` }}
                    onClick={() =>
                      (window.location.href = companyHref(company))
                    }
                  >
                    <CardHeader>
                      <div className="flex items-start justify-between gap-2 mb-2">
                        <CardTitle className="min-w-0 text-lg text-gold-400">
                          <Link
                            href={companyHref(company)}
                            className="hover:text-gold-300"
                            onClick={(e) => e.stopPropagation()}
                          >
                            {company.name}
                          </Link>
                        </CardTitle>
                        {/* The star stops the click, so the card's own
                            navigation does not fire under it. */}
                        <div className="-mt-1.5 -mr-2 flex shrink-0 items-center gap-1">
                          <Badge
                            variant={getExchangeBadgeVariant(company.exchange)}
                          >
                            {company.exchange}
                          </Badge>
                          <WatchButton
                            companyId={company.id}
                            companyName={company.name}
                            surface="directory"
                            variant="star"
                          />
                        </div>
                      </div>
                      <div className="flex items-center gap-2 mb-3">
                        <span className="text-sm font-mono text-slate-400">
                          {company.ticker_symbol}
                        </span>
                      </div>
                      <CardDescription className="line-clamp-2">
                        {company.description ||
                          "Junior gold mining company focused on exploration and development."}
                      </CardDescription>
                    </CardHeader>
                    <CardContent>
                      <div className="flex items-center justify-between text-sm">
                        <span className="text-slate-400">Projects</span>
                        <span className="text-white font-semibold">
                          {company.project_count || 0}
                        </span>
                      </div>
                      {company.insider_activity?.direction && (
                        <div className="mt-2 flex items-center justify-between text-sm">
                          <span className="text-slate-400">Insiders 90d</span>
                          <InsiderActivityBadge
                            activity={company.insider_activity}
                          />
                        </div>
                      )}
                      {/* Was only in the badge's hover title, which a phone
                          never shows. Quiet companies have no score and no
                          row, as with the badge above. */}
                      {company.insider_conviction && (
                        <div className="mt-2 flex items-center justify-between text-sm">
                          <span
                            className="text-slate-400"
                            title={CONVICTION_TITLE}
                          >
                            Insider conviction
                          </span>
                          <ConvictionValue company={company} />
                        </div>
                      )}
                      <div className="mt-3 pt-3 border-t border-slate-700 flex items-center justify-between">
                        {company.website && (
                          <a
                            href={company.website}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-xs text-gold-400 hover:text-gold-300 flex items-center gap-1 py-3.5 -my-3.5"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <span>Visit Website</span>
                            <svg
                              className="w-3 h-3"
                              fill="none"
                              stroke="currentColor"
                              viewBox="0 0 24 24"
                            >
                              <path
                                strokeLinecap="round"
                                strokeLinejoin="round"
                                strokeWidth={2}
                                d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14"
                              />
                            </svg>
                          </a>
                        )}
                        {user?.is_superuser && (
                          <button
                            type="button"
                            onClick={(e) =>
                              handleDelete(company.id, company.name, e)
                            }
                            disabled={deletingId === company.id}
                            className="text-xs text-red-400 hover:text-red-300 flex items-center gap-1 disabled:opacity-50"
                            title="Delete company"
                          >
                            {deletingId === company.id ? (
                              <svg
                                className="animate-spin w-3 h-3"
                                fill="none"
                                viewBox="0 0 24 24"
                              >
                                <circle
                                  className="opacity-25"
                                  cx="12"
                                  cy="12"
                                  r="10"
                                  stroke="currentColor"
                                  strokeWidth="4"
                                />
                                <path
                                  className="opacity-75"
                                  fill="currentColor"
                                  d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                                />
                              </svg>
                            ) : (
                              <svg
                                className="w-3 h-3"
                                fill="none"
                                stroke="currentColor"
                                viewBox="0 0 24 24"
                              >
                                <path
                                  strokeLinecap="round"
                                  strokeLinejoin="round"
                                  strokeWidth={2}
                                  d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"
                                />
                              </svg>
                            )}
                          </button>
                        )}
                      </div>
                    </CardContent>
                  </Card>
                ))
              ) : (
                <div className="col-span-full text-center py-12">
                  <div className="text-slate-400 text-lg">
                    {searchQuery || selectedCommodities.length > 0
                      ? "No companies found matching your filters"
                      : "No companies found"}
                  </div>
                </div>
              )}
            </div>
          ) : (
            // Table View
            <Card variant="glass-strong">
              <CardContent className="p-0">
                <div className="overflow-x-auto">
                  <table className="w-full">
                    <thead className="border-b border-slate-700">
                      <tr>
                        <th className="text-left py-4 px-6 text-sm font-semibold text-gold-400">
                          Company
                        </th>
                        <th className="text-left py-4 px-6 text-sm font-semibold text-gold-400">
                          Ticker
                        </th>
                        <th className="text-left py-4 px-6 text-sm font-semibold text-gold-400">
                          Exchange
                        </th>
                        <th className="text-left py-4 px-6 text-sm font-semibold text-gold-400">
                          Projects
                        </th>
                        <th
                          className="text-left py-4 px-6 text-sm font-semibold text-gold-400"
                          title="Open-market insider buying vs selling, last 90 days (SEDI)"
                        >
                          Insiders 90d
                        </th>
                        <th
                          className="text-left py-4 px-6 text-sm font-semibold text-gold-400"
                          title={CONVICTION_TITLE}
                        >
                          Conviction
                        </th>
                        <th className="text-left py-4 px-6 text-sm font-semibold text-gold-400">
                          Website
                        </th>
                        {user?.is_superuser && (
                          <th className="text-left py-4 px-6 text-sm font-semibold text-gold-400">
                            Actions
                          </th>
                        )}
                      </tr>
                    </thead>
                    <tbody>
                      {companies.length > 0 ? (
                        companies.map((company) => (
                          <tr
                            key={company.id}
                            className="border-b border-slate-800 hover:bg-slate-800/50 transition-colors cursor-pointer"
                            onClick={() =>
                              (window.location.href = companyHref(company))
                            }
                          >
                            <td className="py-4 pl-3 pr-6 text-white font-medium">
                              <div className="flex items-center gap-1">
                                <WatchButton
                                  companyId={company.id}
                                  companyName={company.name}
                                  surface="directory"
                                  variant="star"
                                  className="-my-2"
                                />
                                <Link
                                  href={companyHref(company)}
                                  className="hover:text-gold-400"
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  {company.name}
                                </Link>
                              </div>
                            </td>
                            <td className="py-4 px-6 text-slate-300 font-mono text-sm">
                              {company.ticker_symbol}
                            </td>
                            <td className="py-4 px-6">
                              <Badge
                                variant={getExchangeBadgeVariant(
                                  company.exchange,
                                )}
                                className="text-xs"
                              >
                                {company.exchange}
                              </Badge>
                            </td>
                            <td className="py-4 px-6 text-slate-300">
                              {company.project_count || 0}
                            </td>
                            <td className="py-4 px-6">
                              <InsiderActivityBadge
                                activity={company.insider_activity}
                              />
                            </td>
                            <td className="py-4 px-6 text-sm">
                              <ConvictionValue company={company} />
                            </td>
                            <td className="py-4 px-6">
                              {company.website ? (
                                <a
                                  href={company.website}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="text-gold-400 hover:text-gold-300 text-sm"
                                  onClick={(e) => e.stopPropagation()}
                                  title={`Visit ${company.name} website`}
                                  aria-label={`Visit ${company.name} website`}
                                >
                                  <svg
                                    className="w-4 h-4"
                                    fill="none"
                                    stroke="currentColor"
                                    viewBox="0 0 24 24"
                                  >
                                    <path
                                      strokeLinecap="round"
                                      strokeLinejoin="round"
                                      strokeWidth={2}
                                      d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14"
                                    />
                                  </svg>
                                </a>
                              ) : (
                                <span className="text-slate-600">—</span>
                              )}
                            </td>
                            {user?.is_superuser && (
                              <td className="py-4 px-6">
                                <button
                                  type="button"
                                  onClick={(e) =>
                                    handleDelete(company.id, company.name, e)
                                  }
                                  disabled={deletingId === company.id}
                                  className="text-red-400 hover:text-red-300 disabled:opacity-50"
                                  title="Delete company"
                                >
                                  {deletingId === company.id ? (
                                    <svg
                                      className="animate-spin w-4 h-4"
                                      fill="none"
                                      viewBox="0 0 24 24"
                                    >
                                      <circle
                                        className="opacity-25"
                                        cx="12"
                                        cy="12"
                                        r="10"
                                        stroke="currentColor"
                                        strokeWidth="4"
                                      />
                                      <path
                                        className="opacity-75"
                                        fill="currentColor"
                                        d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                                      />
                                    </svg>
                                  ) : (
                                    <svg
                                      className="w-4 h-4"
                                      fill="none"
                                      stroke="currentColor"
                                      viewBox="0 0 24 24"
                                    >
                                      <path
                                        strokeLinecap="round"
                                        strokeLinejoin="round"
                                        strokeWidth={2}
                                        d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"
                                      />
                                    </svg>
                                  )}
                                </button>
                              </td>
                            )}
                          </tr>
                        ))
                      ) : (
                        <tr>
                          <td
                            colSpan={user?.is_superuser ? 8 : 7}
                            className="py-12 text-center text-slate-400"
                          >
                            {searchQuery || selectedCommodities.length > 0
                              ? "No companies found matching your filters"
                              : "No companies found"}
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </CardContent>
            </Card>
          )}

          {/* Pagination */}
          {totalPages > 1 && (
            <div className="mt-8 flex justify-center items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                disabled={currentPage === 1}
              >
                <svg
                  className="w-4 h-4"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M15 19l-7-7 7-7"
                  />
                </svg>
              </Button>

              {/* Page numbers */}
              {Array.from({ length: totalPages }, (_, i) => i + 1)
                .filter((page) => {
                  // Show first, last, current, and adjacent pages
                  if (page === 1 || page === totalPages) return true;
                  if (Math.abs(page - currentPage) <= 1) return true;
                  return false;
                })
                .map((page, idx, arr) => {
                  const showEllipsis = idx > 0 && page - arr[idx - 1] > 1;
                  return (
                    <span key={page} className="flex items-center">
                      {showEllipsis && (
                        <span className="px-2 text-slate-500">...</span>
                      )}
                      <Button
                        variant={currentPage === page ? "primary" : "secondary"}
                        size="sm"
                        onClick={() => setCurrentPage(page)}
                        className="min-w-11"
                      >
                        {page}
                      </Button>
                    </span>
                  );
                })}

              <Button
                variant="secondary"
                size="sm"
                onClick={() =>
                  setCurrentPage((p) => Math.min(totalPages, p + 1))
                }
                disabled={currentPage === totalPages}
              >
                <svg
                  className="w-4 h-4"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M9 5l7 7-7 7"
                  />
                </svg>
              </Button>
            </div>
          )}

          {/* Page info */}
          {totalCount > 0 && (
            <div className="mt-4 text-center text-sm text-slate-400">
              Showing {(currentPage - 1) * PAGE_SIZE + 1} -{" "}
              {Math.min(currentPage * PAGE_SIZE, totalCount)} of {totalCount}{" "}
              companies
            </div>
          )}

          {/* The one that matters: paid visitors average 7-8 minutes on this
              page before leaving. This catches them after they have browsed. */}
          {!user && (
            <FreeAccountCTA
              className="mt-16"
              offer={signupOffer}
              onRegister={() => setShowRegister(true)}
              onSignIn={() => setShowLogin(true)}
            />
          )}
        </div>
      </section>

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
    </div>
  );
}

"use client";

import { useEffect, useRef, useState } from "react";
import { participationLabel, type InsiderParticipation } from "@/lib/insiders";
import {
  apiErrorMessage,
  recordToTerms,
  termsToPayload,
  type FinancingStructureRecord,
  type StructureTerms,
} from "@/lib/financing";
import { StructuresEditor } from "@/components/financing/StructuresEditor";
import Link from "next/link";
import { Card, CardContent } from "@/components/ui/Card";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import SiteHeader from "@/components/SiteHeader";
import WatchButton from "@/components/WatchButton";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import TermsMark from "@/components/financing/TermsMark";
import type { TermsMark as TermsMarkData } from "@/lib/termsMark";
import { LoginModal, RegisterModal } from "@/components/auth";
import { useAuth } from "@/contexts/AuthContext";
import { useAuthModal } from "@/contexts/AuthModalContext";
import { ApiError, apiFetch, hasStoredSession } from "@/lib/api";
import { companyHref } from "@/lib/companyUrl";

/** Thrown inside the fetch chain on a 401 so the handler below can tell
 *  "signed out" from "the request failed". */
class SignedOutError extends Error {}

interface Company {
  id: number;
  name: string;
  ticker_symbol: string;
  exchange: string;
}

interface ClosedFinancing {
  id: number;
  // The round's offering structures, editable when editing an existing row.
  structures?: FinancingStructureRecord[];
  company_id: number;
  company_slug?: string | null;
  company_name: string;
  company_ticker: string;
  company_exchange: string;
  company_logo_url: string | null;
  financing_type: string;
  financing_type_display: string;
  amount_raised_usd: number;
  price_per_share: number | null;
  shares_issued: number | null;
  has_warrants: boolean;
  warrant_strike_price: number | null;
  warrant_expiry_date: string | null;
  announced_date: string;
  closing_date: string | null;
  closed_at: string;
  press_release_url: string;
  source_news_url: string | null;
  use_of_proceeds: string;
  lead_agent: string;
  notes: string;
  insider_participation?: InsiderParticipation | null;
  /** The Unimpressed mark on this round's terms (core/terms_mark.py). */
  terms_mark?: TermsMarkData | null;
}

export default function ClosedFinancingsClient() {
  const { user, isLoading: authLoading } = useAuth();

  const [financings, setFinancings] = useState<ClosedFinancing[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);
  // The endpoint is IsAuthenticated. A visitor without a session, or whose
  // session the API rejected, gets an explanation of the page and the two
  // ways in, rather than a login modal popping open and an error line.
  const [sessionRejected, setSessionRejected] = useState(false);
  const signedOut = sessionRejected || (!authLoading && !user);

  // Filters and sorting
  const [sortBy, setSortBy] = useState<string>("closed_at");
  const [sortOrder, setSortOrder] = useState<string>("desc");
  const [financingType, setFinancingType] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState<string>("");

  // Add/Edit Financing Modal (superuser only)
  const [showAddModal, setShowAddModal] = useState(false);
  const [editingFinancing, setEditingFinancing] =
    useState<ClosedFinancing | null>(null);
  // The round's structures, editable alongside the flat columns when
  // editing an existing row.
  const [structureTerms, setStructureTerms] = useState<StructureTerms[]>([]);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [companiesLoading, setCompaniesLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formData, setFormData] = useState({
    company_id: "",
    financing_type: "private_placement",
    amount_raised_usd: "",
    price_per_share: "",
    shares_issued: "",
    has_warrants: false,
    warrant_strike_price: "",
    warrant_expiry_date: "",
    announced_date: "",
    closing_date: "",
    lead_agent: "",
    use_of_proceeds: "",
    press_release_url: "",
    notes: "",
  });

  // Monotonic request counter: a slow earlier response must not overwrite
  // the result of a later filter change; only the newest request writes state.
  const fetchSeq = useRef(0);

  // A sort or filter change shows the spinner in the same render; the
  // effect below only starts the request (the page starts loading).
  const fetchKey = `${sortBy}|${sortOrder}|${financingType}`;
  const [fetchedKey, setFetchedKey] = useState(fetchKey);
  if (fetchedKey !== fetchKey) {
    setFetchedKey(fetchKey);
    setLoading(true);
  }

  // The request itself: state is set only in its handlers.
  // reloadClosedFinancings() below adds the spinner for a refetch.
  const fetchClosedFinancings = () => {
    const seq = ++fetchSeq.current;

    const params = new URLSearchParams();
    params.append("sort_by", sortBy);
    params.append("sort_order", sortOrder);
    if (financingType) {
      params.append("financing_type", financingType);
    }

    // apiFetch attaches the stored session token and refreshes it on a
    // 401; a direct fetch here went dark an hour after sign-in.
    return apiFetch<{ results?: ClosedFinancing[] }>(
      `/closed-financings/?${params.toString()}`,
    )
      .catch((err: unknown) => {
        if (err instanceof ApiError && err.status === 401) {
          throw new SignedOutError();
        }
        throw new Error("Failed to fetch closed financings");
      })
      .then((data) => {
        if (seq !== fetchSeq.current) return; // stale response
        setFinancings(data.results || []);
        setError(null);
      })
      .catch((err) => {
        if (seq !== fetchSeq.current) return;
        if (err instanceof SignedOutError) {
          setSessionRejected(true);
          return;
        }
        setError(
          err instanceof Error
            ? err.message
            : "Failed to load closed financings",
        );
      })
      .finally(() => {
        if (seq === fetchSeq.current) setLoading(false);
      });
  };

  const reloadClosedFinancings = () => {
    setLoading(true);
    return fetchClosedFinancings();
  };

  useEffect(() => {
    // No stored session: the request can only 401, and the signed-out
    // panel renders from AuthContext alone.
    if (!hasStoredSession()) return;
    fetchClosedFinancings();
    // fetchClosedFinancings is recreated every render; it reads only these three filters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sortBy, sortOrder, financingType]);

  const fetchCompanies = async () => {
    try {
      setCompaniesLoading(true);
      // Follow pagination: a single unpaged fetch returned only the first 50
      // of ~390 companies, so most were simply absent from the dropdown
      const all: Company[] = [];
      let page: number | null = 1;
      while (page) {
        let data: Company[] | { results?: Company[]; next?: string | null };
        try {
          data = await apiFetch(`/companies/?page=${page}&page_size=100`);
        } catch {
          break;
        }
        if (Array.isArray(data)) {
          all.push(...data);
          break;
        }
        all.push(...(data.results || []));
        page = data.next ? page + 1 : null;
      }
      setCompanies(all);
    } catch (err) {
      console.error("Failed to fetch companies:", err);
    } finally {
      setCompaniesLoading(false);
    }
  };

  const handleOpenAddModal = () => {
    if (companies.length === 0) {
      fetchCompanies();
    }
    // A new round is recorded through the wizard, which builds its own
    // structures; this form creates the flat record only.
    setStructureTerms([]);
    setShowAddModal(true);
  };

  const handleCloseAddModal = () => {
    setShowAddModal(false);
    setEditingFinancing(null);
    setStructureTerms([]);
    setFormData({
      company_id: "",
      financing_type: "private_placement",
      amount_raised_usd: "",
      price_per_share: "",
      shares_issued: "",
      has_warrants: false,
      warrant_strike_price: "",
      warrant_expiry_date: "",
      announced_date: "",
      closing_date: "",
      lead_agent: "",
      use_of_proceeds: "",
      press_release_url: "",
      notes: "",
    });
  };

  const handleOpenEditModal = (financing: ClosedFinancing) => {
    setEditingFinancing(financing);
    setStructureTerms((financing.structures ?? []).map(recordToTerms));
    setFormData({
      company_id: String(financing.company_id),
      financing_type: financing.financing_type,
      amount_raised_usd: String(financing.amount_raised_usd),
      price_per_share: financing.price_per_share
        ? String(financing.price_per_share)
        : "",
      shares_issued: financing.shares_issued
        ? String(financing.shares_issued)
        : "",
      has_warrants: financing.has_warrants,
      warrant_strike_price: financing.warrant_strike_price
        ? String(financing.warrant_strike_price)
        : "",
      warrant_expiry_date: financing.warrant_expiry_date || "",
      announced_date: financing.announced_date || "",
      closing_date: financing.closing_date || "",
      lead_agent: financing.lead_agent || "",
      use_of_proceeds: financing.use_of_proceeds || "",
      press_release_url: financing.press_release_url || "",
      // Prefill from the record — the hardcoded "" here (plus a payload that
      // always sends notes) silently ERASED the stored notes on every edit
      notes: financing.notes || "",
    });
    setShowAddModal(true);
  };

  const handleSubmitFinancing = async (e: React.FormEvent) => {
    e.preventDefault();

    // For create mode, company is required; for edit mode, it's already set
    if (!editingFinancing && !formData.company_id) {
      alert("Please select a company");
      return;
    }
    if (!formData.amount_raised_usd || !formData.closing_date) {
      alert("Please fill in required fields: Amount Raised and Closing Date");
      return;
    }

    try {
      setSubmitting(true);

      const payload = {
        company_id: parseInt(formData.company_id),
        financing_type: formData.financing_type,
        amount_raised_usd: parseFloat(formData.amount_raised_usd),
        price_per_share: formData.price_per_share
          ? parseFloat(formData.price_per_share)
          : null,
        shares_issued: formData.shares_issued
          ? parseInt(formData.shares_issued)
          : null,
        has_warrants: formData.has_warrants,
        warrant_strike_price: formData.warrant_strike_price
          ? parseFloat(formData.warrant_strike_price)
          : null,
        warrant_expiry_date: formData.warrant_expiry_date || null,
        announced_date: formData.announced_date || null,
        closing_date: formData.closing_date,
        lead_agent: formData.lead_agent,
        use_of_proceeds: formData.use_of_proceeds,
        press_release_url: formData.press_release_url,
        notes: formData.notes,
        // Only when editing a round that has them: the create path here
        // writes the flat record and leaves structures to the wizard.
        ...(editingFinancing && structureTerms.length
          ? { structures: termsToPayload(structureTerms) }
          : {}),
      };

      // Update the existing financing (PUT) or create a new one (POST).
      let data: { financing?: { company_name?: string } };
      try {
        data = await apiFetch(
          editingFinancing
            ? `/closed-financings/${editingFinancing.id}/update/`
            : `/closed-financings/create/`,
          {
            method: editingFinancing ? "PUT" : "POST",
            body: JSON.stringify(payload),
          },
        );
      } catch (err) {
        if (!(err instanceof ApiError)) throw err;
        // The lifecycle returns {error: 'validation', detail: {field: msg}};
        // reading .error alone showed the bare word "validation".
        throw new Error(
          apiErrorMessage(
            err.body,
            `Failed to ${editingFinancing ? "update" : "create"} financing`,
          ),
        );
      }

      alert(
        `Financing ${editingFinancing ? "updated" : "created"} successfully for ${data.financing?.company_name || "company"}`,
      );
      handleCloseAddModal();
      reloadClosedFinancings();
    } catch (err) {
      alert(
        err instanceof Error
          ? err.message
          : `Failed to ${editingFinancing ? "update" : "create"} financing`,
      );
    } finally {
      setSubmitting(false);
    }
  };

  const formatCurrency = (amount: number) => {
    return new Intl.NumberFormat("en-CA", {
      style: "currency",
      currency: "CAD",
      minimumFractionDigits: 0,
      maximumFractionDigits: 0,
    }).format(amount);
  };

  const formatDate = (dateString: string) => {
    // "YYYY-MM-DD" parses as UTC midnight and displayed the PREVIOUS day in
    // EST — materially wrong for closing dates; parse as local instead
    const local = /^\d{4}-\d{2}-\d{2}$/.test(dateString)
      ? `${dateString}T00:00:00`
      : dateString;
    return new Date(local).toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
    });
  };

  const filteredFinancings = financings.filter((f) => {
    if (!searchQuery) return true;
    const query = searchQuery.toLowerCase();
    return (
      f.company_name.toLowerCase().includes(query) ||
      f.company_ticker.toLowerCase().includes(query) ||
      f.financing_type_display.toLowerCase().includes(query)
    );
  });

  // Aligned to Financing.FINANCING_TYPES — the old best_efforts/ipo values
  // exist on no record, so those filter options always returned nothing
  const financingTypes = [
    { value: "", label: "All Types" },
    { value: "private_placement", label: "Private Placement" },
    { value: "bought_deal", label: "Bought Deal" },
    // flow_through is a structure kind since migration 0085, not a type
    { value: "rights_offering", label: "Rights Offering" },
    { value: "warrant_exercise", label: "Warrant Exercise" },
    { value: "debt", label: "Debt Financing" },
    { value: "royalty_stream", label: "Royalty/Stream" },
    { value: "other", label: "Other" },
  ];

  // `contents`, not a box: the route renders server content after this
  // component (a directory index, the profile's facts, the glossary's term
  // list), and a sticky header's containing block is its parent, so a
  // wrapper that ended there took the header off the screen below it
  // (2026-12-03). <body> paints the slate-900 background.
  return (
    <div className="contents">
      {/* Navigation */}
      <SiteHeader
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

      {/* Hero Section */}
      <section className="relative py-12 px-4 sm:px-6 lg:px-8">
        <div className="absolute inset-0 bg-gradient-to-b from-slate-900 via-slate-900 to-slate-800 opacity-50"></div>
        <div
          className="absolute inset-0"
          style={{
            backgroundImage:
              "radial-gradient(circle at 50% 50%, rgba(212, 161, 42, 0.1) 0%, transparent 50%)",
          }}
        ></div>

        <div className="relative max-w-7xl mx-auto text-center">
          <Badge variant="gold" className="mb-4">
            Recently Closed
          </Badge>
          <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold mb-4 text-gold-400 leading-tight tracking-tight italic">
            Closed Financings
          </h1>
          <p className="text-lg text-slate-300 max-w-2xl mx-auto mb-3">
            Browse recently closed financing rounds from junior mining companies
          </p>
          <p className="text-sm text-slate-400 max-w-2xl mx-auto mb-6">
            New to mining financings? Read our guide on{" "}
            <Link
              href="/guides/how-junior-mining-companies-raise-money"
              className="text-gold-400 hover:underline"
            >
              How Junior Mining Companies Raise Money
            </Link>{" "}
            — covers private placements, bought deals, flow-through shares,
            warrants, and the dilution math.
          </p>
          <nav
            aria-label="Other financing pages"
            className="flex flex-wrap justify-center gap-x-6 text-sm mb-4"
          >
            <Link
              href="/open-financings"
              className="inline-flex min-h-11 items-center text-gold-400 hover:underline"
            >
              Open Financings →
            </Link>
            <Link
              href="/reports/financings"
              className="inline-flex min-h-11 items-center text-gold-400 hover:underline"
            >
              Weekly Financing Roundup →
            </Link>
          </nav>
          {user?.is_superuser && (
            <Button variant="primary" size="lg" onClick={handleOpenAddModal}>
              + Add Past Financing
            </Button>
          )}
        </div>
      </section>

      {/* Filters Section (nothing to filter while signed out) */}
      {!signedOut && (
        <section className="py-6 px-4 sm:px-6 lg:px-8 border-b border-slate-800">
          <div className="max-w-7xl mx-auto">
            <div className="flex flex-col md:flex-row gap-4 items-start md:items-center justify-between">
              {/* Search */}
              <div className="flex-1 max-w-md">
                <input
                  type="text"
                  placeholder="Search by company name or ticker..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="w-full px-4 py-2 bg-slate-800 border border-slate-700 rounded-lg text-white placeholder-slate-500 focus:outline-none focus:border-gold-400"
                />
              </div>

              {/* Filters */}
              <div className="flex flex-wrap gap-3">
                {/* Financing Type Filter */}
                <select
                  value={financingType}
                  onChange={(e) => setFinancingType(e.target.value)}
                  className="px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-white focus:outline-none focus:border-gold-400"
                >
                  {financingTypes.map((type) => (
                    <option key={type.value} value={type.value}>
                      {type.label}
                    </option>
                  ))}
                </select>

                {/* Sort By */}
                <select
                  value={sortBy}
                  onChange={(e) => setSortBy(e.target.value)}
                  className="px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-white focus:outline-none focus:border-gold-400"
                >
                  <option value="closed_at">Date Closed</option>
                  {/* Values the backend sort map actually knows — the old
                    amount_raised_usd / company_name values silently fell
                    back to date ordering */}
                  <option value="amount">Amount Raised</option>
                  <option value="company">Company Name</option>
                </select>

                {/* Sort Order */}
                <button
                  onClick={() =>
                    setSortOrder(sortOrder === "asc" ? "desc" : "asc")
                  }
                  className="px-3 py-2 bg-slate-800 border border-slate-700 rounded-lg text-white hover:bg-slate-700 focus:outline-none focus:border-gold-400 flex items-center gap-2"
                >
                  {sortOrder === "desc" ? (
                    <>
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
                          d="M3 4h13M3 8h9m-9 4h6m4 0l4-4m0 0l4 4m-4-4v12"
                        />
                      </svg>
                      Newest First
                    </>
                  ) : (
                    <>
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
                          d="M3 4h13M3 8h9m-9 4h9m5-4v12m0 0l-4-4m4 4l4-4"
                        />
                      </svg>
                      Oldest First
                    </>
                  )}
                </button>
              </div>
            </div>
          </div>
        </section>
      )}

      {/* Main Content */}
      <section className="py-8 px-4 sm:px-6 lg:px-8">
        <div className="max-w-7xl mx-auto">
          {signedOut ? (
            <SignedOutPanel />
          ) : loading ? (
            <div className="flex items-center justify-center py-12">
              <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-gold-400"></div>
            </div>
          ) : error ? (
            <Card variant="glass-card" className="max-w-md mx-auto">
              <CardContent className="p-6 text-center">
                <svg
                  className="w-12 h-12 mx-auto text-red-400 mb-4"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"
                  />
                </svg>
                <p className="text-red-400 mb-4">{error}</p>
                {/* A 401 goes to the signed-out panel, so this is a failed
                    request, not a missing session. */}
                <Button
                  variant="primary"
                  onClick={() => void reloadClosedFinancings()}
                >
                  Try again
                </Button>
              </CardContent>
            </Card>
          ) : filteredFinancings.length === 0 ? (
            <Card variant="glass-card" className="max-w-md mx-auto">
              <CardContent className="p-12 text-center">
                <svg
                  className="w-16 h-16 mx-auto text-slate-600 mb-4"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={1.5}
                    d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
                  />
                </svg>
                <h2 className="text-xl font-semibold text-white mb-2">
                  No Closed Financings
                </h2>
                <p className="text-slate-400">
                  {searchQuery
                    ? "No financings match your search criteria."
                    : "No closed financings have been recorded yet."}
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="space-y-4">
              {/* Results count */}
              <p className="text-sm text-slate-400 mb-4">
                Showing {filteredFinancings.length} closed financing
                {filteredFinancings.length !== 1 ? "s" : ""}
              </p>

              {/* Financing Cards */}
              {filteredFinancings.map((financing) => (
                <Card
                  key={financing.id}
                  variant="glass-card"
                  className="hover:border-gold-500/30 transition-all"
                >
                  <CardContent className="p-6">
                    <div className="flex flex-col lg:flex-row gap-6">
                      {/* Company Info */}
                      <div className="flex items-start gap-4 flex-1">
                        {financing.company_logo_url ? (
                          // eslint-disable-next-line @next/next/no-img-element -- external/dynamic host, not in remotePatterns
                          <img
                            src={financing.company_logo_url}
                            alt={financing.company_name}
                            className="w-14 h-14 rounded-lg object-contain bg-white p-1.5"
                          />
                        ) : (
                          <div className="w-14 h-14 rounded-lg bg-gradient-to-br from-gold-500/20 to-copper-500/20 flex items-center justify-center">
                            <span className="text-xl font-bold text-gold-400">
                              {financing.company_name.charAt(0)}
                            </span>
                          </div>
                        )}
                        <div className="flex-1">
                          {/* Wraps, so on a phone the badge and star drop
                              under a long name instead of squeezing it. */}
                          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 mb-1">
                            <Link
                              href={companyHref({
                                id: financing.company_id,
                                slug: financing.company_slug,
                              })}
                              className="text-lg font-semibold text-white hover:text-gold-400 transition-colors"
                            >
                              {financing.company_name}
                            </Link>
                            <Badge variant="copper" className="text-xs">
                              {financing.company_exchange}:
                              {financing.company_ticker}
                            </Badge>
                            <WatchButton
                              companyId={financing.company_id}
                              companyName={financing.company_name}
                              surface="financings"
                              watchNote="its upsize, tranches and closing come in your briefing and alerts"
                              variant="star"
                              className="-my-2"
                            />
                          </div>
                          <div className="flex items-center gap-2 mb-2">
                            <Badge variant="gold">
                              {financing.financing_type_display}
                            </Badge>
                            {financing.has_warrants && (
                              <Badge variant="slate">With Warrants</Badge>
                            )}
                            <TermsMark
                              mark={financing.terms_mark}
                              surface="closed_financings"
                              className="-my-2"
                            />
                          </div>
                          {financing.use_of_proceeds && (
                            <p className="text-sm text-slate-400 line-clamp-2">
                              {financing.use_of_proceeds}
                            </p>
                          )}
                          <div className="mt-3">
                            <AskSocratesLink
                              question={closedFinancingQuestion(
                                financing,
                                formatCurrency,
                              )}
                              companyId={financing.company_id}
                              companyName={financing.company_name}
                              via="financing_row"
                            />
                          </div>
                        </div>
                      </div>

                      {/* Financing Details */}
                      <div className="flex flex-col sm:flex-row lg:flex-col gap-4 lg:min-w-[200px] lg:text-right">
                        <div>
                          <p className="text-2xl font-bold text-gold-400">
                            {formatCurrency(financing.amount_raised_usd)}
                          </p>
                          <p className="text-xs text-slate-500">
                            Amount Raised
                          </p>
                        </div>
                        <div className="flex flex-col sm:flex-row lg:flex-col gap-2 text-sm">
                          {financing.price_per_share && (
                            <div>
                              <span className="text-slate-500">Price: </span>
                              <span className="text-white">
                                ${Number(financing.price_per_share).toFixed(3)}
                              </span>
                            </div>
                          )}
                          {financing.closing_date && (
                            <div>
                              <span className="text-slate-500">Closed: </span>
                              <span className="text-white">
                                {formatDate(financing.closing_date)}
                              </span>
                            </div>
                          )}
                          {financing.insider_participation && (
                            <div
                              className="text-gold-300"
                              title="From SEDI placement filings; Canadian dollars"
                            >
                              {participationLabel(
                                financing.insider_participation,
                              )}
                            </div>
                          )}
                        </div>
                      </div>

                      {/* Actions */}
                      <div className="flex flex-row lg:flex-col gap-2 lg:justify-start">
                        <Link
                          href={companyHref({
                            id: financing.company_id,
                            slug: financing.company_slug,
                          })}
                        >
                          <Button
                            variant="secondary"
                            size="sm"
                            className="w-full"
                          >
                            View Company
                          </Button>
                        </Link>
                        {/* source_news_url covers flag-created rounds whose
                            press link lives on the news release */}
                        {(financing.press_release_url ||
                          financing.source_news_url) && (
                          <a
                            href={
                              financing.press_release_url ||
                              financing.source_news_url ||
                              undefined
                            }
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            <Button
                              variant="ghost"
                              size="sm"
                              className="w-full text-gold-400"
                            >
                              Press Release
                            </Button>
                          </a>
                        )}
                        {user?.is_superuser && (
                          <Button
                            variant="ghost"
                            size="sm"
                            className="w-full text-slate-400 hover:text-gold-400"
                            onClick={() => handleOpenEditModal(financing)}
                          >
                            Edit
                          </Button>
                        )}
                      </div>
                    </div>

                    {/* Warrant Details (if applicable) */}
                    {financing.has_warrants &&
                      (financing.warrant_strike_price ||
                        financing.warrant_expiry_date) && (
                        <div className="mt-4 pt-4 border-t border-slate-700">
                          <div className="flex items-center gap-4 text-sm">
                            <span className="text-slate-500">
                              Warrant Details:
                            </span>
                            {financing.warrant_strike_price && (
                              <span className="text-white">
                                Strike $
                                {Number(financing.warrant_strike_price).toFixed(
                                  3,
                                )}
                              </span>
                            )}
                            {financing.warrant_expiry_date && (
                              <span className="text-white">
                                Expires{" "}
                                {formatDate(financing.warrant_expiry_date)}
                              </span>
                            )}
                          </div>
                        </div>
                      )}
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </div>
      </section>

      {/* Add/Edit Financing Modal */}
      {showAddModal && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center p-4 z-50 overflow-y-auto">
          <div className="bg-slate-800 rounded-lg p-6 max-w-2xl w-full my-8 max-h-[90dvh] overflow-y-auto">
            <h2 className="text-xl font-bold text-slate-100 mb-4">
              {editingFinancing ? "Edit Financing" : "Add Past Financing"}
            </h2>
            <p className="text-slate-400 mb-6">
              {editingFinancing
                ? `Editing financing for ${editingFinancing.company_name}`
                : "Manually add a historical financing that has already closed."}
            </p>

            <form onSubmit={handleSubmitFinancing} className="space-y-4">
              {/* Company Selection */}
              <div>
                <label
                  htmlFor="company_id"
                  className="block text-sm font-medium text-slate-300 mb-1"
                >
                  Company <span className="text-red-400">*</span>
                </label>
                {editingFinancing ? (
                  <div className="w-full bg-slate-900/50 border border-slate-700 rounded-lg px-3 py-2 text-slate-300">
                    {editingFinancing.company_name} (
                    {editingFinancing.company_exchange}:
                    {editingFinancing.company_ticker})
                  </div>
                ) : (
                  <select
                    id="company_id"
                    value={formData.company_id}
                    onChange={(e) =>
                      setFormData({ ...formData, company_id: e.target.value })
                    }
                    className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                    required
                  >
                    <option value="">Select a company...</option>
                    {companiesLoading ? (
                      <option disabled>Loading companies...</option>
                    ) : (
                      companies.map((company) => (
                        <option key={company.id} value={company.id}>
                          {company.name} ({company.exchange}:
                          {company.ticker_symbol})
                        </option>
                      ))
                    )}
                  </select>
                )}
              </div>

              {/* Financing Type */}
              <div>
                <label
                  htmlFor="financing_type"
                  className="block text-sm font-medium text-slate-300 mb-1"
                >
                  Financing Type <span className="text-red-400">*</span>
                </label>
                <select
                  id="financing_type"
                  value={formData.financing_type}
                  onChange={(e) =>
                    setFormData({ ...formData, financing_type: e.target.value })
                  }
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                  required
                >
                  {financingTypes
                    .filter((t) => t.value)
                    .map((type) => (
                      <option key={type.value} value={type.value}>
                        {type.label}
                      </option>
                    ))}
                </select>
              </div>

              {/* Amount and Price Row */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label
                    htmlFor="amount_raised_usd"
                    className="block text-sm font-medium text-slate-300 mb-1"
                  >
                    Amount Raised (CAD) <span className="text-red-400">*</span>
                  </label>
                  <input
                    type="number"
                    id="amount_raised_usd"
                    value={formData.amount_raised_usd}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        amount_raised_usd: e.target.value,
                      })
                    }
                    className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                    placeholder="5000000"
                    required
                  />
                </div>
                <div>
                  <label
                    htmlFor="price_per_share"
                    className="block text-sm font-medium text-slate-300 mb-1"
                  >
                    Price Per Share
                  </label>
                  <input
                    type="number"
                    id="price_per_share"
                    step="0.001"
                    value={formData.price_per_share}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        price_per_share: e.target.value,
                      })
                    }
                    className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                    placeholder="0.15"
                  />
                </div>
              </div>

              {/* Shares Issued */}
              <div>
                <label
                  htmlFor="shares_issued"
                  className="block text-sm font-medium text-slate-300 mb-1"
                >
                  Shares Issued
                </label>
                <input
                  type="number"
                  id="shares_issued"
                  value={formData.shares_issued}
                  onChange={(e) =>
                    setFormData({ ...formData, shares_issued: e.target.value })
                  }
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                  placeholder="33333333"
                />
              </div>

              {/* Warrant Checkbox */}
              <div className="flex items-center gap-2">
                <input
                  type="checkbox"
                  id="has_warrants"
                  checked={formData.has_warrants}
                  onChange={(e) =>
                    setFormData({ ...formData, has_warrants: e.target.checked })
                  }
                  className="w-4 h-4 rounded border-slate-700 bg-slate-900 text-gold-500 focus:ring-gold-500"
                />
                <label
                  htmlFor="has_warrants"
                  className="text-sm font-medium text-slate-300"
                >
                  Includes Warrants
                </label>
              </div>

              {/* Warrant Details (conditional) */}
              {formData.has_warrants && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pl-6 border-l-2 border-gold-500/30">
                  <div>
                    <label
                      htmlFor="warrant_strike_price"
                      className="block text-sm font-medium text-slate-300 mb-1"
                    >
                      Warrant Strike Price
                    </label>
                    <input
                      type="number"
                      id="warrant_strike_price"
                      step="0.001"
                      value={formData.warrant_strike_price}
                      onChange={(e) =>
                        setFormData({
                          ...formData,
                          warrant_strike_price: e.target.value,
                        })
                      }
                      className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                      placeholder="0.20"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="warrant_expiry_date"
                      className="block text-sm font-medium text-slate-300 mb-1"
                    >
                      Warrant Expiry Date
                    </label>
                    <input
                      type="date"
                      id="warrant_expiry_date"
                      value={formData.warrant_expiry_date}
                      onChange={(e) =>
                        setFormData({
                          ...formData,
                          warrant_expiry_date: e.target.value,
                        })
                      }
                      className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                    />
                  </div>
                </div>
              )}

              {/* Dates Row */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label
                    htmlFor="announced_date"
                    className="block text-sm font-medium text-slate-300 mb-1"
                  >
                    Announced Date
                  </label>
                  <input
                    type="date"
                    id="announced_date"
                    value={formData.announced_date}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        announced_date: e.target.value,
                      })
                    }
                    className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                  />
                </div>
                <div>
                  <label
                    htmlFor="closing_date"
                    className="block text-sm font-medium text-slate-300 mb-1"
                  >
                    Closing Date <span className="text-red-400">*</span>
                  </label>
                  <input
                    type="date"
                    id="closing_date"
                    value={formData.closing_date}
                    onChange={(e) =>
                      setFormData({ ...formData, closing_date: e.target.value })
                    }
                    className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                    required
                  />
                </div>
              </div>

              {/* Lead Agent */}
              <div>
                <label
                  htmlFor="lead_agent"
                  className="block text-sm font-medium text-slate-300 mb-1"
                >
                  Lead Agent
                </label>
                <input
                  type="text"
                  id="lead_agent"
                  value={formData.lead_agent}
                  onChange={(e) =>
                    setFormData({ ...formData, lead_agent: e.target.value })
                  }
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                  placeholder="e.g., Canaccord Genuity"
                />
              </div>

              {/* Use of Proceeds */}
              <div>
                <label
                  htmlFor="use_of_proceeds"
                  className="block text-sm font-medium text-slate-300 mb-1"
                >
                  Use of Proceeds
                </label>
                <textarea
                  id="use_of_proceeds"
                  value={formData.use_of_proceeds}
                  onChange={(e) =>
                    setFormData({
                      ...formData,
                      use_of_proceeds: e.target.value,
                    })
                  }
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                  rows={2}
                  placeholder="Exploration activities, working capital..."
                />
              </div>

              {/* Press Release URL */}
              <div>
                <label
                  htmlFor="press_release_url"
                  className="block text-sm font-medium text-slate-300 mb-1"
                >
                  Press Release URL
                </label>
                <input
                  type="url"
                  id="press_release_url"
                  value={formData.press_release_url}
                  onChange={(e) =>
                    setFormData({
                      ...formData,
                      press_release_url: e.target.value,
                    })
                  }
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                  placeholder="https://..."
                />
              </div>

              {/* Notes */}
              <div>
                <label
                  htmlFor="notes"
                  className="block text-sm font-medium text-slate-300 mb-1"
                >
                  Notes
                </label>
                <textarea
                  id="notes"
                  value={formData.notes}
                  onChange={(e) =>
                    setFormData({ ...formData, notes: e.target.value })
                  }
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 focus:outline-none focus:border-gold-400"
                  rows={2}
                  placeholder="Optional notes..."
                />
              </div>

              {editingFinancing && (
                <StructuresEditor
                  terms={structureTerms}
                  onChange={setStructureTerms}
                  amount={formData.amount_raised_usd}
                  minimum={
                    (editingFinancing.structures?.length ?? 0) > 0 ? 1 : 0
                  }
                  disabled={submitting}
                />
              )}

              {/* Buttons */}
              <div className="flex gap-3 pt-4">
                <Button
                  type="submit"
                  variant="primary"
                  disabled={submitting}
                  className="flex-1"
                >
                  {submitting
                    ? editingFinancing
                      ? "Updating..."
                      : "Creating..."
                    : editingFinancing
                      ? "Update Financing"
                      : "Create Financing"}
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={handleCloseAddModal}
                  disabled={submitting}
                >
                  Cancel
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Footer */}
      <footer className="py-8 px-4 border-t border-slate-800 mt-12">
        <div className="max-w-7xl mx-auto text-center text-slate-400 text-sm">
          <p>
            &copy; {new Date().getFullYear()} Junior Mining Intelligence. All
            rights reserved.
          </p>
        </div>
      </footer>
    </div>
  );
}

/** The spec's question plus the round itself: it lands on /ask-socrates
 *  with no card beside it, so "these terms" has to carry them. */
function closedFinancingQuestion(
  f: ClosedFinancing,
  formatCurrency: (amount: number) => string,
): string {
  const terms = [
    f.financing_type_display,
    f.amount_raised_usd ? formatCurrency(f.amount_raised_usd) : null,
    f.price_per_share
      ? `at $${Number(f.price_per_share).toFixed(3)} a share`
      : null,
    f.has_warrants ? "with warrants" : null,
    f.closing_date ? `closed ${f.closing_date}` : null,
  ]
    .filter(Boolean)
    .join(", ");
  return `How do these terms compare with ${f.company_name}'s previous raises? The round: ${terms}.`;
}

/** What a signed-out visitor sees in place of the list: what the page
 *  holds, that it takes a free account, and both ways in. */
function SignedOutPanel() {
  const { openLogin, openRegister } = useAuthModal();
  return (
    <Card variant="glass-card" className="max-w-2xl mx-auto">
      <CardContent className="p-6 sm:p-8 text-center">
        <h2 className="text-xl font-semibold text-white mb-3">
          Closed financings need a free account
        </h2>
        <p className="text-slate-300 mb-3">
          This page lists the rounds junior mining companies have closed: the
          amount raised, the price per share, warrant strike and expiry, the
          closing date, what the money is for, how much the company&apos;s own
          insiders took up according to their SEDI filings, and a link to each
          press release.
        </p>
        <p className="text-sm text-slate-400 mb-6">
          Sign in to see the list, or create a free account.
        </p>
        <div className="flex flex-col sm:flex-row justify-center gap-3">
          <Button variant="primary" onClick={openRegister}>
            Create a free account
          </Button>
          <Button variant="secondary" onClick={openLogin}>
            Sign in
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

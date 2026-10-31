"use client";

import { useState, useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Modal } from "@/components/ui/Modal";
import SiteHeader from "@/components/SiteHeader";
import { LoginModal, RegisterModal } from "@/components/auth";
import { useAuth } from "@/contexts/AuthContext";
import DailyBriefing from "@/components/dashboard/DailyBriefing";
import { PropertyListingListItem } from "@/types/property";
import { accessRequestAPI } from "@/lib/api";
import type { CompanyAccessRequest } from "@/types/api";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
// Base URL for Django admin (strip /api suffix if present)
const ADMIN_BASE_URL = API_URL.replace(/\/api\/?$/, "");

interface DashboardStats {
  totalListings: number;
  activeListings: number;
  totalViews: number;
  totalInquiries: number;
  pendingInquiries: number;
  watchlistCount: number;
}

interface RecentInquiry {
  id: number;
  listing_title: string;
  listing_slug: string;
  inquiry_type_display: string;
  status: string;
  status_display: string;
  subject: string;
  created_at: string;
  is_received: boolean;
}

/** The inquiries endpoint's row as this page reads it (nested listing optional). */
interface RawInquiry {
  id: number;
  listing?: { title?: string; slug?: string; prospector_id?: number } | null;
  inquiry_type: string;
  inquiry_type_display?: string;
  status: string;
  status_display?: string;
  subject: string;
  created_at: string;
}

interface NewsScrapeJob {
  // POST /news/scrape/ creates the NewsScrapeJob row and returns its id;
  // null only on the legacy `status: queued` answer, found via findQueuedJob.
  id: number | null;
  status: string;
  is_scheduled: boolean;
  triggered_by: string;
  articles_new: number;
  created_at: string;
  completed_at: string | null;
}

export default function DashboardPage() {
  const router = useRouter();
  const { user, accessToken, isLoading: authLoading } = useAuth();
  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);

  const [stats, setStats] = useState<DashboardStats>({
    totalListings: 0,
    activeListings: 0,
    totalViews: 0,
    totalInquiries: 0,
    pendingInquiries: 0,
    watchlistCount: 0,
  });
  const [recentListings, setRecentListings] = useState<
    PropertyListingListItem[]
  >([]);
  const [recentInquiries, setRecentInquiries] = useState<RecentInquiry[]>([]);
  const [loading, setLoading] = useState(true);

  // News scraping state
  // Stockhouse Bullboard / CEO.CA snippets (superuser): fetched on demand,
  // copied by hand. One modal serves both; `bullboardSite` picks the format.
  const [bullboardOpen, setBullboardOpen] = useState(false);
  const [bullboardSite, setBullboardSite] = useState<"stockhouse" | "ceoca">(
    "stockhouse",
  );
  const [bullboardText, setBullboardText] = useState("");
  const [bullboardWeek, setBullboardWeek] = useState("");
  const [bullboardLoading, setBullboardLoading] = useState(false);
  const [bullboardError, setBullboardError] = useState<string | null>(null);
  const [bullboardCopied, setBullboardCopied] = useState(false);

  const openBullboardSnippets = async (
    site: "stockhouse" | "ceoca" = "stockhouse",
  ) => {
    if (!accessToken || !user?.is_superuser) return;
    setBullboardSite(site);
    setBullboardText("");
    setBullboardOpen(true);
    setBullboardLoading(true);
    setBullboardError(null);
    setBullboardCopied(false);
    try {
      const res = await fetch(
        `${API_URL}/admin/bullboard-snippets/?limit=15&site=${site}`,
        {
          headers: { Authorization: `Bearer ${accessToken}` },
        },
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setBullboardText(data.markdown || "");
      setBullboardWeek(data.week_ending || "");
    } catch (err) {
      setBullboardError(
        err instanceof Error ? err.message : "Failed to load snippets",
      );
    } finally {
      setBullboardLoading(false);
    }
  };

  const copyBullboardSnippets = async () => {
    try {
      await navigator.clipboard.writeText(bullboardText);
      setBullboardCopied(true);
      setTimeout(() => setBullboardCopied(false), 2000);
    } catch {
      setBullboardError("Copy failed; select the text and copy it manually.");
    }
  };

  // Reddit weekly text post (superuser): title, body and the comment that
  // carries the link, each copied separately.
  const [redditOpen, setRedditOpen] = useState(false);
  const [redditPost, setRedditPost] = useState<{
    title: string;
    body: string;
    comment: string;
    week_ending: string;
  } | null>(null);
  const [redditLoading, setRedditLoading] = useState(false);
  const [redditError, setRedditError] = useState<string | null>(null);
  const [redditCopied, setRedditCopied] = useState<string | null>(null);

  const openRedditPost = async () => {
    if (!accessToken || !user?.is_superuser) return;
    setRedditOpen(true);
    setRedditLoading(true);
    setRedditError(null);
    setRedditCopied(null);
    try {
      const res = await fetch(`${API_URL}/admin/reddit-post/`, {
        headers: { Authorization: `Bearer ${accessToken}` },
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setRedditPost(data);
    } catch (err) {
      setRedditError(
        err instanceof Error ? err.message : "Failed to load post",
      );
    } finally {
      setRedditLoading(false);
    }
  };

  const copyReddit = async (field: "title" | "body" | "comment") => {
    if (!redditPost) return;
    try {
      await navigator.clipboard.writeText(redditPost[field]);
      setRedditCopied(field);
      setTimeout(() => setRedditCopied(null), 2000);
    } catch {
      setRedditError("Copy failed; select the text and copy it manually.");
    }
  };

  const [scrapeJob, setScrapeJob] = useState<NewsScrapeJob | null>(null);
  const [scrapeLoading, setScrapeLoading] = useState(false);
  const [scrapeError, setScrapeError] = useState<string | null>(null);
  const pollActiveRef = useRef(true);
  useEffect(() => {
    pollActiveRef.current = true;
    return () => {
      pollActiveRef.current = false;
    };
  }, []);

  // Company access requests state (for superusers)
  const [pendingAccessRequests, setPendingAccessRequests] = useState<
    CompanyAccessRequest[]
  >([]);
  const [accessRequestsLoading, setAccessRequestsLoading] = useState(false);
  const [processingRequestId, setProcessingRequestId] = useState<number | null>(
    null,
  );

  // Investment interest dashboard state (for superusers)
  const [investmentDashboard, setInvestmentDashboard] = useState<{
    total_interests: number;
    total_shares_requested: number;
    total_amount_interested: string;
    recent_interests_7d: number;
    status_breakdown: {
      status: string;
      count: number;
      total_amount: string | null;
    }[];
    active_financings: {
      financing_id: number;
      company_name: string;
      financing_type: string;
      target_amount: string | null;
      total_interests: number;
      total_amount: string;
      percentage_filled: string;
    }[];
  } | null>(null);
  const [investmentDashboardLoading, setInvestmentDashboardLoading] =
    useState(false);

  // Fetch pending company access requests (superuser only)
  const fetchPendingAccessRequests = async () => {
    if (!accessToken || !user?.is_superuser) return;

    setAccessRequestsLoading(true);
    try {
      const response = await accessRequestAPI.getPending(accessToken);
      setPendingAccessRequests(response.results || []);
    } catch (err) {
      console.error("Failed to fetch pending access requests:", err);
    } finally {
      setAccessRequestsLoading(false);
    }
  };

  // Fetch investment interest dashboard data (superuser only)
  const fetchInvestmentDashboard = async () => {
    if (!accessToken || !user?.is_superuser) return;

    setInvestmentDashboardLoading(true);
    try {
      const res = await fetch(
        `${API_URL}/investment-interest/admin/dashboard/`,
        {
          headers: { Authorization: `Bearer ${accessToken}` },
        },
      );
      if (res.ok) {
        const data = await res.json();
        setInvestmentDashboard(data);
      }
    } catch (err) {
      console.error("Failed to fetch investment dashboard:", err);
    } finally {
      setInvestmentDashboardLoading(false);
    }
  };

  useEffect(() => {
    // Create AbortController for cleanup on unmount or dependency change
    const abortController = new AbortController();

    const fetchDashboardData = async () => {
      if (!accessToken) return;

      setLoading(true);

      try {
        // Fetch user's listings
        const listingsRes = await fetch(
          `${API_URL}/properties/listings/?my_listings=true`,
          {
            headers: { Authorization: `Bearer ${accessToken}` },
            signal: abortController.signal,
          },
        );
        const listingsData = listingsRes.ok ? await listingsRes.json() : [];
        const listings = Array.isArray(listingsData)
          ? listingsData
          : listingsData.results || [];

        // Fetch watchlist
        const watchlistRes = await fetch(`${API_URL}/properties/watchlist/`, {
          headers: { Authorization: `Bearer ${accessToken}` },
          signal: abortController.signal,
        });
        const watchlistData = watchlistRes.ok ? await watchlistRes.json() : [];
        const watchlist = Array.isArray(watchlistData)
          ? watchlistData
          : watchlistData.results || [];

        // Fetch inquiries
        const inquiriesRes = await fetch(`${API_URL}/properties/inquiries/`, {
          headers: { Authorization: `Bearer ${accessToken}` },
          signal: abortController.signal,
        });
        const inquiriesData = inquiriesRes.ok ? await inquiriesRes.json() : [];
        const inquiries = Array.isArray(inquiriesData)
          ? inquiriesData
          : inquiriesData.results || [];

        // Check if request was aborted before updating state
        if (abortController.signal.aborted) return;

        // Calculate stats
        const activeListings = listings.filter(
          (l: PropertyListingListItem) => l.status === "active",
        ).length;
        const totalViews = listings.reduce(
          (sum: number, l: PropertyListingListItem) =>
            sum + (l.views_count || 0),
          0,
        );
        const pendingInquiries = inquiries.filter(
          (i: RecentInquiry) => i.status === "new" || i.status === "read",
        ).length;

        setStats({
          totalListings: listings.length,
          activeListings,
          totalViews,
          totalInquiries: inquiries.length,
          pendingInquiries,
          watchlistCount: watchlist.length,
        });

        // Set recent listings (last 5)
        setRecentListings(listings.slice(0, 5));

        // Set recent inquiries (last 5)
        setRecentInquiries(
          inquiries.slice(0, 5).map((i: RawInquiry) => ({
            id: i.id,
            listing_title: i.listing?.title || "Unknown Listing",
            listing_slug: i.listing?.slug || "",
            inquiry_type_display: i.inquiry_type_display || i.inquiry_type,
            status: i.status,
            status_display: i.status_display || i.status,
            subject: i.subject,
            created_at: i.created_at,
            is_received: i.listing?.prospector_id === user?.id,
          })),
        );
      } catch (err) {
        // Ignore abort errors (expected on cleanup)
        if (err instanceof Error && err.name === "AbortError") return;
        console.error("Failed to fetch dashboard data:", err);
      } finally {
        if (!abortController.signal.aborted) {
          setLoading(false);
        }
      }
    };

    if (!authLoading && accessToken) {
      fetchDashboardData();
      // Fetch pending access requests and investment dashboard for superusers
      if (user?.is_superuser) {
        // eslint-disable-next-line react-hooks/set-state-in-effect -- each fetch raises its own loading flag before the request it then awaits
        fetchPendingAccessRequests();
        fetchInvestmentDashboard();
      }
    } else if (!authLoading && !accessToken) {
      setLoading(false);
    }

    // Cleanup: abort any in-flight requests when effect dependencies change or component unmounts
    return () => {
      abortController.abort();
    };
    // The two superuser fetchers are recreated every render; they read only accessToken and user.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accessToken, authLoading, user?.id, user?.is_superuser]);

  // Handle approve/reject access request
  const handleAccessRequestReview = async (
    requestId: number,
    action: "approve" | "reject",
  ) => {
    if (!accessToken) return;

    setProcessingRequestId(requestId);
    try {
      await accessRequestAPI.review(accessToken, requestId, action);
      // Remove from list after successful review
      setPendingAccessRequests((prev) =>
        prev.filter((r) => r.id !== requestId),
      );
    } catch (err) {
      console.error(`Failed to ${action} access request:`, err);
      alert(`Failed to ${action} request. Please try again.`);
    } finally {
      setProcessingRequestId(null);
    }
  };

  const formatPrice = (price: number | null, currency: string) => {
    if (!price) return "Contact for Price";
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: currency || "CAD",
      maximumFractionDigits: 0,
    }).format(price);
  };

  // Trigger news scrape
  const triggerNewsScrape = async () => {
    if (!accessToken) return;

    setScrapeLoading(true);
    setScrapeError(null);
    setScrapeJob(null);

    try {
      const response = await fetch(`${API_URL}/news/scrape/`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${accessToken}`,
          "Content-Type": "application/json",
        },
      });

      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(errorData.error || "Failed to trigger scrape");
      }

      const data = await response.json();
      // API returns job_id, normalize to id for consistency
      const jobData = { ...data, id: data.job_id ?? data.id ?? null };
      setScrapeJob(jobData);

      if (jobData.id != null) {
        // Poll for status if job is running
        if (jobData.status === "running" || jobData.status === "pending") {
          pollScrapeStatus(jobData.id);
        }
      } else if (jobData.status === "queued" && data.queued_at) {
        // The scrape worker creates the NewsScrapeJob row when it picks
        // the task up, so the trigger has no id yet: find the first
        // manual job created since `queued_at`, show its id, then poll it.
        findQueuedJob(data.queued_at);
      }
    } catch (err) {
      setScrapeError(
        (err instanceof Error && err.message) ||
          "Failed to trigger news scrape",
      );
    } finally {
      setScrapeLoading(false);
    }
  };

  // Wait for the worker to create the job row for a queued trigger:
  // GET /news/scrape/status/?since=<queued_at> lists the jobs created since
  // the trigger; the first manual one is ours. Then hand over to
  // pollScrapeStatus with its id. Gives up after ~2 minutes, which is
  // longer than the scrape queue should ever hold a manual task.
  const findQueuedJob = async (queuedAt: string) => {
    const maxPolls = 40; // 40 * 3 seconds
    let polls = 0;

    const poll = async () => {
      if (!pollActiveRef.current) return;
      if (polls >= maxPolls) {
        setScrapeError(
          "The scrape worker has not picked the job up yet. Check the scrape queue.",
        );
        return;
      }

      try {
        const response = await fetch(
          `${API_URL}/news/scrape/status/?since=${encodeURIComponent(queuedAt)}`,
          { headers: { Authorization: `Bearer ${accessToken}` } },
        );
        if (!pollActiveRef.current) return;

        if (response.ok) {
          const data = await response.json();
          const jobs: NewsScrapeJob[] = data.jobs || [];
          const job = jobs
            .filter((j) => !j.is_scheduled && j.id != null)
            .sort((a, b) => (a.id as number) - (b.id as number))[0];
          if (job) {
            setScrapeJob(job);
            if (job.status !== "completed" && job.status !== "failed") {
              pollScrapeStatus(job.id as number);
            }
            return;
          }
        }

        polls++;
        setTimeout(poll, 3000);
      } catch (err) {
        console.error("Error looking up the queued scrape job:", err);
        polls++;
        if (pollActiveRef.current) setTimeout(poll, 3000);
      }
    };

    poll();
  };

  // Poll scrape job status. pollActiveRef stops the loop on unmount — the
  // self-rescheduling setTimeout used to keep hitting the API (and calling
  // setState on an unmounted component) for up to 5 minutes after the admin
  // navigated away.
  const pollScrapeStatus = async (jobId: number) => {
    const maxPolls = 60; // Max 5 minutes (60 * 5 seconds)
    let polls = 0;

    const poll = async () => {
      if (!pollActiveRef.current) return;
      if (polls >= maxPolls) {
        setScrapeError("Scrape job timed out. Check server logs.");
        return;
      }

      try {
        const response = await fetch(
          `${API_URL}/news/scrape/status/${jobId}/`,
          {
            headers: { Authorization: `Bearer ${accessToken}` },
          },
        );
        if (!pollActiveRef.current) return;

        if (response.ok) {
          const data = await response.json();
          // API returns job data nested in 'job' object
          const jobData = data.job || data;
          setScrapeJob(jobData);

          if (jobData.status === "completed" || jobData.status === "failed") {
            return; // Done polling
          }
        }

        polls++;
        setTimeout(poll, 5000); // Poll every 5 seconds
      } catch (err) {
        console.error("Error polling scrape status:", err);
        polls++;
        if (pollActiveRef.current) setTimeout(poll, 5000);
      }
    };

    poll();
  };

  // Not logged in state
  if (!authLoading && !user) {
    return (
      <div className="min-h-screen">
        <SiteHeader
          onLoginClick={() => setShowLogin(true)}
          onRegisterClick={() => setShowRegister(true)}
        />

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

        <div className="max-w-7xl mx-auto px-4 py-16 text-center">
          <Card className="p-8 max-w-md mx-auto">
            <h1 className="text-2xl font-bold text-white mb-4">
              Sign In Required
            </h1>
            <p className="text-slate-300 mb-6">
              You need to be logged in to view your dashboard.
            </p>
            <Button variant="primary" onClick={() => setShowLogin(true)}>
              Sign In
            </Button>
          </Card>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen">
      {/* Navigation */}
      <SiteHeader />
      {redditOpen && (
        <Modal
          onClose={() => setRedditOpen(false)}
          size="2xl"
          labelledBy="reddit-post-title"
        >
          <div className="p-6">
            <div className="flex items-start justify-between gap-4 mb-3">
              <div>
                <h2
                  id="reddit-post-title"
                  className="text-xl font-semibold text-white"
                >
                  Reddit weekly post
                  {redditPost?.week_ending
                    ? ` · week ending ${redditPost.week_ending}`
                    : ""}
                </h2>
                <p className="text-sm text-slate-400 mt-1">
                  Paste as a text post, not a link post. Put the comment in
                  after posting; it carries the link. Once a week at most, and
                  keep commenting on other threads between posts.
                </p>
              </div>
              <Button variant="secondary" onClick={() => setRedditOpen(false)}>
                Close
              </Button>
            </div>
            {redditError && (
              <p className="text-sm text-red-400 mb-3">{redditError}</p>
            )}
            {redditLoading || !redditPost ? (
              <p className="text-slate-400">
                {redditLoading ? "Building post…" : ""}
              </p>
            ) : (
              <div className="flex flex-col gap-4">
                {(["title", "body", "comment"] as const).map((field) => (
                  <div key={field}>
                    <div className="flex items-center justify-between mb-1">
                      <span className="text-sm font-medium text-slate-300 capitalize">
                        {field}
                      </span>
                      <Button
                        variant="secondary"
                        onClick={() => copyReddit(field)}
                      >
                        {redditCopied === field ? "Copied" : `Copy ${field}`}
                      </Button>
                    </div>
                    <textarea
                      readOnly
                      value={redditPost[field]}
                      className={`w-full bg-slate-900 border border-slate-700 rounded-lg p-3 text-sm text-slate-200 font-mono leading-relaxed ${field === "body" ? "h-[40vh]" : "h-16"}`}
                      onFocus={(e) => e.currentTarget.select()}
                    />
                  </div>
                ))}
              </div>
            )}
          </div>
        </Modal>
      )}

      {bullboardOpen && (
        <Modal
          onClose={() => setBullboardOpen(false)}
          size="2xl"
          labelledBy="bullboard-snippets-title"
        >
          <div className="p-6">
            <div className="flex items-start justify-between gap-4 mb-3">
              <div>
                <h2
                  id="bullboard-snippets-title"
                  className="text-xl font-semibold text-white"
                >
                  {bullboardSite === "ceoca"
                    ? "CEO.CA snippets"
                    : "Bullboard snippets"}
                  {bullboardWeek ? ` · week ending ${bullboardWeek}` : ""}
                </h2>
                <p className="text-sm text-slate-400 mt-1">
                  {bullboardSite === "ceoca"
                    ? "One line per company that had news this week, for that company's own channel. No links to our site and no second $TICKER in a post: both are suspension offences under the CEO.CA house rules. Nothing is posted automatically."
                    : "One paragraph per company that had news this week. Paste only where it belongs, one board per company, never the same text twice. Nothing is posted automatically."}
                </p>
              </div>
              <div className="flex gap-2 shrink-0">
                <Button
                  variant="secondary"
                  onClick={copyBullboardSnippets}
                  disabled={!bullboardText}
                >
                  {bullboardCopied ? "Copied" : "Copy all"}
                </Button>
                <Button
                  variant="secondary"
                  onClick={() => setBullboardOpen(false)}
                >
                  Close
                </Button>
              </div>
            </div>
            {bullboardError && (
              <p className="text-sm text-red-400 mb-3">{bullboardError}</p>
            )}
            {bullboardLoading ? (
              <p className="text-slate-400">Building snippets…</p>
            ) : (
              <textarea
                readOnly
                value={bullboardText}
                className="w-full h-[60vh] bg-slate-900 border border-slate-700 rounded-lg p-4 text-sm text-slate-200 font-mono leading-relaxed"
                onFocus={(e) => e.currentTarget.select()}
              />
            )}
          </div>
        </Modal>
      )}

      {/* Main Content */}
      <div className="max-w-7xl mx-auto px-4 py-8">
        {/* Welcome Header */}
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-white mb-2">
            Welcome back, {user?.full_name || user?.username}
          </h1>
          <p className="text-slate-400">
            Here&apos;s an overview of your activity on GoldVenture
          </p>
        </div>

        {/* Personalized Daily Briefing */}
        <DailyBriefing />

        {/* Loading State */}
        {loading && (
          <div className="flex justify-center py-12">
            <div className="animate-spin rounded-full h-12 w-12 border-t-2 border-b-2 border-gold-500"></div>
          </div>
        )}

        {!loading && (
          <>
            {/* Stats Grid */}
            <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4 mb-8">
              <Card
                className="p-4 text-center hover:border-gold-500/50 transition-colors cursor-pointer"
                onClick={() => router.push("/properties/my-listings")}
              >
                <div className="text-3xl font-bold text-gold-400">
                  {stats.totalListings}
                </div>
                <div className="text-sm text-slate-400">Total Listings</div>
              </Card>
              <Card
                className="p-4 text-center hover:border-green-500/50 transition-colors cursor-pointer"
                onClick={() => router.push("/properties/my-listings")}
              >
                <div className="text-3xl font-bold text-green-400">
                  {stats.activeListings}
                </div>
                <div className="text-sm text-slate-400">Active Listings</div>
              </Card>
              <Card className="p-4 text-center">
                <div className="text-3xl font-bold text-blue-400">
                  {stats.totalViews}
                </div>
                <div className="text-sm text-slate-400">Total Views</div>
              </Card>
              <Card
                className="p-4 text-center hover:border-purple-500/50 transition-colors cursor-pointer"
                onClick={() => router.push("/properties/inbox")}
              >
                <div className="text-3xl font-bold text-purple-400">
                  {stats.totalInquiries}
                </div>
                <div className="text-sm text-slate-400">Inquiries</div>
              </Card>
              <Card
                className="p-4 text-center hover:border-orange-500/50 transition-colors cursor-pointer"
                onClick={() => router.push("/properties/inbox")}
              >
                <div className="text-3xl font-bold text-orange-400">
                  {stats.pendingInquiries}
                </div>
                <div className="text-sm text-slate-400">Pending</div>
              </Card>
              <Card
                className="p-4 text-center hover:border-pink-500/50 transition-colors cursor-pointer"
                onClick={() => router.push("/properties/watchlist")}
              >
                <div className="text-3xl font-bold text-pink-400">
                  {stats.watchlistCount}
                </div>
                <div className="text-sm text-slate-400">Watchlist</div>
              </Card>
            </div>

            {/* Quick Actions */}
            <Card className="p-6 mb-8">
              <h2 className="text-xl font-semibold text-white mb-4">
                Quick Actions
              </h2>
              <div className="flex flex-wrap gap-3">
                <Button
                  variant="primary"
                  onClick={() => router.push("/properties/new")}
                >
                  + Create New Listing
                </Button>
                <Button
                  variant="secondary"
                  onClick={() => router.push("/properties/my-listings")}
                >
                  Manage My Listings
                </Button>
                <Button
                  variant="secondary"
                  onClick={() => router.push("/properties/inbox")}
                >
                  View Inbox
                </Button>
                <Button
                  variant="secondary"
                  onClick={() => router.push("/properties/watchlist")}
                >
                  My Watchlist
                </Button>
                <Button
                  variant="ghost"
                  onClick={() => router.push("/properties")}
                >
                  Browse Properties
                </Button>
              </div>
            </Card>

            {/* Two Column Layout */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
              {/* Recent Listings */}
              <Card className="p-6">
                <div className="flex items-center justify-between mb-4">
                  <h2 className="text-xl font-semibold text-white">
                    My Recent Listings
                  </h2>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => router.push("/properties/my-listings")}
                  >
                    View All
                  </Button>
                </div>

                {recentListings.length === 0 ? (
                  <div className="text-center py-8">
                    <p className="text-slate-400 mb-4">
                      You haven&apos;t created any listings yet.
                    </p>
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => router.push("/properties/new")}
                    >
                      Create Your First Listing
                    </Button>
                  </div>
                ) : (
                  <div className="space-y-3">
                    {recentListings.map((listing) => (
                      <div
                        key={listing.id}
                        className="flex items-center gap-4 p-3 rounded-lg bg-slate-800/50 hover:bg-slate-800 cursor-pointer transition-colors"
                        onClick={() =>
                          router.push(`/properties/${listing.slug}`)
                        }
                      >
                        <div className="w-16 h-16 rounded-lg bg-slate-700 overflow-hidden flex-shrink-0">
                          {listing.hero_image ? (
                            // eslint-disable-next-line @next/next/no-img-element -- external/dynamic host, not in remotePatterns
                            <img
                              src={listing.hero_image}
                              alt={listing.title}
                              className="w-full h-full object-cover"
                            />
                          ) : (
                            <div className="w-full h-full flex items-center justify-center text-slate-500">
                              <svg
                                className="w-8 h-8"
                                fill="none"
                                viewBox="0 0 24 24"
                                stroke="currentColor"
                              >
                                <path
                                  strokeLinecap="round"
                                  strokeLinejoin="round"
                                  strokeWidth={1}
                                  d="M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z"
                                />
                              </svg>
                            </div>
                          )}
                        </div>
                        <div className="flex-1 min-w-0">
                          <h3 className="text-white font-medium truncate">
                            {listing.title}
                          </h3>
                          <p className="text-sm text-slate-400">
                            {listing.province_state}, {listing.country_display}
                          </p>
                          <div className="flex items-center gap-2 mt-1">
                            <Badge
                              variant={
                                listing.status === "active" ? "gold" : "slate"
                              }
                              className="text-xs"
                            >
                              {listing.status}
                            </Badge>
                            <span className="text-xs text-slate-500">
                              {listing.views_count || 0} views
                            </span>
                          </div>
                        </div>
                        <div className="text-right">
                          <div className="text-gold-400 font-semibold text-sm">
                            {formatPrice(
                              listing.asking_price,
                              listing.price_currency,
                            )}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </Card>

              {/* Recent Inquiries */}
              <Card className="p-6">
                <div className="flex items-center justify-between mb-4">
                  <h2 className="text-xl font-semibold text-white">
                    Recent Inquiries
                  </h2>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => router.push("/properties/inbox")}
                  >
                    View All
                  </Button>
                </div>

                {recentInquiries.length === 0 ? (
                  <div className="text-center py-8">
                    <p className="text-slate-400">No inquiries yet.</p>
                  </div>
                ) : (
                  <div className="space-y-3">
                    {recentInquiries.map((inquiry) => (
                      <div
                        key={inquiry.id}
                        className="p-3 rounded-lg bg-slate-800/50 hover:bg-slate-800 cursor-pointer transition-colors"
                        onClick={() => router.push("/properties/inbox")}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="flex-1 min-w-0">
                            <h3 className="text-white font-medium truncate">
                              {inquiry.subject}
                            </h3>
                            <p className="text-sm text-slate-400 truncate">
                              Re: {inquiry.listing_title}
                            </p>
                          </div>
                          <Badge
                            variant={
                              inquiry.status === "new"
                                ? "gold"
                                : inquiry.status === "responded"
                                  ? "slate"
                                  : "copper"
                            }
                            className="text-xs flex-shrink-0"
                          >
                            {inquiry.status_display}
                          </Badge>
                        </div>
                        <div className="flex items-center gap-2 mt-2 text-xs text-slate-500">
                          <span>{inquiry.inquiry_type_display}</span>
                          <span>•</span>
                          <span>
                            {new Date(inquiry.created_at).toLocaleDateString()}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </Card>
            </div>

            {/* Admin Section */}
            {user?.is_superuser && (
              <Card className="p-6 mt-8 border-gold-500/30">
                <h2 className="text-xl font-semibold text-white mb-4 flex items-center gap-2">
                  <svg
                    className="w-5 h-5 text-gold-400"
                    fill="none"
                    viewBox="0 0 24 24"
                    stroke="currentColor"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeWidth={2}
                      d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z"
                    />
                  </svg>
                  Admin Actions
                </h2>
                <div className="flex flex-wrap gap-3 mb-4">
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/core-shack")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M4 6h16M4 10h16M4 14h10M4 18h7"
                      />
                    </svg>
                    The Core Shack
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/indexes")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M3 17l6-6 4 4 8-8M14 7h7v7"
                      />
                    </svg>
                    JMI Indexes
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/socrates-quality")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M8 10h8M8 14h5M21 12c0 4.418-4.03 8-9 8a9.86 9.86 0 01-4-.84L3 20l1.3-3.9A7.6 7.6 0 013 12c0-4.418 4.03-8 9-8s9 3.582 9 8z"
                      />
                    </svg>
                    Socrates quality
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() =>
                      router.push("/guides/private-placements-and-warrants")
                    }
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.746 0 3.332.477 4.5 1.253v13C19.832 18.477 18.246 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"
                      />
                    </svg>
                    Private Placements &amp; Warrants Guide
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() =>
                      window.open(
                        "https://claude.ai/code/artifact/07524609-d3a9-46b2-b4db-8d892fa40e77",
                        "_blank",
                        "noopener,noreferrer",
                      )
                    }
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
                      />
                    </svg>
                    SEO Work Log
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => openBullboardSnippets("stockhouse")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M8 10h8m-8 4h5m-9 6l3-3h9a2 2 0 002-2V6a2 2 0 00-2-2H5a2 2 0 00-2 2v14z"
                      />
                    </svg>
                    Bullboard Snippets
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => openBullboardSnippets("ceoca")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M8 10h8m-8 4h5m-9 6l3-3h9a2 2 0 002-2V6a2 2 0 00-2-2H5a2 2 0 00-2 2v14z"
                      />
                    </svg>
                    CEO.CA Snippets
                  </Button>
                  <Button variant="secondary" onClick={openRedditPost}>
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M7 8h10M7 12h6m-2 8l-4-4H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-6l-4 4z"
                      />
                    </svg>
                    Reddit Weekly Post
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/properties/review")}
                  >
                    Review Pending Listings
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/companies/pending")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4"
                      />
                    </svg>
                    Review Pending Companies
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/news-flags")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M3 21v-4m0 0V5a2 2 0 012-2h6.5l1 1H21l-3 6 3 6h-8.5l-1-1H5a2 2 0 00-2 2zm9-13.5V9"
                      />
                    </svg>
                    Review Financing Flags
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/news-flags-reports")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
                      />
                    </svg>
                    Review Report Flags
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/document-queue")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M4 6h16M4 10h16M4 14h10M4 18h10m4-2l3 3m0 0l3-3m-3 3V9"
                      />
                    </svg>
                    Document Processing Queue
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/financial-documents")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M9 7h6m0 10v-3m-3 3v-6m-3 6v-1m9-13H6a2 2 0 00-2 2v14a2 2 0 002 2h12a2 2 0 002-2V6a2 2 0 00-2-2z"
                      />
                    </svg>
                    Processed Financial Filings
                  </Button>
                  <Button
                    variant="primary"
                    onClick={() => router.push("/admin/insiders")}
                    title="Insider pipeline, signals, every company's coverage and conviction"
                  >
                    Insider Hub
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() =>
                      window.open(
                        `${ADMIN_BASE_URL}/admin/core/documentprocessingjob/`,
                        "_blank",
                      )
                    }
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
                      />
                    </svg>
                    Document Processing Queue
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/document-summary")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z"
                      />
                    </svg>
                    Document Summary
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/glossary/pending")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"
                      />
                    </svg>
                    Review Glossary Terms
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/companies")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M12 4v16m8-8H4"
                      />
                    </svg>
                    Onboard Company
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => router.push("/admin/companies/update")}
                  >
                    <svg
                      className="w-4 h-4 mr-2 inline"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
                      />
                    </svg>
                    Update Company
                  </Button>
                  <Button
                    variant="primary"
                    onClick={triggerNewsScrape}
                    disabled={scrapeLoading || scrapeJob?.status === "running"}
                  >
                    {scrapeLoading || scrapeJob?.status === "running" ? (
                      <>
                        <svg
                          className="animate-spin -ml-1 mr-2 h-4 w-4 text-white inline"
                          xmlns="http://www.w3.org/2000/svg"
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
                          ></circle>
                          <path
                            className="opacity-75"
                            fill="currentColor"
                            d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                          ></path>
                        </svg>
                        Scraping News...
                      </>
                    ) : (
                      <>
                        <svg
                          className="w-4 h-4 mr-2 inline"
                          fill="none"
                          viewBox="0 0 24 24"
                          stroke="currentColor"
                        >
                          <path
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            strokeWidth={2}
                            d="M19 20H5a2 2 0 01-2-2V6a2 2 0 012-2h10a2 2 0 012 2v1m2 13a2 2 0 01-2-2V7m2 13a2 2 0 002-2V9a2 2 0 00-2-2h-2m-4-3H9M7 16h6M7 8h6v4H7V8z"
                          />
                        </svg>
                        Scrape News Now
                      </>
                    )}
                  </Button>
                </div>

                {/* Scrape Status Display */}
                {scrapeError && (
                  <div className="p-3 rounded-lg bg-red-500/20 border border-red-500/50 text-red-300 text-sm mb-3">
                    <strong>Error:</strong> {scrapeError}
                  </div>
                )}

                {scrapeJob && (
                  <div
                    className={`p-3 rounded-lg border text-sm ${
                      scrapeJob.status === "completed"
                        ? "bg-green-500/20 border-green-500/50 text-green-300"
                        : scrapeJob.status === "failed"
                          ? "bg-red-500/20 border-red-500/50 text-red-300"
                          : "bg-blue-500/20 border-blue-500/50 text-blue-300"
                    }`}
                  >
                    <div className="flex items-center gap-2 mb-2">
                      <Badge
                        variant={
                          scrapeJob.status === "completed"
                            ? "gold"
                            : scrapeJob.status === "failed"
                              ? "copper"
                              : "slate"
                        }
                      >
                        {scrapeJob.status.toUpperCase()}
                      </Badge>
                      <span className="text-slate-400">
                        {scrapeJob.id != null
                          ? `Job #${scrapeJob.id}`
                          : "Waiting for the scrape worker to create the job..."}
                      </span>
                    </div>
                    {(scrapeJob.status === "queued" ||
                      scrapeJob.status === "pending") && (
                      <div className="text-sm text-blue-300">
                        {scrapeJob.id != null
                          ? `Job #${scrapeJob.id} is queued on the scrape worker.`
                          : "Queued on the scrape worker; the job id appears once it starts."}
                      </div>
                    )}
                    {scrapeJob.status === "completed" && (
                      <div className="text-sm">
                        <span className="text-green-400 font-semibold">
                          {scrapeJob.articles_new}
                        </span>{" "}
                        new articles saved
                      </div>
                    )}
                    {scrapeJob.status === "running" && (
                      <div className="text-sm text-blue-300">
                        Scraping in progress... This may take a few minutes.
                      </div>
                    )}
                  </div>
                )}

                {/* Pending Company Access Requests */}
                <div className="mt-6 pt-6 border-t border-slate-700">
                  <div className="flex items-center justify-between mb-4">
                    <h3 className="text-lg font-semibold text-white flex items-center gap-2">
                      <svg
                        className="w-5 h-5 text-gold-400"
                        fill="none"
                        viewBox="0 0 24 24"
                        stroke="currentColor"
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth={2}
                          d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z"
                        />
                      </svg>
                      Company Portal Access Requests
                      {pendingAccessRequests.length > 0 && (
                        <Badge variant="copper" className="ml-2">
                          {pendingAccessRequests.length} pending
                        </Badge>
                      )}
                    </h3>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={fetchPendingAccessRequests}
                      disabled={accessRequestsLoading}
                    >
                      {accessRequestsLoading ? "Refreshing..." : "Refresh"}
                    </Button>
                  </div>

                  {accessRequestsLoading &&
                  pendingAccessRequests.length === 0 ? (
                    <div className="flex justify-center py-6">
                      <div className="animate-spin rounded-full h-6 w-6 border-t-2 border-b-2 border-gold-500"></div>
                    </div>
                  ) : pendingAccessRequests.length === 0 ? (
                    <div className="text-center py-6 text-slate-400">
                      <svg
                        className="w-12 h-12 mx-auto mb-2 text-slate-600"
                        fill="none"
                        viewBox="0 0 24 24"
                        stroke="currentColor"
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth={1}
                          d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z"
                        />
                      </svg>
                      No pending access requests
                    </div>
                  ) : (
                    <div className="space-y-3">
                      {pendingAccessRequests.map((request) => (
                        <div
                          key={request.id}
                          className="p-4 rounded-lg bg-slate-800/50 border border-slate-700"
                        >
                          <div className="flex items-start justify-between gap-4">
                            <div className="flex-1 min-w-0">
                              <div className="flex items-center gap-2 mb-1">
                                <span className="text-white font-medium">
                                  {request.user_name || request.user_email}
                                </span>
                                <Badge variant="slate" className="text-xs">
                                  {request.role_display || request.role}
                                </Badge>
                              </div>
                              <p className="text-sm text-gold-400 font-medium mb-1">
                                {request.company_name}{" "}
                                {request.company_ticker &&
                                  `(${request.company_ticker})`}
                              </p>
                              <p className="text-sm text-slate-400">
                                {request.job_title} • {request.work_email}
                              </p>
                              {request.justification && (
                                <p className="text-sm text-slate-500 mt-2 line-clamp-2">
                                  &quot;{request.justification}&quot;
                                </p>
                              )}
                              <p className="text-xs text-slate-500 mt-2">
                                Submitted:{" "}
                                {new Date(
                                  request.created_at,
                                ).toLocaleDateString()}
                              </p>
                            </div>
                            <div className="flex items-center gap-2 flex-shrink-0">
                              <Button
                                variant="primary"
                                size="sm"
                                onClick={() =>
                                  handleAccessRequestReview(
                                    request.id,
                                    "approve",
                                  )
                                }
                                disabled={processingRequestId === request.id}
                              >
                                {processingRequestId === request.id ? (
                                  <div className="animate-spin rounded-full h-4 w-4 border-t-2 border-b-2 border-white"></div>
                                ) : (
                                  <>
                                    <svg
                                      className="w-4 h-4 mr-1"
                                      fill="none"
                                      viewBox="0 0 24 24"
                                      stroke="currentColor"
                                    >
                                      <path
                                        strokeLinecap="round"
                                        strokeLinejoin="round"
                                        strokeWidth={2}
                                        d="M5 13l4 4L19 7"
                                      />
                                    </svg>
                                    Approve
                                  </>
                                )}
                              </Button>
                              <Button
                                variant="ghost"
                                size="sm"
                                onClick={() =>
                                  handleAccessRequestReview(
                                    request.id,
                                    "reject",
                                  )
                                }
                                disabled={processingRequestId === request.id}
                                className="text-red-400 hover:text-red-300 hover:bg-red-500/20"
                              >
                                <svg
                                  className="w-4 h-4 mr-1"
                                  fill="none"
                                  viewBox="0 0 24 24"
                                  stroke="currentColor"
                                >
                                  <path
                                    strokeLinecap="round"
                                    strokeLinejoin="round"
                                    strokeWidth={2}
                                    d="M6 18L18 6M6 6l12 12"
                                  />
                                </svg>
                                Reject
                              </Button>
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* Investment Interest Dashboard */}
                <div className="mt-6 pt-6 border-t border-slate-700">
                  <div className="flex items-center justify-between mb-4">
                    <h3 className="text-lg font-semibold text-white flex items-center gap-2">
                      <svg
                        className="w-5 h-5 text-gold-400"
                        fill="none"
                        viewBox="0 0 24 24"
                        stroke="currentColor"
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth={2}
                          d="M12 8c-1.657 0-3 .895-3 2s1.343 2 3 2 3 .895 3 2-1.343 2-3 2m0-8c1.11 0 2.08.402 2.599 1M12 8V7m0 1v8m0 0v1m0-1c-1.11 0-2.08-.402-2.599-1M21 12a9 9 0 11-18 0 9 9 0 0118 0z"
                        />
                      </svg>
                      Investment Interest Dashboard
                    </h3>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={fetchInvestmentDashboard}
                      disabled={investmentDashboardLoading}
                    >
                      {investmentDashboardLoading ? "Refreshing..." : "Refresh"}
                    </Button>
                  </div>

                  {investmentDashboardLoading && !investmentDashboard ? (
                    <div className="flex justify-center py-6">
                      <div className="animate-spin rounded-full h-6 w-6 border-t-2 border-b-2 border-gold-500"></div>
                    </div>
                  ) : investmentDashboard ? (
                    <div className="space-y-4">
                      {/* Summary Stats */}
                      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                        <div className="bg-slate-800/50 rounded-lg p-3 text-center">
                          <p className="text-2xl font-bold text-gold-400">
                            {investmentDashboard.total_interests}
                          </p>
                          <p className="text-xs text-slate-400">
                            Total Interests
                          </p>
                        </div>
                        <div className="bg-slate-800/50 rounded-lg p-3 text-center">
                          <p className="text-2xl font-bold text-white">
                            $
                            {Number(
                              investmentDashboard.total_amount_interested || 0,
                            ).toLocaleString()}
                          </p>
                          <p className="text-xs text-slate-400">Total Amount</p>
                        </div>
                        <div className="bg-slate-800/50 rounded-lg p-3 text-center">
                          <p className="text-2xl font-bold text-white">
                            {(
                              investmentDashboard.total_shares_requested || 0
                            ).toLocaleString()}
                          </p>
                          <p className="text-xs text-slate-400">Total Shares</p>
                        </div>
                        <div className="bg-slate-800/50 rounded-lg p-3 text-center">
                          <p className="text-2xl font-bold text-green-400">
                            {investmentDashboard.recent_interests_7d}
                          </p>
                          <p className="text-xs text-slate-400">Last 7 Days</p>
                        </div>
                      </div>

                      {/* Status Breakdown */}
                      {investmentDashboard.status_breakdown &&
                        investmentDashboard.status_breakdown.length > 0 && (
                          <div className="bg-slate-800/30 rounded-lg p-4">
                            <h4 className="text-sm font-medium text-white mb-3">
                              By Status
                            </h4>
                            <div className="flex flex-wrap gap-2">
                              {investmentDashboard.status_breakdown.map(
                                (item) => (
                                  <Badge
                                    key={item.status}
                                    variant={
                                      item.status === "pending"
                                        ? "gold"
                                        : item.status === "converted"
                                          ? "copper"
                                          : "slate"
                                    }
                                  >
                                    {item.status}: {item.count}
                                  </Badge>
                                ),
                              )}
                            </div>
                          </div>
                        )}

                      {/* Active Financings with Interest */}
                      {investmentDashboard.active_financings &&
                        investmentDashboard.active_financings.length > 0 && (
                          <div className="bg-slate-800/30 rounded-lg p-4">
                            <h4 className="text-sm font-medium text-white mb-3">
                              Active Financings
                            </h4>
                            <div className="space-y-3">
                              {investmentDashboard.active_financings.map(
                                (financing) => (
                                  <div
                                    key={financing.financing_id}
                                    className="flex items-center justify-between p-3 bg-slate-800/50 rounded-lg"
                                  >
                                    <div>
                                      <p className="text-white font-medium">
                                        {financing.company_name}
                                      </p>
                                      <p className="text-xs text-slate-400">
                                        {financing.financing_type
                                          .replace("_", " ")
                                          .toUpperCase()}
                                      </p>
                                    </div>
                                    <div className="flex items-center gap-4">
                                      <div className="text-right">
                                        <p className="text-gold-400 font-semibold">
                                          {financing.total_interests} investors
                                        </p>
                                        <p className="text-xs text-slate-400">
                                          $
                                          {Number(
                                            financing.total_amount || 0,
                                          ).toLocaleString()}{" "}
                                          (
                                          {Number(
                                            financing.percentage_filled || 0,
                                          ).toFixed(0)}
                                          %)
                                        </p>
                                      </div>
                                      <Button
                                        variant="ghost"
                                        size="sm"
                                        onClick={() =>
                                          router.push(
                                            `/dashboard/investment-interests/${financing.financing_id}`,
                                          )
                                        }
                                        className="text-gold-400 hover:text-gold-300"
                                      >
                                        Details
                                        <svg
                                          className="w-4 h-4 ml-1"
                                          fill="none"
                                          viewBox="0 0 24 24"
                                          stroke="currentColor"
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
                                  </div>
                                ),
                              )}
                            </div>
                          </div>
                        )}
                    </div>
                  ) : (
                    <div className="text-center py-6 text-slate-400">
                      <svg
                        className="w-12 h-12 mx-auto mb-2 text-slate-600"
                        fill="none"
                        viewBox="0 0 24 24"
                        stroke="currentColor"
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth={1}
                          d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z"
                        />
                      </svg>
                      No investment interest data available
                    </div>
                  )}
                </div>
              </Card>
            )}
          </>
        )}
      </div>

      {/* Footer */}
      <footer className="py-8 px-4 border-t border-slate-800 mt-auto">
        <div className="max-w-7xl mx-auto text-center text-slate-400 text-sm">
          <p>
            &copy; {new Date().getFullYear()} GoldVenture. All rights reserved.
          </p>
        </div>
      </footer>
    </div>
  );
}

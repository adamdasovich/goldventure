"use client";

import React, { useState, useEffect, useMemo } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import { CreateFinancingModal } from "@/components/company/CreateFinancingModal";
import { CreateClosedFinancingModal } from "@/components/company/CreateClosedFinancingModal";

interface NewsReleaseFlag {
  id: number;
  company_name: string;
  company_id: number;
  news_release_id: number;
  news_title: string;
  news_url: string;
  news_date: string;
  detected_keywords: string[];
  status: string;
  flagged_at: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_financing_id: number | null;
  review_notes: string;
}

export default function NewsFlagsPage() {
  const { user } = useAuth();
  const [flags, setFlags] = useState<NewsReleaseFlag[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<string>("pending");
  // Queue tools: a text filter, grouping so one company's flags sit together
  // (a round is often announced, repriced and closed as separate releases),
  // and multi-select with bulk dismiss for the duplicates.
  const [query, setQuery] = useState("");
  const [groupByCompany, setGroupByCompany] = useState(true);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const [selectedFlag, setSelectedFlag] = useState<NewsReleaseFlag | null>(
    null,
  );
  const [showFinancingModal, setShowFinancingModal] = useState(false);
  const [showClosedFinancingModal, setShowClosedFinancingModal] =
    useState(false);
  const [showDismissModal, setShowDismissModal] = useState(false);
  const [dismissNotes, setDismissNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [showCloseFinancingModal, setShowCloseFinancingModal] = useState(false);
  const [closingDate, setClosingDate] = useState("");

  const accessToken =
    typeof window !== "undefined" ? localStorage.getItem("accessToken") : null;

  useEffect(() => {
    fetchFlags();
  }, [statusFilter]);

  const fetchFlags = async () => {
    try {
      setLoading(true);
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/news-flags/?status=${statusFilter}`,
        {
          headers: {
            Authorization: `Bearer ${localStorage.getItem("accessToken")}`,
          },
        },
      );

      if (!response.ok) throw new Error("Failed to fetch news flags");

      const data = await response.json();
      setFlags(data);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const CLOSING_RE = /\b(clos(e|es|ed|ing)|complet(e|es|ed|ion))\b/i;

  const visibleFlags = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = flags.filter(
      (f) =>
        !q ||
        f.company_name.toLowerCase().includes(q) ||
        f.news_title.toLowerCase().includes(q),
    );
    if (!groupByCompany) return list;
    return [...list].sort(
      (a, b) =>
        a.company_name.localeCompare(b.company_name) ||
        (a.news_date < b.news_date ? 1 : a.news_date > b.news_date ? -1 : 0),
    );
  }, [flags, query, groupByCompany]);

  const toggleSelected = (id: number) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const selectAllShown = () =>
    setSelected(new Set(visibleFlags.filter((f) => f.status === "pending").map((f) => f.id)));

  // For every company that has a closing in view, select its other pending
  // flags: the announcement and any repricing/upsizing, which the closing
  // supersedes. Companies with no closing are left alone.
  const selectSuperseded = () => {
    const byCompany = new Map<number, NewsReleaseFlag[]>();
    for (const f of visibleFlags) {
      if (f.status !== "pending") continue;
      byCompany.set(f.company_id, [...(byCompany.get(f.company_id) || []), f]);
    }
    const ids = new Set<number>();
    for (const list of byCompany.values()) {
      if (!list.some((f) => CLOSING_RE.test(f.news_title))) continue;
      for (const f of list) if (!CLOSING_RE.test(f.news_title)) ids.add(f.id);
    }
    setSelected(ids);
  };

  const handleBulkDismiss = async () => {
    if (selected.size === 0) return;
    if (!confirm(`Dismiss ${selected.size} flag${selected.size === 1 ? "" : "s"} as false positives?`)) return;
    try {
      setBulkBusy(true);
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/news-flags/bulk-dismiss/`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${localStorage.getItem("accessToken")}`,
          },
          body: JSON.stringify({
            flag_ids: Array.from(selected),
            notes: "Superseded by a later release for the same round, or not a financing",
          }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Bulk dismiss failed");
      setSelected(new Set());
      fetchFlags();
    } catch (err: any) {
      alert(`Error: ${err.message}`);
    } finally {
      setBulkBusy(false);
    }
  };

  const handleOpenFinancingModal = (flag: NewsReleaseFlag) => {
    setSelectedFlag(flag);
    setShowFinancingModal(true);
  };

  const handleOpenClosedFinancingModal = (flag: NewsReleaseFlag) => {
    setSelectedFlag(flag);
    setShowClosedFinancingModal(true);
  };

  const handleFinancingCreated = async (financingId?: number) => {
    // After financing is created via CreateFinancingModal, mark the flag as
    // reviewed AND link the created financing so it can later be closed.
    if (selectedFlag) {
      try {
        // Mark the flag as reviewed_financing and link the financing record
        await fetch(
          `${process.env.NEXT_PUBLIC_API_URL}/news-flags/${selectedFlag.id}/mark-reviewed/`,
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              Authorization: `Bearer ${localStorage.getItem("accessToken")}`,
            },
            body: JSON.stringify({
              notes: "Financing created from news flag",
              financing_id: financingId,
            }),
          },
        );
      } catch (err) {
        console.error("Failed to mark flag as reviewed:", err);
      }
    }

    setShowFinancingModal(false);
    setSelectedFlag(null);
    fetchFlags();
  };

  const handleClosedFinancingCreated = () => {
    setShowClosedFinancingModal(false);
    setSelectedFlag(null);
    fetchFlags();
  };

  const handleCloseFinancingModal = () => {
    setShowFinancingModal(false);
    setSelectedFlag(null);
  };

  const handleCloseClosedFinancingModal = () => {
    setShowClosedFinancingModal(false);
    setSelectedFlag(null);
  };

  const handleDismissFlag = async () => {
    if (!selectedFlag) return;

    try {
      setSubmitting(true);
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/news-flags/${selectedFlag.id}/dismiss/`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${localStorage.getItem("accessToken")}`,
          },
          body: JSON.stringify({ notes: dismissNotes }),
        },
      );

      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(errorData.error || "Failed to dismiss flag");
      }

      alert("Flag dismissed successfully!");
      setShowDismissModal(false);
      setSelectedFlag(null);
      setDismissNotes("");
      fetchFlags();
    } catch (err: any) {
      alert(`Error: ${err.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleCloseFinancing = async () => {
    if (!selectedFlag) return;

    try {
      setSubmitting(true);
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/news-flags/${selectedFlag.id}/close-financing/`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${localStorage.getItem("accessToken")}`,
          },
          body: JSON.stringify({
            closing_date: closingDate || undefined,
          }),
        },
      );

      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(errorData.error || "Failed to close financing");
      }

      const data = await response.json();
      alert(
        `Financing closed successfully! ${data.financing?.company_name || ""}`,
      );
      setShowCloseFinancingModal(false);
      setSelectedFlag(null);
      setClosingDate("");
      fetchFlags();
    } catch (err: any) {
      alert(`Error: ${err.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  if (!user?.is_superuser) {
    return (
      <div className="text-center py-12">
        <h1 className="text-2xl font-bold text-slate-100 mb-4">
          Access Denied
        </h1>
        <p className="text-slate-400">Only superusers can access this page.</p>
      </div>
    );
  }

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-slate-100 mb-2">
          News Release Financing Flags
        </h1>
        <p className="text-slate-400">
          Review news releases flagged for potential financing announcements
        </p>
      </div>

      {/* Status Filter */}
      <div className="mb-6 flex gap-2">
        {["pending", "reviewed_financing", "reviewed_false_positive"].map(
          (status) => (
            <button
              key={status}
              onClick={() => setStatusFilter(status)}
              className={`px-4 py-2 rounded-lg transition-colors ${
                statusFilter === status
                  ? "bg-gold-500 text-slate-900"
                  : "bg-slate-800 text-slate-400 hover:bg-slate-700"
              }`}
            >
              {status
                .replace("_", " ")
                .replace(/\b\w/g, (l) => l.toUpperCase())}
            </button>
          ),
        )}
      </div>

      {/* Queue tools */}
      {statusFilter === "pending" && flags.length > 0 && (
        <div className="mb-6 bg-slate-800/50 border border-slate-700 rounded-lg p-4 flex flex-col gap-3">
          <div className="flex flex-col sm:flex-row gap-3 sm:items-center">
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter by company or headline"
              className="flex-1 bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-200"
            />
            <label className="flex items-center gap-2 text-sm text-slate-300">
              <input
                type="checkbox"
                checked={groupByCompany}
                onChange={(e) => setGroupByCompany(e.target.checked)}
              />
              Group by company
            </label>
            <span className="text-sm text-slate-400">
              {visibleFlags.length} of {flags.length} shown
              {selected.size > 0 ? ` · ${selected.size} selected` : ""}
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" size="sm" onClick={selectAllShown}>
              Select all shown
            </Button>
            <Button variant="secondary" size="sm" onClick={selectSuperseded}>
              Select announcements superseded by a closing
            </Button>
            <Button variant="secondary" size="sm" onClick={() => setSelected(new Set())}>
              Clear
            </Button>
            <Button
              variant="primary"
              size="sm"
              onClick={handleBulkDismiss}
              disabled={selected.size === 0 || bulkBusy}
            >
              {bulkBusy ? "Dismissing…" : `Dismiss selected (${selected.size})`}
            </Button>
          </div>
        </div>
      )}

      {/* Loading/Error States */}
      {loading && (
        <div className="text-center py-12">
          <div className="animate-spin w-8 h-8 border-2 border-gold-500 border-t-transparent rounded-full mx-auto" />
        </div>
      )}

      {error && (
        <div className="bg-red-500/10 border border-red-500/50 rounded-lg p-4 mb-6">
          <p className="text-red-400">{error}</p>
        </div>
      )}

      {/* Flags List */}
      {!loading && !error && flags.length === 0 && (
        <div className="text-center py-12">
          <p className="text-slate-400">No {statusFilter} flags found.</p>
        </div>
      )}

      {!loading && !error && flags.length > 0 && visibleFlags.length === 0 && (
        <div className="text-center py-12">
          <p className="text-slate-400">No flags match &quot;{query}&quot;.</p>
        </div>
      )}

      {!loading && !error && visibleFlags.length > 0 && (
        <div className="space-y-4">
          {visibleFlags.map((flag, idx) => (
            <React.Fragment key={flag.id}>
            {groupByCompany &&
              (idx === 0 || visibleFlags[idx - 1].company_id !== flag.company_id) && (
                <h2 className="text-sm uppercase tracking-wider text-slate-500 pt-4 first:pt-0">
                  {flag.company_name} ·{" "}
                  {visibleFlags.filter((f) => f.company_id === flag.company_id).length}
                </h2>
              )}
            <div
              className={`bg-slate-800/50 border rounded-lg p-6 ${selected.has(flag.id) ? "border-gold-500/60" : "border-slate-700"}`}
            >
              <div className="flex items-start justify-between mb-4">
                {flag.status === "pending" && (
                  <input
                    type="checkbox"
                    className="mt-1.5 mr-4"
                    checked={selected.has(flag.id)}
                    onChange={() => toggleSelected(flag.id)}
                    aria-label={`Select ${flag.news_title}`}
                  />
                )}
                <div className="flex-1">
                  <h3 className="text-lg font-semibold text-slate-100 mb-1">
                    {flag.company_name}
                  </h3>
                  <p className="text-slate-300 mb-2">{flag.news_title}</p>
                  <div className="flex items-center gap-4 text-sm text-slate-400">
                    <span>
                      Release Date:{" "}
                      {/* T00:00:00: date-only strings otherwise show the
                          previous day in EST */}
                      {new Date(
                        `${flag.news_date}T00:00:00`,
                      ).toLocaleDateString()}
                    </span>
                    <span>
                      Flagged: {new Date(flag.flagged_at).toLocaleDateString()}
                    </span>
                  </div>
                </div>
                {flag.status === "pending" && (
                  <div className="flex gap-2 flex-wrap">
                    <Button
                      variant="primary"
                      onClick={() => handleOpenFinancingModal(flag)}
                      size="sm"
                    >
                      Create Financing
                    </Button>
                    <Button
                      variant="primary"
                      onClick={() => handleOpenClosedFinancingModal(flag)}
                      size="sm"
                      className="bg-emerald-600 hover:bg-emerald-700"
                    >
                      + Add Closed Financing
                    </Button>
                    <Button
                      variant="secondary"
                      onClick={() => {
                        setSelectedFlag(flag);
                        setShowDismissModal(true);
                      }}
                      size="sm"
                    >
                      Dismiss
                    </Button>
                  </div>
                )}
                {flag.status === "reviewed_financing" &&
                  flag.created_financing_id && (
                    <div className="flex gap-2">
                      <Button
                        variant="primary"
                        onClick={() => {
                          setSelectedFlag(flag);
                          setShowCloseFinancingModal(true);
                        }}
                        size="sm"
                      >
                        Close Financing
                      </Button>
                    </div>
                  )}
              </div>

              {/* Detected Keywords */}
              <div className="mb-4">
                <p className="text-sm text-slate-500 mb-2">
                  Detected Keywords:
                </p>
                <div className="flex flex-wrap gap-2">
                  {flag.detected_keywords.map((keyword, idx) => (
                    <span
                      key={idx}
                      className="px-2 py-1 bg-gold-500/20 text-gold-400 text-xs rounded"
                    >
                      {keyword}
                    </span>
                  ))}
                </div>
              </div>

              {/* News Release Link */}
              <a
                href={flag.news_url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-sm text-gold-400 hover:text-gold-300"
              >
                View News Release →
              </a>

              {/* Review Info */}
              {flag.status !== "pending" && (
                <div className="mt-4 pt-4 border-t border-slate-700">
                  <p className="text-sm text-slate-400">
                    Reviewed by {flag.reviewed_by} on{" "}
                    {flag.reviewed_at &&
                      new Date(flag.reviewed_at).toLocaleDateString()}
                  </p>
                  {flag.review_notes && (
                    <p className="text-sm text-slate-500 mt-1">
                      {flag.review_notes}
                    </p>
                  )}
                </div>
              )}
            </div>
            </React.Fragment>
          ))}
        </div>
      )}

      {/* Create Financing Modal - using the same component as company detail pages */}
      {showFinancingModal && selectedFlag && (
        <CreateFinancingModal
          companyId={selectedFlag.company_id}
          companyName={selectedFlag.company_name}
          accessToken={accessToken}
          onClose={handleCloseFinancingModal}
          onCreateComplete={handleFinancingCreated}
        />
      )}

      {/* Create Closed Financing Modal - multi-step wizard for closed financings */}
      {showClosedFinancingModal && selectedFlag && (
        <CreateClosedFinancingModal
          flag={selectedFlag}
          accessToken={accessToken}
          onClose={handleCloseClosedFinancingModal}
          onCreateComplete={handleClosedFinancingCreated}
        />
      )}

      {/* Dismiss Modal */}
      {showDismissModal && selectedFlag && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center p-4 z-50">
          <div className="bg-slate-800 rounded-lg p-6 max-w-md w-full max-h-[calc(100dvh-2rem)] overflow-y-auto overscroll-contain">
            <h2 className="text-xl font-bold text-slate-100 mb-4">
              Dismiss Flag
            </h2>
            <p className="text-slate-400 mb-4">
              Are you sure you want to dismiss this flag as a false positive?
            </p>
            <div className="mb-4">
              <label className="block text-sm font-medium text-slate-300 mb-1">
                Reason (optional)
              </label>
              <textarea
                value={dismissNotes}
                onChange={(e) => setDismissNotes(e.target.value)}
                className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100"
                rows={3}
                placeholder="Why is this a false positive?"
              />
            </div>
            <div className="flex gap-3">
              <Button
                variant="secondary"
                onClick={handleDismissFlag}
                disabled={submitting}
                className="flex-1"
              >
                {submitting ? "Dismissing..." : "Dismiss Flag"}
              </Button>
              <Button
                variant="primary"
                onClick={() => {
                  setShowDismissModal(false);
                  setSelectedFlag(null);
                  setDismissNotes("");
                }}
                disabled={submitting}
              >
                Cancel
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Close Financing Modal */}
      {showCloseFinancingModal && selectedFlag && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center p-4 z-50">
          <div className="bg-slate-800 rounded-lg p-6 max-w-md w-full max-h-[calc(100dvh-2rem)] overflow-y-auto overscroll-contain">
            <h2 className="text-xl font-bold text-slate-100 mb-4">
              Close Financing
            </h2>
            <p className="text-slate-400 mb-4">
              Mark this financing as closed. This will add it to the Closed
              Financings page and remove it from the news-flags queue.
            </p>
            <div className="mb-4 p-3 bg-slate-900 rounded-lg">
              <p className="text-sm text-slate-300">
                <span className="text-slate-500">Company:</span>{" "}
                {selectedFlag.company_name}
              </p>
              <p className="text-sm text-slate-300 mt-1">
                <span className="text-slate-500">News:</span>{" "}
                {selectedFlag.news_title}
              </p>
            </div>
            <div className="mb-4">
              <label
                htmlFor="closing-date"
                className="block text-sm font-medium text-slate-300 mb-1"
              >
                Closing Date (optional)
              </label>
              <input
                type="date"
                id="closing-date"
                value={closingDate}
                onChange={(e) => setClosingDate(e.target.value)}
                className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-100"
                title="Closing date for the financing"
              />
              <p className="text-xs text-slate-500 mt-1">
                Leave blank to use the news release date
              </p>
            </div>
            <div className="flex gap-3">
              <Button
                variant="primary"
                onClick={handleCloseFinancing}
                disabled={submitting}
                className="flex-1"
              >
                {submitting ? "Closing..." : "Close Financing"}
              </Button>
              <Button
                variant="secondary"
                onClick={() => {
                  setShowCloseFinancingModal(false);
                  setSelectedFlag(null);
                  setClosingDate("");
                }}
                disabled={submitting}
              >
                Cancel
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

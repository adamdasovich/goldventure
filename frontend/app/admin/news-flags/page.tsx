"use client";

import React, { useState, useEffect, useMemo } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import { CreateFinancingModal } from "@/components/company/CreateFinancingModal";
import { CreateClosedFinancingModal } from "@/components/company/CreateClosedFinancingModal";
import {
  STAGE_LABELS,
  moneyLabel,
  type ExtractionStage,
} from "@/lib/financing";

interface NewsReleaseFlag {
  id: number;
  company_name: string;
  company_id: number;
  news_release_id: number;
  news_title: string;
  news_url: string;
  news_date: string;
  detected_keywords: string[];
  jev_financing_type?: string | null;
  jev_stage?: string | null;
  // Claude's read of the release, once extracted (on form open or in bulk)
  extracted_stage?: ExtractionStage | null;
  extracted_confidence?: number | null;
  extracted_total_amount?: string | null;
  /** full_text | fetched | browser | summary; "summary" is a title-only read. */
  extracted_source?: string | null;
  status: string;
  flagged_at: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_financing_id: number | null;
  review_notes: string;
}

/** A recorded round offered by /news-flags/{id}/rounds/ for "Superseded". */
interface RecordedRound {
  id: number;
  financing_type: string;
  announced_date: string;
  closing_date: string | null;
  amount: string | null;
  is_closed: boolean;
}

// Same window as the backend's match_round (ROUND_WINDOW_DAYS): a step more
// than this long before a closing is not treated as part of its round.
const ROUND_WINDOW_MS = 240 * 86400000;

export default function NewsFlagsPage() {
  const { user, accessToken } = useAuth();
  const [flags, setFlags] = useState<NewsReleaseFlag[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // Outcome of the last action, shown inline (the page used to alert()).
  const [notice, setNotice] = useState<{
    kind: "ok" | "error";
    text: string;
  } | null>(null);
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
  // "Superseded": link a step of a recorded round to that round instead of
  // dismissing it (a dismissal puts the title on the suppression list).
  const [supersedeRounds, setSupersedeRounds] = useState<
    RecordedRound[] | null
  >(null);
  const [supersedeReason, setSupersedeReason] = useState("");
  const [supersedeChoice, setSupersedeChoice] = useState<number | null>(null);
  const [supersedeLoading, setSupersedeLoading] = useState(false);

  // The admin layout renders this page only once the auth state has loaded,
  // so the token is already here. The raw localStorage reads this replaces
  // sent "Bearer null" when it was missing.
  const authHeader = (): Record<string, string> =>
    accessToken ? { Authorization: `Bearer ${accessToken}` } : {};

  // A status-tab change shows the spinner in the same render; the effect
  // below only starts the request (the page starts loading).
  const [fetchedStatus, setFetchedStatus] = useState(statusFilter);
  if (fetchedStatus !== statusFilter) {
    setFetchedStatus(statusFilter);
    setLoading(true);
  }

  // The request itself: state is set only in its handlers. reloadFlags()
  // below adds the spinner for the refetch after an action.
  const fetchFlags = () =>
    fetch(
      `${process.env.NEXT_PUBLIC_API_URL}/news-flags/?status=${statusFilter}`,
      {
        headers: {
          ...authHeader(),
        },
      },
    )
      .then(async (response) => {
        if (!response.ok) throw new Error("Failed to fetch news flags");

        const data = await response.json();
        setFlags(data);
      })
      .catch((err) => {
        setError((err as Error).message);
      })
      .finally(() => setLoading(false));

  const reloadFlags = () => {
    setLoading(true);
    return fetchFlags();
  };

  useEffect(() => {
    fetchFlags();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- fetchFlags is recreated each render; depending on it would refetch in a loop
  }, [statusFilter]);

  const CLOSING_RE = /\b(clos(e|es|ed|ing)|complet(e|es|ed|ion))\b/i;

  // What a round's releases are, as Claude read them; the title is the
  // fallback for a flag not read yet. One definition, used by both
  // selection buttons — and mirrored in the backend's
  // supersede_recorded_flags (EARLIER_STAGES / CLOSING_RE).
  const isFinalClosing = (f: NewsReleaseFlag) =>
    f.extracted_stage
      ? f.extracted_stage === "final_closing"
      : CLOSING_RE.test(f.news_title);
  const isEarlierStep = (f: NewsReleaseFlag) =>
    f.extracted_stage
      ? f.extracted_stage === "announcement" ||
        f.extracted_stage === "upsize" ||
        f.extracted_stage === "tranche_closing"
      : !CLOSING_RE.test(f.news_title);

  // Stage filter: what Claude read in the release. "title_only" is any
  // stage whose read came from the title alone; "unread" has no read yet.
  type StageFilter = ExtractionStage | "all" | "title_only" | "unread";
  const [stageFilter, setStageFilter] = useState<StageFilter>("all");
  // Oldest first within a company: a round is processed announcement ->
  // upsize -> tranche -> closing, in the order the releases came out.
  const [oldestFirst, setOldestFirst] = useState(true);

  const stageOf = (f: NewsReleaseFlag): ExtractionStage | null =>
    f.extracted_stage ?? null;
  // The backend's own definition of a title-only read, and what
  // `extract_financing_terms --title-only` re-runs. Confidence is a
  // separate axis: a full-text read can score low, and a title-only read
  // is capped at 0.3 but not defined by it.
  const isTitleOnly = (f: NewsReleaseFlag) => f.extracted_source === "summary";

  const stageCounts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const f of flags) {
      const s = stageOf(f) ?? "unread";
      c[s] = (c[s] || 0) + 1;
      if (isTitleOnly(f)) c.title_only = (c.title_only || 0) + 1;
    }
    return c;
  }, [flags]);

  const visibleFlags = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = flags.filter((f) => {
      if (
        q &&
        !f.company_name.toLowerCase().includes(q) &&
        !f.news_title.toLowerCase().includes(q)
      )
        return false;
      if (stageFilter === "all") return true;
      if (stageFilter === "unread") return !f.extracted_stage;
      if (stageFilter === "title_only") return isTitleOnly(f);
      return f.extracted_stage === stageFilter;
    });
    if (!groupByCompany) return list;
    const dir = oldestFirst ? 1 : -1;
    return [...list].sort(
      (a, b) =>
        a.company_name.localeCompare(b.company_name) ||
        (a.news_date < b.news_date
          ? -dir
          : a.news_date > b.news_date
            ? dir
            : 0),
    );
  }, [flags, query, groupByCompany, stageFilter, oldestFirst]);

  const ageLabel = (iso: string) => {
    const days = Math.round(
      // eslint-disable-next-line react-hooks/purity -- a day-granular age label; reading the clock on each render is intended
      (Date.now() - new Date(`${iso}T00:00:00`).getTime()) / 86400000,
    );
    if (days < 31) return `${days}d ago`;
    if (days < 365) return `${Math.round(days / 30)} mo ago`;
    return `${(days / 365).toFixed(1)} y ago`;
  };

  const toggleSelected = (id: number) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const selectAllShown = () =>
    setSelected(
      new Set(
        visibleFlags.filter((f) => f.status === "pending").map((f) => f.id),
      ),
    );

  // For every company that has a FINAL closing in the queue (as Claude read
  // it, or by title wording where nothing was read), select the earlier
  // steps of that round: the announcement, any upsize and any tranche dated
  // on or before a closing and no more than the round window before it.
  // This is only a candidate list: "Link selected to their round" matches
  // each flag to a recorded round on the server and leaves any it cannot
  // place pending, so two rounds of one company are never folded together
  // (company and date alone used to be enough to select, and dismiss, a
  // separate new round).
  const selectSuperseded = () => {
    const byCompany = new Map<number, NewsReleaseFlag[]>();
    for (const f of flags) {
      if (f.status !== "pending") continue;
      byCompany.set(f.company_id, [...(byCompany.get(f.company_id) || []), f]);
    }
    const day = (iso: string) => new Date(`${iso}T00:00:00`).getTime();
    const ids = new Set<number>();
    for (const list of byCompany.values()) {
      const finals = list.filter(isFinalClosing).map((f) => day(f.news_date));
      if (finals.length === 0) continue;
      for (const f of list) {
        if (!isEarlierStep(f)) continue;
        const t = day(f.news_date);
        if (finals.some((c) => t <= c && c - t <= ROUND_WINDOW_MS))
          ids.add(f.id);
      }
    }
    setSelected(ids);
  };

  // Link each selected flag to the recorded round it is a step of. Flags the
  // server cannot place on exactly one round stay pending and stay selected.
  const handleBulkSupersede = async () => {
    if (selected.size === 0) return;
    try {
      setBulkBusy(true);
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/news-flags/bulk-supersede/`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...authHeader(),
          },
          body: JSON.stringify({ flag_ids: Array.from(selected) }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Linking failed");
      const unmatched: { id: number; company_name: string; reason: string }[] =
        data.unmatched || [];
      setNotice({
        kind: unmatched.length ? "error" : "ok",
        text:
          `${data.linked ?? 0} flag(s) linked to their round.` +
          (unmatched.length
            ? ` ${unmatched.length} left pending and still selected: ` +
              unmatched
                .map((u) => `${u.company_name} (${u.reason})`)
                .join("; ") +
              '. Use "Superseded…" on each to pick the round.'
            : ""),
      });
      setSelected(new Set(unmatched.map((u) => u.id)));
      reloadFlags();
    } catch (err) {
      setNotice({ kind: "error", text: (err as Error).message });
    } finally {
      setBulkBusy(false);
    }
  };

  const openSupersede = async (flag: NewsReleaseFlag) => {
    setSelectedFlag(flag);
    setSupersedeRounds([]);
    setSupersedeReason("Loading recorded rounds…");
    setSupersedeChoice(null);
    setSupersedeLoading(true);
    try {
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/news-flags/${flag.id}/rounds/`,
        {
          headers: {
            ...authHeader(),
          },
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Could not load rounds");
      setSupersedeRounds(data.rounds || []);
      setSupersedeChoice(data.match_id ?? null);
      setSupersedeReason(
        data.match_id
          ? `Matched round #${data.match_id}.`
          : data.reason || "No round matched; pick one.",
      );
    } catch (err) {
      setSupersedeReason((err as Error).message);
    } finally {
      setSupersedeLoading(false);
    }
  };

  const closeSupersede = () => {
    setSupersedeRounds(null);
    setSelectedFlag(null);
    setSupersedeChoice(null);
    setSupersedeReason("");
  };

  const handleSupersede = async () => {
    if (!selectedFlag || supersedeChoice === null) return;
    try {
      setSubmitting(true);
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/news-flags/${selectedFlag.id}/supersede/`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...authHeader(),
          },
          body: JSON.stringify({ financing_id: supersedeChoice }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Linking failed");
      setNotice({
        kind: "ok",
        text: `Flag linked to financing #${data.created_financing_id}.`,
      });
      closeSupersede();
      reloadFlags();
    } catch (err) {
      // Shown in the modal too: a refusal (an open round) says which flow
      // to use instead, and the page notice sits behind the overlay.
      setSupersedeReason((err as Error).message);
      setNotice({ kind: "error", text: (err as Error).message });
    } finally {
      setSubmitting(false);
    }
  };

  const handleBulkDismiss = async () => {
    if (selected.size === 0) return;
    // The note is what a later reader sees on the flag. Steps of a round
    // already on file are not dismissed: "Link selected to their round"
    // records them against it.
    const reason = prompt(
      `Dismiss ${selected.size} flag${selected.size === 1 ? "" : "s"} as not a financing. Reason (kept on each flag):`,
      "Not a financing",
    );
    if (reason === null) return;
    try {
      setBulkBusy(true);
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/news-flags/bulk-dismiss/`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...authHeader(),
          },
          body: JSON.stringify({
            flag_ids: Array.from(selected),
            notes: reason.trim() || "Not a financing",
          }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Bulk dismiss failed");
      setNotice({
        kind: "ok",
        text: `${data.dismissed ?? selected.size} flag(s) dismissed.`,
      });
      setSelected(new Set());
      reloadFlags();
    } catch (err) {
      setNotice({ kind: "error", text: (err as Error).message });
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

  // The wizard sends source_news_flag_id with the financing, and the backend
  // links flag and round in the same transaction — the second "mark
  // reviewed" request that used to live here could fail on its own and
  // leave a pending flag beside an unlinked round.
  const handleFinancingCreated = (_financingId?: number, message?: string) => {
    if (message) setNotice({ kind: "ok", text: message });
    setShowFinancingModal(false);
    setSelectedFlag(null);
    reloadFlags();
  };

  // Once the closing flag is reviewed it leaves the pending list, so the
  // "select superseded" button can no longer see a closing for that
  // company. Select the round's earlier steps NOW, while the closing flag
  // is still in hand, so the next click is "Link selected to their round".
  const selectEarlierStepsOf = (closing: NewsReleaseFlag) => {
    const closedAt = new Date(`${closing.news_date}T00:00:00`).getTime();
    const ids = flags
      .filter(
        (f) =>
          f.id !== closing.id &&
          f.status === "pending" &&
          f.company_id === closing.company_id &&
          f.news_date <= closing.news_date &&
          closedAt - new Date(`${f.news_date}T00:00:00`).getTime() <=
            ROUND_WINDOW_MS &&
          isEarlierStep(f),
      )
      .map((f) => f.id);
    setSelected(new Set(ids));
    return ids.length;
  };

  const handleClosedFinancingCreated = (message?: string) => {
    const n = selectedFlag ? selectEarlierStepsOf(selectedFlag) : 0;
    const text =
      (message || "") +
      (n
        ? ` ${n} earlier step${n === 1 ? "" : "s"} of this round selected: press "Link selected to their round" to record ${n === 1 ? "it" : "them"} against it.`
        : "");
    if (text.trim()) setNotice({ kind: "ok", text: text.trim() });
    setShowClosedFinancingModal(false);
    setSelectedFlag(null);
    reloadFlags();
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
            ...authHeader(),
          },
          body: JSON.stringify({ notes: dismissNotes }),
        },
      );

      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(errorData.error || "Failed to dismiss flag");
      }

      setNotice({ kind: "ok", text: "Flag dismissed." });
      setShowDismissModal(false);
      setSelectedFlag(null);
      setDismissNotes("");
      reloadFlags();
    } catch (err) {
      setNotice({ kind: "error", text: (err as Error).message });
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
            ...authHeader(),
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
      setNotice({
        kind: "ok",
        text: `Financing #${data.financing_id} closed for ${selectedFlag.company_name}.`,
      });
      setShowCloseFinancingModal(false);
      setSelectedFlag(null);
      setClosingDate("");
      reloadFlags();
    } catch (err) {
      setNotice({ kind: "error", text: (err as Error).message });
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
            <label className="flex items-center gap-2 text-sm text-slate-300">
              <input
                type="checkbox"
                checked={oldestFirst}
                onChange={(e) => setOldestFirst(e.target.checked)}
                disabled={!groupByCompany}
              />
              Oldest first
            </label>
            <span className="text-sm text-slate-400">
              {visibleFlags.length} of {flags.length} shown
              {selected.size > 0 ? ` · ${selected.size} selected` : ""}
            </span>
          </div>
          {/* Stage chips: process final closings first, then the rest. */}
          <div className="flex flex-wrap gap-2 text-xs">
            {(
              [
                ["all", "All"],
                ["final_closing", "Final closing"],
                ["tranche_closing", "Tranche"],
                ["upsize", "Upsize"],
                ["announcement", "Announcement"],
                ["other", "Other"],
                ["title_only", "Title-only read"],
                ["unread", "Not read"],
              ] as [StageFilter, string][]
            ).map(([value, label]) => {
              const n =
                value === "all" ? flags.length : stageCounts[value] || 0;
              if (value !== "all" && n === 0) return null;
              return (
                <button
                  key={value}
                  type="button"
                  onClick={() => setStageFilter(value)}
                  className={`px-2.5 py-1 rounded-full border transition-colors ${
                    stageFilter === value
                      ? "border-gold-500 bg-gold-500/15 text-gold-300"
                      : "border-slate-700 text-slate-400 hover:border-slate-500"
                  }`}
                >
                  {label} · {n}
                </button>
              );
            })}
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" size="sm" onClick={selectAllShown}>
              Select all shown
            </Button>
            <Button variant="secondary" size="sm" onClick={selectSuperseded}>
              Select steps superseded by a final closing
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setSelected(new Set())}
            >
              Clear
            </Button>
            <Button
              variant="primary"
              size="sm"
              onClick={handleBulkSupersede}
              disabled={selected.size === 0 || bulkBusy}
            >
              {bulkBusy
                ? "Working…"
                : `Link selected to their round (${selected.size})`}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={handleBulkDismiss}
              disabled={selected.size === 0 || bulkBusy}
            >
              {bulkBusy
                ? "Working…"
                : `Dismiss selected as not a financing (${selected.size})`}
            </Button>
          </div>
        </div>
      )}

      {notice && (
        <div
          role="status"
          className={`mb-6 flex items-start justify-between gap-4 rounded-lg border p-4 text-sm ${
            notice.kind === "ok"
              ? "bg-emerald-900/30 border-emerald-700/50 text-emerald-300"
              : "bg-red-500/10 border-red-500/50 text-red-400"
          }`}
        >
          <span>{notice.text}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="text-slate-400 hover:text-white"
            aria-label="Dismiss notice"
          >
            ×
          </button>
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
                (idx === 0 ||
                  visibleFlags[idx - 1].company_id !== flag.company_id) && (
                  <h2 className="text-sm uppercase tracking-wider text-slate-500 pt-4 first:pt-0">
                    {flag.company_name} ·{" "}
                    {
                      visibleFlags.filter(
                        (f) => f.company_id === flag.company_id,
                      ).length
                    }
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
                        <span className="text-slate-500">
                          {" "}
                          · {ageLabel(flag.news_date)}
                        </span>
                      </span>
                      <span>
                        Flagged:{" "}
                        {new Date(flag.flagged_at).toLocaleDateString()}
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
                        onClick={() => openSupersede(flag)}
                        size="sm"
                        title="A step of a round already recorded: link it to that round"
                      >
                        Superseded…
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

                {/* What Claude read in the release: the stage is what decides
                    which button to press, so it sits above the keywords. */}
                {flag.extracted_stage && (
                  <div className="mb-3 flex items-center gap-2 flex-wrap text-sm">
                    <span
                      className={`px-2 py-0.5 rounded text-xs font-medium ${
                        flag.extracted_stage === "final_closing"
                          ? "bg-emerald-500/20 text-emerald-300"
                          : flag.extracted_stage === "tranche_closing"
                            ? "bg-amber-500/20 text-amber-300"
                            : flag.extracted_stage === "upsize"
                              ? "bg-orange-500/20 text-orange-300"
                              : flag.extracted_stage === "announcement"
                                ? "bg-sky-500/20 text-sky-300"
                                : "bg-slate-600/40 text-slate-300"
                      }`}
                    >
                      {STAGE_LABELS[flag.extracted_stage]}
                    </span>
                    {flag.extracted_total_amount && (
                      <span className="text-slate-300">
                        {moneyLabel(flag.extracted_total_amount)}
                      </span>
                    )}
                    {typeof flag.extracted_confidence === "number" && (
                      <span className="text-slate-500 text-xs">
                        {Math.round(flag.extracted_confidence * 100)}%
                        confidence
                      </span>
                    )}
                  </div>
                )}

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
          flag={selectedFlag}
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

      {/* Superseded Modal: link the flag to its recorded round */}
      {supersedeRounds !== null && selectedFlag && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center p-4 z-50">
          <div className="bg-slate-800 rounded-lg p-6 max-w-md w-full max-h-[calc(100dvh-2rem)] overflow-y-auto overscroll-contain">
            <h2 className="text-xl font-bold text-slate-100 mb-2">
              Superseded: link to round
            </h2>
            <p className="text-slate-400 mb-4 text-sm">
              For a step of a round already on file: any step of a closed round,
              or the announcement of an open one. The flag is marked reviewed
              and linked to the round; it is not dismissed, so its title is not
              suppressed. Linking records nothing the release says, so an
              upsize, tranche or closing of an open round is refused: record it
              with Create Financing (upsize) or + Add Closed Financing (tranche,
              closing).
            </p>
            <p className="text-sm text-slate-300 mb-3">{supersedeReason}</p>
            {supersedeLoading ? null : supersedeRounds.length === 0 ? (
              <p className="text-sm text-slate-500 mb-4">
                No recorded rounds for {selectedFlag.company_name} around this
                release.
              </p>
            ) : (
              <fieldset className="mb-4 space-y-2">
                <legend className="sr-only">Recorded rounds</legend>
                {supersedeRounds.map((r) => (
                  <label
                    key={r.id}
                    className="flex items-start gap-3 rounded-lg border border-slate-700 p-3 text-sm text-slate-300 min-h-11"
                  >
                    <input
                      type="radio"
                      name="supersede-round"
                      className="mt-1"
                      checked={supersedeChoice === r.id}
                      onChange={() => setSupersedeChoice(r.id)}
                    />
                    <span>
                      #{r.id} · {r.financing_type.replace(/_/g, " ")} ·{" "}
                      {moneyLabel(r.amount)}
                      <span className="block text-slate-500">
                        Announced {r.announced_date}
                        {r.closing_date
                          ? ` · closed ${r.closing_date}`
                          : r.is_closed
                            ? " · closed"
                            : " · open"}
                      </span>
                    </span>
                  </label>
                ))}
              </fieldset>
            )}
            <div className="flex gap-3">
              <Button
                variant="primary"
                onClick={handleSupersede}
                disabled={submitting || supersedeChoice === null}
                className="flex-1"
              >
                {submitting ? "Linking..." : "Link to round"}
              </Button>
              <Button
                variant="secondary"
                onClick={closeSupersede}
                disabled={submitting}
              >
                Cancel
              </Button>
            </div>
          </div>
        </div>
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
              Mark this financing as closed at its announced terms. It moves to
              the Closed Financings page and leaves this queue. If the closing
              amount differs, use &quot;+ Add Closed Financing&quot; on the
              closing release instead.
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

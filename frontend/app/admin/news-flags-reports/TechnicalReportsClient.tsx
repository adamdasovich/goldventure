"use client";

import React, { useEffect, useMemo, useState } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import { DoneList } from "@/components/admin/reports/DoneList";
import { FlagCard } from "@/components/admin/reports/FlagCard";
import { JobQueue } from "@/components/admin/reports/JobQueue";
import { ReasonDialog } from "@/components/admin/reports/ReasonDialog";
import { SubmitDocumentModal } from "@/components/admin/reports/SubmitDocumentModal";
import { authorizedFetch } from "@/lib/api";
import {
  NO_REPORT_NOTES,
  approvalNotice,
  fileName,
  flagWho,
  groupFlags,
  heldPick,
  shortlistNote,
  siblingNote,
  submitNotice,
  tabFrom,
  waitingJobs,
  type FlagGroup,
  type HuntCandidate,
  type ReportFlag,
  type Tab,
} from "@/lib/reportFlags";

// What the flag endpoints answer with.
interface Answer {
  error?: string;
  hunt_status?: string;
  processing_job_id?: number;
  job_status?: string;
  job_created?: boolean;
}

// A copy of `record` without `key`: per-flag state is dropped when a request
// starts or ends.
function without<T>(record: Record<number, T>, key: number): Record<number, T> {
  const next = { ...record };
  delete next[key];
  return next;
}

const SECTIONS: { group: FlagGroup; title: string; hint: string }[] = [
  {
    group: "approve",
    title: "Jev picked a document: approve it?",
    hint: "No candidate passed the regex gates, so Jev chose the document and the pick cleared every gate. Approve queues it for the GPU. Not this one keeps the flag here, and that file is never proposed for it again.",
  },
  {
    group: "suggested",
    title: "The hunt found documents and trusted none",
    hint: "PDFs the hunt found on the company's site and did not queue: most are other reports from the same page. Nothing here waits for approval. Each card says whether the hunt is still looking or needs you. A greyed row is one the hunt doubts, and its label says why. Use this only when a row is the report the release announces: it queues that document and closes the flag.",
  },
  {
    group: "unfound",
    title: "Nothing found on the company's site",
    hint: "The hunt found no document for these. Each card says whether it is still looking or needs you. Submit a URL or PDF takes the report's address or an upload.",
  },
];

/**
 * /admin/news-flags-reports: every technical-report flag, the document the
 * nightly hunt found for it, and the GPU queue, on one page (2026-12-07).
 * /admin/document-queue redirects to its Queue tab.
 */
export default function TechnicalReportsClient() {
  const { user } = useAuth();
  const isSuper = !!user?.is_superuser;
  const pathname = usePathname();
  const tab = tabFrom(useSearchParams().get("tab"));
  // The tab is the address's, so a reload or a link lands on it. Next keeps
  // useSearchParams in step with history.replaceState.
  const setTab = (next: Tab) =>
    window.history.replaceState(
      null,
      "",
      next === "todo" ? pathname : `${pathname}?tab=${next}`,
    );

  const [flags, setFlags] = useState<ReportFlag[] | null>(null);
  const [queueCounts, setQueueCounts] = useState<Record<string, number>>({});
  // Flags closed on a job that failed, was cancelled or is gone: the Done
  // tab's count and its "Job failed" list.
  const [stuck, setStuck] = useState<ReportFlag[] | null>(null);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<Record<number, string>>({});
  const [rowErrors, setRowErrors] = useState<Record<number, string>>({});
  const [submitFor, setSubmitFor] = useState<ReportFlag | null>(null);
  const [rejectFor, setRejectFor] = useState<ReportFlag | null>(null);
  const [dismissFor, setDismissFor] = useState<ReportFlag | null>(null);
  const [confirmAll, setConfirmAll] = useState(false);
  const [bulk, setBulk] = useState<{ done: number; total: number } | null>(
    null,
  );

  const reload = () => setVersion((v) => v + 1);

  // Pending flags (with their shortlists), the technical queue's counts and
  // the flags closed on a dead job. A reload keeps the lists on screen until
  // the new ones arrive.
  useEffect(() => {
    if (!isSuper) return;
    let live = true;
    Promise.all([
      authorizedFetch("/news-flags-reports/?status=pending"),
      // The Queue and Done tabs' badges only: a failure in either must not
      // hide the flags.
      authorizedFetch("/document-queue/counts/?source=technical").catch(
        () => null,
      ),
      authorizedFetch(
        "/news-flags-reports/?status=reviewed_processed&job=failed",
      ).catch(() => null),
    ])
      .then(async ([flagsRes, countsRes, stuckRes]) => {
        if (!flagsRes.ok)
          throw new Error(
            `Could not load the report flags (${flagsRes.status})`,
          );
        const rows = await flagsRes.json();
        const counts =
          countsRes && countsRes.ok
            ? await countsRes.json().catch(() => ({}))
            : {};
        const dead =
          stuckRes && stuckRes.ok ? await stuckRes.json().catch(() => []) : [];
        if (!live) return;
        setFlags(Array.isArray(rows) ? rows : []);
        setQueueCounts(counts);
        setStuck(Array.isArray(dead) ? dead : []);
        setError(null);
      })
      .catch((e) => {
        if (live)
          setError((e instanceof Error && e.message) || "The request failed");
      });
    return () => {
      live = false;
    };
  }, [isSuper, version]);

  const groups = useMemo(() => groupFlags(flags || []), [flags]);
  const todo =
    groups.approve.length + groups.suggested.length + groups.unfound.length;

  const post = (flagId: number, action: string, body: object) =>
    authorizedFetch(`/news-flags-reports/${flagId}/${action}/`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

  // One decision on one flag. On success the page says what happened and
  // reads the flags again; on a refusal the endpoint's reason stays on the
  // flag's card, and the flags are still read again, since a refusal usually
  // means the flag changed under the page.
  const act = async (
    flagId: number,
    label: string,
    action: string,
    body: object,
    said: (data: Answer) => string,
    closes: boolean,
  ): Promise<boolean> => {
    setBusy((b) => ({ ...b, [flagId]: label }));
    setRowErrors((errs) => without(errs, flagId));
    try {
      const res = await post(flagId, action, body);
      // A non-JSON body (a proxy error page, say) would otherwise surface as
      // "Unexpected token <".
      const data: Answer = await res.json().catch(() => ({}));
      if (!res.ok) {
        setRowErrors((errs) => ({
          ...errs,
          [flagId]: data.error || `Request failed (${res.status})`,
        }));
        reload();
        return false;
      }
      setNotice(said(data));
      // A decided flag leaves at once; the reload confirms it.
      if (closes)
        setFlags((rows) => rows && rows.filter((f) => f.id !== flagId));
      reload();
      return true;
    } catch (e) {
      setRowErrors((errs) => ({
        ...errs,
        [flagId]: (e instanceof Error && e.message) || "The request failed",
      }));
      return false;
    } finally {
      setBusy((b) => without(b, flagId));
    }
  };

  const takeCandidate = (
    flag: ReportFlag,
    candidate: HuntCandidate,
    place: number,
    total: number,
  ) =>
    act(
      flag.id,
      candidate.url,
      "process-report",
      // No report_type: the release's own headline decides, as it does for
      // a report the hunt queues itself.
      {
        report_url: candidate.url,
        notes: shortlistNote(candidate, place, total),
      },
      (data) =>
        submitNotice(flagWho(flag), data) + siblingNote(flag, flags || []),
      true,
    );

  // One button since 2026-12-07: an approval is queued at once and the GPU's
  // batch days decide when it runs. (The 04:00 deferral saved a droplet when
  // every queued job started one; 8 of the 9 approvals of the 90 days before
  // were queued directly all the same.)
  const approve = (flag: ReportFlag) =>
    act(
      flag.id,
      "approve",
      "approve-pick",
      { process_now: true },
      (data) =>
        approvalNotice(flagWho(flag), false, data) +
        siblingNote(flag, flags || []),
      true,
    );

  const reject = async (flag: ReportFlag, reason: string) => {
    const ok = await act(
      flag.id,
      "reject",
      "reject-pick",
      { reason },
      (data) => approvalNotice(flagWho(flag), true, data),
      false,
    );
    if (ok) setRejectFor(null);
  };

  const dismiss = (flag: ReportFlag, notes: string) =>
    act(
      flag.id,
      "dismiss",
      "dismiss",
      { notes },
      () =>
        `${flagWho(flag)}: dismissed. The card moved to Done.${siblingNote(flag, flags || [])}`,
      true,
    );

  // Every flag of the "No report expected" tab, one request each.
  const dismissAll = async () => {
    const targets = groups.none;
    setConfirmAll(false);
    setBulk({ done: 0, total: targets.length });
    let failed = 0;
    for (let i = 0; i < targets.length; i += 1) {
      try {
        const res = await post(targets[i].id, "dismiss", {
          notes: NO_REPORT_NOTES,
        });
        if (!res.ok) failed += 1;
      } catch {
        failed += 1;
      }
      setBulk({ done: i + 1, total: targets.length });
    }
    setBulk(null);
    setNotice(
      failed
        ? `Dismissed ${targets.length - failed} of ${targets.length} flags; ${failed} could not be dismissed and ${failed === 1 ? "is" : "are"} still listed.`
        : `Dismissed ${targets.length} ${targets.length === 1 ? "flag" : "flags"}.`,
    );
    reload();
  };

  if (!isSuper) {
    return (
      <div className="text-center py-12">
        <h1 className="text-2xl font-bold text-slate-100 mb-4">
          Access Denied
        </h1>
        <p className="text-slate-400">Only superusers can access this page.</p>
      </div>
    );
  }

  // `failed`: flags closed on a job that will never deliver, said on the Done
  // tab in red, since nothing else on the page would show one had happened.
  const tabs: { value: Tab; label: string; count?: number; failed?: number }[] =
    [
      { value: "todo", label: "To do", count: flags ? todo : undefined },
      {
        value: "none",
        label: "No report expected",
        count: flags ? groups.none.length : undefined,
      },
      {
        value: "queue",
        label: "Queue",
        count: flags ? waitingJobs(queueCounts) : undefined,
      },
      { value: "done", label: "Done", failed: stuck?.length || undefined },
    ];

  const card = (flag: ReportFlag, group: FlagGroup) => (
    <FlagCard
      key={flag.id}
      flag={flag}
      group={group}
      busy={busy[flag.id]}
      error={rowErrors[flag.id]}
      onUse={(candidate, place, total) =>
        takeCandidate(flag, candidate, place, total)
      }
      onApprove={() => approve(flag)}
      onReject={() => {
        setRowErrors((errs) => without(errs, flag.id));
        setRejectFor(flag);
      }}
      onOther={() => setSubmitFor(flag)}
      onDismiss={(notes) => dismiss(flag, notes)}
      onDismissOther={() => {
        setRowErrors((errs) => without(errs, flag.id));
        setDismissFor(flag);
      }}
    />
  );

  const firstLoad = flags === null && !error;

  return (
    // Room under the last card while the confirmation is pinned over it.
    <div className={notice ? "pb-28" : undefined}>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-slate-100 mb-2">
          Technical Reports
        </h1>
        <p className="text-slate-400 max-w-3xl">
          Releases that announce a technical report. The nightly hunt looks for
          each report on the company&apos;s site and queues the ones that pass
          its gates; the rest wait here for a decision.
        </p>
      </div>

      <div className="mb-6 flex gap-2 flex-wrap" role="tablist">
        {tabs.map((t) => (
          <button
            key={t.value}
            type="button"
            role="tab"
            aria-selected={tab === t.value}
            onClick={() => setTab(t.value)}
            className={`px-4 py-2 min-h-11 lg:min-h-0 rounded-lg transition-colors ${
              tab === t.value
                ? "bg-gold-500 text-slate-900"
                : "bg-slate-800 text-slate-400 hover:bg-slate-700"
            }`}
          >
            {t.label}
            {t.count !== undefined && (
              <span className="ml-2 opacity-70">{t.count}</span>
            )}
            {t.failed !== undefined && (
              <span className="ml-2 px-1.5 py-0.5 rounded text-xs font-medium bg-red-600 text-white">
                {t.failed} failed
              </span>
            )}
          </button>
        ))}
      </div>

      {error && (
        <div className="bg-red-500/10 border border-red-500/50 rounded-lg p-4 mb-6">
          <p className="text-red-400">{error}</p>
        </div>
      )}

      {/* A link written before 2026-12-07 (the digest's "Approve or
          reject", a flag's notes) arrives on the Queue tab. */}
      {tab !== "todo" && groups.approve.length > 0 && (
        <div className="bg-purple-500/10 border border-purple-500/40 rounded-lg p-4 mb-6 flex items-center justify-between gap-4 flex-wrap">
          <p className="text-purple-200">
            {groups.approve.length === 1
              ? "1 Jev pick waits"
              : `${groups.approve.length} Jev picks wait`}{" "}
            for your approval.
          </p>
          <Button variant="secondary" size="sm" onClick={() => setTab("todo")}>
            Go to To do
          </Button>
        </div>
      )}

      {firstLoad && (tab === "todo" || tab === "none") && (
        <div className="text-center py-12">
          <div className="animate-spin w-8 h-8 border-2 border-gold-500 border-t-transparent rounded-full mx-auto" />
        </div>
      )}

      {tab === "todo" && flags && (
        <>
          {todo === 0 && (
            <p className="text-center py-12 text-slate-400">
              No flag waits for a decision.
            </p>
          )}
          {SECTIONS.map((section) => {
            const rows = groups[section.group];
            if (rows.length === 0) return null;
            return (
              <section key={section.group} className="mb-10">
                <h2 className="text-lg font-semibold text-slate-100 mb-1">
                  {section.title} ({rows.length})
                </h2>
                <p className="text-xs text-slate-500 mb-3 max-w-3xl">
                  {section.hint}
                </p>
                <div className="space-y-3">
                  {rows.map((flag) => card(flag, section.group))}
                </div>
              </section>
            );
          })}
        </>
      )}

      {tab === "none" && flags && (
        <section>
          <div className="flex items-start justify-between gap-4 flex-wrap mb-4">
            <p className="text-sm text-slate-400 max-w-3xl">
              The hunt read these releases as announcing no filed report (a
              study begun, an update, a result that only mentions a study) and
              does not search for one. Look them over, queue any real report
              with Submit a URL or PDF, and dismiss the rest.
            </p>
            {groups.none.length > 0 &&
              (bulk ? (
                <p className="text-sm text-slate-300" role="status">
                  Dismissing {bulk.done} of {bulk.total}...
                </p>
              ) : confirmAll ? (
                <div className="flex gap-2 items-center flex-wrap">
                  <span className="text-sm text-slate-300">
                    Dismiss all {groups.none.length}?
                  </span>
                  <Button variant="primary" size="sm" onClick={dismissAll}>
                    Yes, dismiss
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setConfirmAll(false)}
                  >
                    Keep
                  </Button>
                </div>
              ) : (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => setConfirmAll(true)}
                >
                  Dismiss all {groups.none.length}
                </Button>
              ))}
          </div>
          {groups.none.length === 0 ? (
            <p className="text-center py-12 text-slate-400">
              No flag of this kind.
            </p>
          ) : (
            <div className="space-y-3">
              {groups.none.map((flag) => card(flag, "none"))}
            </div>
          )}
        </section>
      )}

      {/* What the last action did, pinned to the bottom of the screen: at
          the top of the page it was out of sight for anyone part-way down
          the list, and a card that left with nothing said read as a click
          that did nothing (2026-12-07). It stays until closed or replaced.
          Under the dialogs (z-50), over the page. */}
      {notice && (
        <div
          className="fixed bottom-4 left-4 right-4 lg:left-auto lg:w-[34rem] z-40 bg-slate-900 border border-emerald-500/60 rounded-lg shadow-2xl shadow-black/60 p-4 flex items-start justify-between gap-4"
          role="status"
          data-testid="action-notice"
        >
          <p className="text-emerald-300 text-sm break-words min-w-0">
            {notice}
          </p>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="text-emerald-400 hover:text-emerald-200 shrink-0 text-sm min-h-11 lg:min-h-0 px-2 -mr-2 -mt-2 lg:mt-0"
          >
            Close
          </button>
        </div>
      )}

      {tab === "queue" && <JobQueue onChanged={reload} onNotice={setNotice} />}

      {tab === "done" && (
        <DoneList
          stuck={stuck}
          onReopened={(said) => {
            setNotice(said);
            reload();
          }}
        />
      )}

      {submitFor && (
        <SubmitDocumentModal
          flag={submitFor}
          onClose={() => setSubmitFor(null)}
          onDone={(said) => {
            const id = submitFor.id;
            setSubmitFor(null);
            setNotice(said + siblingNote(submitFor, flags || []));
            setFlags((rows) => rows && rows.filter((f) => f.id !== id));
            reload();
          }}
        />
      )}

      {rejectFor && (
        <ReasonDialog
          title="Not this document?"
          placeholder="e.g. the project's older report, not the one this release announces"
          confirmLabel="Reject the pick"
          busyLabel="Rejecting..."
          onConfirm={(reason) => reject(rejectFor, reason)}
          onClose={() => setRejectFor(null)}
          error={rowErrors[rejectFor.id]}
        >
          <p>{fileName(heldPick(rejectFor)?.url || rejectFor.report_url)}</p>
          <p className="text-amber-300 mt-2">
            {rejectFor.hunt_status === "approved"
              ? "This withdraws the approval before the 04:00 hunt queues it. "
              : ""}
            Flag #{rejectFor.id} stays in To do with its other candidates, and
            this file is never proposed for it again. Nothing is queued.
          </p>
        </ReasonDialog>
      )}

      {dismissFor && (
        <ReasonDialog
          title="Dismiss this flag"
          placeholder="Why no report is to be queued for this release"
          confirmLabel="Dismiss"
          busyLabel="Dismissing..."
          required
          onConfirm={async (reason) => {
            const ok = await dismiss(dismissFor, reason);
            if (ok) setDismissFor(null);
          }}
          onClose={() => setDismissFor(null)}
          error={rowErrors[dismissFor.id]}
        >
          <p>
            {dismissFor.company_name}: {dismissFor.news_title}
          </p>
        </ReasonDialog>
      )}
    </div>
  );
}

"use client";

/**
 * Admin: what readers ask Socrates (2026-12-07). The sibling of
 * /admin/socrates-answers, which lists only what may be published: here is
 * every reader question, by reader number and never by name, with what
 * happened to it.
 *
 * Four tabs, named by ?tab= so a link opens one (the company-request mail
 * links ?tab=gaps): Questions (the list, filtered), Interests (companies,
 * topics, weeks), Gaps (names not on file, dead ends) and Ideas (Reader
 * Needs' proposals; ?need=<id> opens one need). Each tab makes its own
 * request and shows its own failure, so one endpoint down leaves the other
 * tabs working.
 *
 * Nothing here publishes. The writes are: asking a reader to offer a
 * dialogue, settling a company request, declining a need.
 *
 * Reads /api/admin/reader-questions/, /api/admin/company-requests/ and
 * /api/admin/reader-needs/ (core/views/reader_questions.py); types and
 * addresses in lib/readerQuestionsApi.ts, the tabs in
 * components/admin/reader-questions/.
 */

import React, { Suspense, useCallback, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import {
  GAPS_DAYS,
  GapsTab,
} from "@/components/admin/reader-questions/GapsTab";
import { IdeasTab } from "@/components/admin/reader-questions/IdeasTab";
import { InterestsTab } from "@/components/admin/reader-questions/InterestsTab";
import { QuestionsTab } from "@/components/admin/reader-questions/QuestionsTab";
import { TranscriptModal } from "@/components/admin/reader-questions/TranscriptModal";
import {
  DEFAULT_FILTERS,
  idFrom,
  pageHref,
  tabFrom,
  type InterestCompany,
  type QuestionFilters,
  type ReaderRef,
  type Tab,
} from "@/lib/readerQuestionsApi";

const TAB_LABELS: { key: Tab; label: string }[] = [
  { key: "questions", label: "Questions" },
  { key: "interests", label: "Interests" },
  { key: "gaps", label: "Gaps" },
  { key: "ideas", label: "Ideas" },
];

function ReaderQuestions() {
  const { user } = useAuth();
  const router = useRouter();
  const params = useSearchParams();
  // The tab is the address's, so a reload or a link lands on it.
  const tab = tabFrom(params.get("tab"));
  const focusNeed = tab === "ideas" ? idFrom(params.get("need")) : null;

  // The Questions tab's filters and the Interests tab's window live here:
  // they outlive a change of tab, and one tab can set another's.
  const [filters, setFilters] = useState<QuestionFilters>(DEFAULT_FILTERS);
  const [interestDays, setInterestDays] = useState("90");
  // The question whose dialogue is open, from any tab.
  const [openTurn, setOpenTurn] = useState<number | null>(null);
  // The Reload button: the tab on screen asks again.
  const [tick, setTick] = useState(0);

  const selectTab = useCallback(
    (next: Tab) => router.replace(pageHref(next), { scroll: false }),
    [router],
  );

  // Any change of filter goes back to the first page unless it names one.
  const patchFilters = useCallback(
    (patch: Partial<QuestionFilters>) =>
      setFilters((f) => ({ ...f, page: 1, ...patch })),
    [],
  );

  // From the Interests table: that company's questions over the same window
  // and nothing else, so the list is the count that was clicked.
  const showCompany = (company: InterestCompany, days: string) => {
    setFilters({
      ...DEFAULT_FILTERS,
      days,
      company: { id: company.id, name: company.name },
    });
    selectTab("questions");
  };

  // From a dead end on the Gaps tab: that reader's questions over its window.
  const showReader = (reader: ReaderRef) => {
    setFilters({
      ...DEFAULT_FILTERS,
      days: GAPS_DAYS,
      reader: { id: reader.id, label: reader.label },
    });
    selectTab("questions");
  };

  // The API answers anyone else 403; a reader is never listed for staff.
  if (!user?.is_superuser) {
    return (
      <p className="p-6 text-sm text-slate-400">Superuser access required.</p>
    );
  }

  return (
    <div className="space-y-6 p-1 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-3xl">
          <h1 className="text-2xl font-semibold">Reader questions</h1>
          <p className="text-sm text-slate-400">
            Every question readers have put to Socrates, what they are
            interested in, where they were left empty-handed, and what to
            change. Your own questions are left out. Nothing here publishes an
            answer: that is still the{" "}
            <Link
              href="/admin/socrates-answers"
              className="text-gold-400 hover:text-gold-300"
            >
              Socrates answers
            </Link>{" "}
            page.
          </p>
        </div>
        <Button
          size="sm"
          variant="secondary"
          onClick={() => setTick((n) => n + 1)}
        >
          Reload
        </Button>
      </div>

      <div
        role="tablist"
        aria-label="Reader questions"
        className="flex flex-wrap gap-2 border-b border-slate-700/60 pb-2"
      >
        {TAB_LABELS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            id={`rq-tab-${t.key}`}
            aria-selected={tab === t.key}
            aria-controls="rq-panel"
            onClick={() => selectTab(t.key)}
            className={`min-h-11 cursor-pointer rounded-lg px-3 py-1.5 text-sm transition-colors sm:min-h-9 ${
              tab === t.key
                ? "bg-gold-500/15 text-gold-200"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div id="rq-panel" role="tabpanel" aria-labelledby={`rq-tab-${tab}`}>
        {tab === "questions" && (
          <QuestionsTab
            filters={filters}
            onFilters={patchFilters}
            tick={tick}
            onRead={setOpenTurn}
          />
        )}
        {tab === "interests" && (
          <InterestsTab
            days={interestDays}
            onDays={setInterestDays}
            tick={tick}
            onCompanyQuestions={showCompany}
          />
        )}
        {tab === "gaps" && (
          <GapsTab tick={tick} onRead={setOpenTurn} onReader={showReader} />
        )}
        {tab === "ideas" && (
          <IdeasTab tick={tick} focusNeed={focusNeed} onRead={setOpenTurn} />
        )}
      </div>

      {openTurn !== null && (
        <TranscriptModal
          key={openTurn}
          turnId={openTurn}
          onClose={() => setOpenTurn(null)}
        />
      )}
    </div>
  );
}

/**
 * useSearchParams needs a Suspense boundary: without one the build fails on
 * this page.
 */
export default function ReaderQuestionsAdminPage() {
  return (
    <Suspense fallback={<p className="p-6 text-sm text-slate-400">Loading…</p>}>
      <ReaderQuestions />
    </Suspense>
  );
}

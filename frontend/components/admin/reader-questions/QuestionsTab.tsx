"use client";

import React, { useEffect, useId, useState } from "react";
import { Button } from "@/components/ui/Button";
import StatTile from "@/components/ui/StatTile";
import {
  ORIGIN_OPTIONS,
  OUTCOME_TAGS,
  TAG_TITLES,
  questionsPath,
  windowWords,
  type Origin,
  type OutcomeTag,
  type QuestionFilters,
  type QuestionList,
  type ReaderRef,
} from "@/lib/readerQuestionsApi";
import { QuestionRow } from "./QuestionRow";
import { LoadError, SameQuestions } from "./shared";
import { useAdminGet } from "./useAdminGet";

const WINDOWS = ["7", "30", "90", "all"];

const windowLabel = (days: string) => (days === "all" ? "All" : `${days} days`);

// 16px on a phone (iOS zooms into anything smaller) and 44px tall there.
const FIELD =
  "mt-1 block min-h-11 w-full rounded-lg border border-slate-600 bg-slate-900 px-2 text-base text-slate-100 focus:border-gold-500 focus:outline-none sm:min-h-9 sm:text-sm";

interface Props {
  filters: QuestionFilters;
  /** Changes some filters; the page goes back to 1 unless it is named. */
  onFilters: (patch: Partial<QuestionFilters>) => void;
  /** The page's Reload button. */
  tick: number;
  onRead: (turnId: number) => void;
}

/**
 * Tab 1: every reader question in the window, newest first, 50 a page. The
 * filters are the page's (they outlive a change of tab); the list on screen
 * is always the answer to the filters as they stand.
 */
export function QuestionsTab({ filters, onFilters, tick, onRead }: Props) {
  const fieldId = useId();
  const { data, error, loading, reload } = useAdminGet<QuestionList>(
    questionsPath(filters),
    tick,
  );

  // The words box as typed; the filter follows 300 ms after the last key.
  const [words, setWords] = useState(filters.q);
  useEffect(() => {
    const next = words.trim();
    if (next === filters.q) return;
    const timer = setTimeout(() => onFilters({ q: next }), 300);
    return () => clearTimeout(timer);
  }, [words, filters.q, onFilters]);

  // A window the Interests tab sent along (365 days) is offered here too.
  const windows = WINDOWS.includes(filters.days)
    ? WINDOWS
    : [...WINDOWS, filters.days];

  const narrowed =
    !!filters.origin ||
    !!filters.tag ||
    !!filters.q ||
    !!filters.reader ||
    !!filters.company;
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const showReader = (reader: ReaderRef) =>
    onFilters({ reader: { id: reader.id, label: reader.label } });

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile
          variant="compact"
          label="Questions"
          value={data ? data.total.toLocaleString("en-US") : "…"}
          sub={
            narrowed
              ? `matching, ${windowWords(filters.days)}`
              : windowWords(filters.days)
          }
        />
        <StatTile
          variant="compact"
          label="Readers who asked"
          value={data ? data.readers.toLocaleString("en-US") : "…"}
        />
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <label
          htmlFor={`${fieldId}-days`}
          className="block w-full text-xs text-slate-400 sm:w-auto"
        >
          Window
          <select
            id={`${fieldId}-days`}
            className={FIELD}
            value={filters.days}
            onChange={(e) => onFilters({ days: e.target.value })}
          >
            {windows.map((d) => (
              <option key={d} value={d}>
                {windowLabel(d)}
              </option>
            ))}
          </select>
        </label>
        <label
          htmlFor={`${fieldId}-origin`}
          className="block w-full text-xs text-slate-400 sm:w-auto"
        >
          How asked
          <select
            id={`${fieldId}-origin`}
            className={FIELD}
            value={filters.origin}
            onChange={(e) =>
              onFilters({ origin: e.target.value as "" | Origin })
            }
          >
            {ORIGIN_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <label
          htmlFor={`${fieldId}-tag`}
          className="block w-full text-xs text-slate-400 sm:w-auto"
        >
          Outcome
          <select
            id={`${fieldId}-tag`}
            className={FIELD}
            value={filters.tag}
            onChange={(e) =>
              onFilters({ tag: e.target.value as "" | OutcomeTag })
            }
          >
            <option value="">All</option>
            {OUTCOME_TAGS.map((t) => (
              <option key={t} value={t}>
                {TAG_TITLES[t]}
              </option>
            ))}
          </select>
        </label>
        <label
          htmlFor={`${fieldId}-words`}
          className="block w-full min-w-0 text-xs text-slate-400 sm:w-auto sm:flex-1 sm:basis-56"
        >
          Words in the question
          <input
            id={`${fieldId}-words`}
            type="search"
            value={words}
            onChange={(e) => setWords(e.target.value)}
            placeholder="a company, a metal, a phrase"
            className={`${FIELD} placeholder-slate-600`}
          />
        </label>
      </div>

      {(filters.reader || filters.company) && (
        <div className="flex flex-wrap items-center gap-2 text-sm text-slate-300">
          <span className="text-xs text-slate-500">Only:</span>
          {filters.reader && (
            <span className="inline-flex max-w-full items-center gap-2 rounded-lg border border-gold-500/40 bg-gold-500/10 pl-3 text-gold-100">
              <span className="min-w-0 break-words">
                {filters.reader.label}
              </span>
              <button
                type="button"
                onClick={() => onFilters({ reader: null })}
                aria-label="Show every reader"
                className="inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center text-slate-300 hover:text-white sm:min-h-8 sm:min-w-8"
              >
                ✕
              </button>
            </span>
          )}
          {filters.company && (
            <span className="inline-flex max-w-full items-center gap-2 rounded-lg border border-gold-500/40 bg-gold-500/10 pl-3 text-gold-100">
              <span className="min-w-0 break-words">
                {filters.company.name}
              </span>
              <button
                type="button"
                onClick={() => onFilters({ company: null })}
                aria-label="Show every company"
                className="inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center text-slate-300 hover:text-white sm:min-h-8 sm:min-w-8"
              >
                ✕
              </button>
            </span>
          )}
        </div>
      )}

      {error && <LoadError error={error} onReload={reload} />}
      {loading && <p className="text-sm text-slate-400">Loading…</p>}

      {data && (
        <div className="space-y-6" aria-busy={loading}>
          <SameQuestions groups={data.groups} />

          {data.results.length === 0 ? (
            <p className="rounded-lg border border-slate-700/60 bg-slate-800/40 p-5 text-sm text-slate-400">
              {narrowed
                ? "No question matches these filters."
                : "No reader has asked anything in this window."}
            </p>
          ) : (
            <ul className="space-y-3">
              {data.results.map((row, i) => (
                <QuestionRow
                  key={
                    row.turn_id !== null
                      ? `t-${row.turn_id}`
                      : `u-${row.asked_at}-${i}`
                  }
                  row={row}
                  onRead={onRead}
                  onReader={showReader}
                />
              ))}
            </ul>
          )}

          {(data.total > data.page_size || data.page > 1) && (
            <div className="flex flex-wrap items-center gap-3">
              <Button
                size="sm"
                variant="secondary"
                disabled={loading || data.page <= 1}
                onClick={() => onFilters({ page: data.page - 1 })}
              >
                Previous
              </Button>
              <span className="text-sm text-slate-400">
                Page {data.page} of {pages}
              </span>
              <Button
                size="sm"
                variant="secondary"
                disabled={loading || data.page >= pages}
                onClick={() => onFilters({ page: data.page + 1 })}
              >
                Next
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

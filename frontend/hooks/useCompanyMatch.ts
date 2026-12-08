"use client";

import { useEffect, useState } from "react";
import { socratesAPI, type SocratesCompanyMatch } from "@/lib/api";
import { matchQuery, usableMatch } from "@/lib/companyMatch";
import { useShortScreen } from "@/hooks/useRelatedAnswer";

/**
 * The companies on file that a short text in the question box names, looked
 * up as the reader types (GET socrates/company-match/, public; 2026-12-08,
 * Reader Needs proposal 1). Readers typed a bare name or ticker and spent one
 * of their three questions on what the profile already shows, or learnt only
 * after sending that the company is not on file. The answer is a line under
 * the box (components/socrates/CompanyMatchLine.tsx): links to profiles, or
 * "No company by that name is covered on this site". Nothing is sent to
 * Socrates and no question is spent.
 *
 * As with "He has answered this" (hooks/useRelatedAnswer.ts): it waits for a
 * pause in the typing, the request for the previous words is aborted when
 * they change, an answer is kept for the page load, every failure is
 * swallowed, and a result is never shown against other words.
 */

export const MATCH_DEBOUNCE_MS = 400;
const CACHE_MAX = 200;

const cache = new Map<string, SocratesCompanyMatch | null>();

export interface CompanyMatchOptions {
  /** false while the line must not show: an answer in flight, the cap
   *  panel or the account card in the box's place, the @ picker open. */
  enabled: boolean;
  /** The company the conversation is scoped to: never offered. */
  companyId?: number | null;
  /** The pop-up or a company's dock: nothing on a short screen. */
  compact?: boolean;
}

export function useCompanyMatch(
  text: string,
  { enabled, companyId = null, compact = false }: CompanyMatchOptions,
): SocratesCompanyMatch | null {
  const short = useShortScreen();
  const query = enabled && !(compact && short) ? matchQuery(text) : "";
  const key = query ? `${companyId ?? ""}|${query.toLowerCase()}` : null;
  const [found, setFound] = useState<{
    key: string;
    result: SocratesCompanyMatch | null;
  } | null>(null);

  useEffect(() => {
    if (!key || cache.has(key)) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      socratesAPI
        .companyMatch(query, companyId, controller.signal)
        .then((r) => {
          const result = usableMatch(r);
          if (cache.size >= CACHE_MAX) cache.clear();
          cache.set(key, result);
          if (!controller.signal.aborted) setFound({ key, result });
        })
        .catch(() => {
          /* Aborted, offline or refused: no line, and nothing kept. */
        });
    }, MATCH_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [key, query, companyId]);

  if (!key) return null;
  if (cache.has(key)) return cache.get(key) ?? null;
  if (found && found.key === key) return found.result;
  // Still looking: keep the companies shown for the words these grew out of
  // (or were cut back from), so the line does not come and go at every
  // keystroke. "Not covered" is never carried over: it is about other words.
  if (
    found?.result?.matches.length &&
    (key.startsWith(found.key) || found.key.startsWith(key))
  ) {
    return found.result;
  }
  return null;
}

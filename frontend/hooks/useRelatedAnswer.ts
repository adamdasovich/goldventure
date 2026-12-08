"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import { socratesAPI, type SocratesRelatedRow } from "@/lib/api";

/**
 * "He has answered this": a published answer to the words in the question
 * box, looked up while the reader types or after a chip filled the box
 * (GET socrates/related/, public; at most one row, usually none;
 * 2026-12-07). It is only ever a link under the box: nothing is sent to
 * Socrates and no question is spent.
 *
 * The line is optional, so the look-up never gets in the way: it waits for a
 * pause in the typing, the request for the previous words is aborted when
 * the words change, an answer is kept for the page load, and every failure
 * is swallowed. A result is held with the words it answers, so it is never
 * shown against other words.
 */

/** The pause in typing a look-up waits for. */
export const RELATED_DEBOUNCE_MS = 500;
/** Fewer words or characters than these are not looked up (the server
 *  answers nothing under three words). */
export const RELATED_MIN_WORDS = 3;
export const RELATED_MIN_CHARS = 12;
/** The server reads no more of the question than this. */
const QUERY_MAX = 400;
/** The pop-up and a company's dock have no room for the line on a screen
 *  this short (SocratesConversation moves the "Next" chip at the same
 *  height): the full page only there, and nothing is looked up. */
const SHORT_SCREEN = "(max-height: 600px)";
const CACHE_MAX = 200;

/* Looked-up words of this page load, `company|words`, to the answer or to
   null for none. A failed look-up is not kept. */
const cache = new Map<string, SocratesRelatedRow | null>();

/** The words as they are looked up and kept: trimmed, runs of whitespace as
 *  one space. Case is the reader's (the server finds company and project
 *  names by it). */
export function relatedQuery(text: string): string {
  return text.trim().replace(/\s+/g, " ").slice(0, QUERY_MAX);
}

/** Three words and twelve characters at least. */
export function worthLookingUp(query: string): boolean {
  return (
    query.length >= RELATED_MIN_CHARS &&
    query.split(" ").length >= RELATED_MIN_WORDS
  );
}

function usable(
  row: SocratesRelatedRow | undefined,
): SocratesRelatedRow | null {
  return row &&
    typeof row.slug === "string" &&
    row.slug &&
    typeof row.title === "string" &&
    row.title
    ? row
    : null;
}

/** A screen 600px tall or less, where the pop-up and a company's dock have
 *  no line to spare under the box (hooks/useCompanyMatch.ts reads it too). */
export function useShortScreen(): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const list = window.matchMedia(SHORT_SCREEN);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    () => window.matchMedia(SHORT_SCREEN).matches,
    // The server, and the first paint: the box is empty then anyway.
    () => false,
  );
}

export interface RelatedAnswerOptions {
  /** false while the line must not show: an answer in flight, the cap
   *  panel or the account card in the box's place. */
  enabled: boolean;
  /** The company the conversation is scoped to, if any. */
  companyId?: number | null;
  /** The pop-up or a company's dock: nothing on a short screen. */
  compact?: boolean;
}

/** The published answer to `text`, or null: none, not looked up yet, or not
 *  to be shown. */
export function useRelatedAnswer(
  text: string,
  { enabled, companyId = null, compact = false }: RelatedAnswerOptions,
): SocratesRelatedRow | null {
  const short = useShortScreen();
  const query = enabled && !(compact && short) ? relatedQuery(text) : "";
  const key = worthLookingUp(query) ? `${companyId ?? ""}|${query}` : null;
  const [found, setFound] = useState<{
    key: string;
    row: SocratesRelatedRow | null;
  } | null>(null);

  useEffect(() => {
    if (!key || cache.has(key)) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      socratesAPI
        .related(query, companyId, controller.signal)
        .then((r) => {
          const row = usable(r?.results?.[0]);
          if (cache.size >= CACHE_MAX) cache.clear();
          cache.set(key, row);
          if (!controller.signal.aborted) setFound({ key, row });
        })
        .catch(() => {
          /* Aborted, offline or refused: no line, and nothing kept. */
        });
    }, RELATED_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [key, query, companyId]);

  if (!key) return null;
  if (cache.has(key)) return cache.get(key) ?? null;
  if (found && found.key === key) return found.row;
  // Still looking. Keep the line that was showing for the words these grew
  // out of (or were cut back from) until the new look-up answers: taken
  // away at each keystroke and put back at each pause, the line moved the
  // box above it up and down by its own height as the reader typed.
  if (found?.row && (key.startsWith(found.key) || found.key.startsWith(key))) {
    return found.row;
  }
  return null;
}

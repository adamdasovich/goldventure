"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import WatchButton from "@/components/WatchButton";
import EmailSwitch from "@/components/dashboard/EmailSwitch";
import { Button } from "@/components/ui/Button";
import ChipGroup, { type ChipClasses } from "@/components/ui/ChipGroup";
import { useAssistant } from "@/contexts/AssistantContext";
import { isWatchlistLoaded, useWatchedIds } from "@/hooks/useWatch";
import { trackDashboard } from "@/lib/analytics";
import { FIRST_QUESTION_DEFAULT } from "@/lib/firstQuestion";
import { SOCRATES_ANSWERED_EVENT } from "@/lib/socrates";
import { dashboardExtrasAPI, type SuggestedCompany } from "@/lib/accountApi";
import type { Onboarding } from "@/components/dashboard/useBriefing";

/** Project.COMMODITY_TYPES keys the suggestions endpoint accepts. */
const METALS: { key: string; label: string }[] = [
  { key: "gold", label: "Gold" },
  { key: "silver", label: "Silver" },
  { key: "copper", label: "Copper" },
  { key: "lithium", label: "Lithium" },
  { key: "uranium", label: "Uranium" },
  { key: "nickel", label: "Nickel" },
  { key: "rare_earths", label: "Rare earths" },
];

/* Larger than the shared chip, with the Button's 44px floor up to `lg`. */
const METAL_CHIP: ChipClasses = {
  base: "min-h-11 lg:min-h-9 rounded-full border px-4 text-sm transition-colors",
  on: "border-gold-500 bg-gold-500/15 text-gold-300",
  off: "border-slate-600 text-slate-300 hover:border-gold-500/50 hover:text-gold-300",
};

/* An account counts as new for this long; older accounts see the block
   only while their watchlist is empty. */
const START_HERE_MAX_AGE_DAYS = 30;
const SEEN_KEY = "jmi-start-here-seen";
const DONE_KEY = "jmi-start-here-done";

function storageGet(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}
function storageSet(key: string) {
  try {
    localStorage.setItem(key, "1");
  } catch {
    /* the done event may fire again next visit; harmless */
  }
}

/** Whether the block applies to this account at all, judged from the
 *  numbers the page loaded with so it does not vanish mid-visit. */
export function startHereEligible(onboarding: Onboarding | undefined) {
  if (!onboarding) return false;
  const allDone =
    onboarding.watch_count > 0 &&
    onboarding.email_briefing_enabled &&
    onboarding.has_dialogue;
  return (
    !allDone &&
    (onboarding.account_age_days <= START_HERE_MAX_AGE_DAYS ||
      onboarding.watch_count === 0)
  );
}

interface StartHereProps {
  onboarding: Onboarding | undefined;
  briefingEmail: boolean;
  emailBusy: boolean;
  onSetBriefingEmail: (enabled: boolean) => void;
  /** Companies were watched from here: the briefing below is stale. */
  onWatchlistChanged: () => void;
  /** The briefing's window, for the prefilled question: it asks about the
   *  same days the cards below cover, not "this week". */
  windowDays?: number;
}

function StepMarker({ n, done }: { n: number; done: boolean }) {
  return (
    <span
      className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-xs font-semibold ${
        done
          ? "border-gold-500 bg-gold-500 text-slate-950"
          : "border-slate-600 text-slate-400"
      }`}
      aria-hidden="true"
    >
      {done ? "✓" : n}
    </span>
  );
}

/**
 * "Start here": three steps that turn a new account into one the platform
 * can serve. Ask Socrates one question, watch a few companies (suggested
 * per metal, largest first), and switch on the Saturday email. Each
 * step's state comes from stored data (the daily-briefing response's
 * `onboarding`), so nothing new is recorded; the block hides itself once
 * all three are done.
 *
 * Socrates is first since 2026-11-26 and its button works with nothing
 * watched. Until then it was the third step and only a sentence until a
 * company was watched: 31 of the 35 accounts opened in the three weeks
 * before watched none, so 31 had nothing to press. One tap sends the
 * question in the pop-up; with a company watched it asks what changed
 * there, otherwise the general first question (lib/firstQuestion.ts).
 */
export default function StartHere({
  onboarding,
  briefingEmail,
  emailBusy,
  onSetBriefingEmail,
  onWatchlistChanged,
  windowDays = 7,
}: StartHereProps) {
  const watchedIds = useWatchedIds();
  const assistant = useAssistant();
  const [eligible] = useState(() => startHereEligible(onboarding));
  // An answer saved during this visit (the pop-up's): the step ticks
  // without waiting for the next briefing fetch.
  const [askedHere, setAskedHere] = useState(false);
  useEffect(() => {
    const onAnswered = () => setAskedHere(true);
    window.addEventListener(SOCRATES_ANSWERED_EVENT, onAnswered);
    return () =>
      window.removeEventListener(SOCRATES_ANSWERED_EVENT, onAnswered);
  }, []);
  const [metals, setMetals] = useState<string[]>([]);
  const [suggestions, setSuggestions] = useState<
    Record<string, SuggestedCompany[] | "loading" | "error">
  >({});
  const doneFired = useRef(false);
  const refreshPending = useRef(false);

  // The shared watchlist copy is empty until it loads; until then the
  // count the page loaded with stands in. Once loaded it is the truth,
  // empty included: unwatching the only company unticks the step.
  const watchCount = isWatchlistLoaded()
    ? watchedIds.size
    : (onboarding?.watch_count ?? 0);
  const watchDone = watchCount > 0;
  const emailDone = briefingEmail;
  const askDone = !!onboarding?.has_dialogue || askedHere;
  const allDone = watchDone && emailDone && askDone;

  // The company the Socrates step asks about: the first one watched, or
  // the first suggestion watched during this visit.
  const suggested = Object.values(suggestions).flatMap((s) =>
    Array.isArray(s) ? s : [],
  );
  const firstCompany =
    onboarding?.first_company ??
    (() => {
      const hit = suggested.find((c) => watchedIds.has(c.id));
      return hit ? { id: hit.id, name: hit.name } : null;
    })();

  useEffect(() => {
    if (eligible && !allDone) storageSet(SEEN_KEY);
  }, [eligible, allDone]);

  // Completed: once per browser, and only where the block was ever shown,
  // so an account that had done all three before it existed is not counted.
  useEffect(() => {
    if (!allDone || doneFired.current) return;
    if (storageGet(SEEN_KEY) && !storageGet(DONE_KEY)) {
      doneFired.current = true;
      storageSet(DONE_KEY);
      trackDashboard("start_here_done");
    }
  }, [allDone]);

  // A star clicked here changes the watchlist; ask the page to re-read the
  // briefing two seconds after the last change (the toggle's response is
  // a change too). Only after a click here: the shared copy loading on
  // its own is not a change, and each re-read costs a briefing rebuild.
  useEffect(() => {
    if (!refreshPending.current) return;
    const timer = window.setTimeout(() => {
      refreshPending.current = false;
      onWatchlistChanged();
    }, 2000);
    return () => window.clearTimeout(timer);
  }, [watchedIds, onWatchlistChanged]);

  if (!eligible || allDone || !onboarding) return null;

  const toggleMetal = (key: string) => {
    const on = metals.includes(key);
    setMetals((m) => (on ? m.filter((k) => k !== key) : [...m, key]));
    if (on) return;
    trackDashboard("start_here_step", { step: "metals", metal: key });
    if (suggestions[key] && suggestions[key] !== "error") return;
    setSuggestions((s) => ({ ...s, [key]: "loading" }));
    dashboardExtrasAPI
      .suggestions(key)
      .then((res) => setSuggestions((s) => ({ ...s, [key]: res.companies })))
      .catch(() => setSuggestions((s) => ({ ...s, [key]: "error" })));
  };

  const doneCount = [watchDone, emailDone, askDone].filter(Boolean).length;

  // The Socrates step's question: about the first watched company when
  // there is one (the same days the cards below cover), otherwise the
  // general first question. One tap sends it in the pop-up.
  const askQuestion = firstCompany
    ? `What changed at ${firstCompany.name} in the past ${windowDays} days?`
    : FIRST_QUESTION_DEFAULT;
  const ask = () => {
    trackDashboard("start_here_step", {
      step: "ask",
      ...(firstCompany ? { company_id: firstCompany.id } : {}),
    });
    assistant.open(
      askQuestion,
      "start_here",
      firstCompany
        ? { companyId: firstCompany.id, companyName: firstCompany.name }
        : null,
    );
  };

  return (
    <section
      aria-labelledby="start-here-title"
      className="glass-card rounded-2xl border border-gold-500/30 p-5 sm:p-6 mb-8"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="start-here-title" className="text-xl font-semibold text-white">
          Start here
        </h2>
        <p className="text-xs text-slate-400">{doneCount} of 3 done</p>
      </div>
      <p className="mt-1 text-sm text-slate-400 max-w-2xl">
        Three steps and this page becomes a briefing on the companies you
        follow.
      </p>

      <ol className="mt-5 space-y-6">
        {/* 1. one question to Socrates */}
        <li className="flex gap-3">
          <StepMarker n={1} done={askDone} />
          <div className="min-w-0 flex-1">
            <p className="font-medium text-slate-100">
              Ask Socrates your first question
            </p>
            <p className="mt-0.5 text-xs text-slate-500">
              Ask Socrates is the site&apos;s research assistant. Ask about any
              junior miner and he answers from the releases, filings and insider
              reports, with his sources listed. Three questions a day on a free
              account.
            </p>
            <div className="mt-3 flex max-w-2xl flex-col gap-3 rounded-xl border border-gold-500/30 bg-gold-500/5 p-3 sm:flex-row sm:items-center">
              <p className="min-w-0 flex-1 text-sm leading-relaxed text-slate-100">
                {askQuestion}
              </p>
              <Button
                variant="primary"
                size="sm"
                onClick={ask}
                className="shrink-0"
              >
                Ask Socrates
                <span aria-hidden="true" className="ml-1.5">
                  &rarr;
                </span>
              </Button>
            </div>
          </div>
        </li>

        {/* 2. metals -> companies to watch */}
        <li className="flex gap-3">
          <StepMarker n={2} done={watchDone} />
          <div className="min-w-0 flex-1">
            <p className="font-medium text-slate-100">
              Pick your metals, then watch a few companies
            </p>
            <p className="mt-0.5 text-xs text-slate-500">
              The largest listed names for each metal. Tap the star to watch.
            </p>
            <ChipGroup
              className="mt-3 flex flex-wrap gap-2"
              role="group"
              aria-label="Metals"
              classes={METAL_CHIP}
              options={METALS}
              value={metals}
              onSelect={toggleMetal}
            />

            {metals.map((key) => {
              const label = METALS.find((m) => m.key === key)?.label ?? key;
              const rows = suggestions[key];
              return (
                <div key={key} className="mt-4">
                  <p className="text-xs uppercase tracking-widest text-gold-400/80">
                    {label}
                  </p>
                  {rows === "loading" || rows === undefined ? (
                    <p className="mt-2 text-sm text-slate-500">Loading…</p>
                  ) : rows === "error" ? (
                    <p className="mt-2 text-sm text-slate-500">
                      Couldn&apos;t load suggestions. Pick the metal again to
                      retry.
                    </p>
                  ) : rows.length === 0 ? (
                    <p className="mt-2 text-sm text-slate-500">
                      No listed companies for this metal yet.
                    </p>
                  ) : (
                    <ul className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-x-4">
                      {rows.map((c) => (
                        <li
                          key={c.id}
                          className="flex min-w-0 items-center gap-1 border-b border-slate-800/80"
                        >
                          <span
                            onClickCapture={() => {
                              // Capture phase: the star stops propagation.
                              refreshPending.current = true;
                              if (!watchedIds.has(c.id)) {
                                trackDashboard("start_here_step", {
                                  step: "watch",
                                  company_id: c.id,
                                });
                              }
                            }}
                          >
                            <WatchButton
                              companyId={c.id}
                              companyName={c.name}
                              surface="start_here"
                              variant="star"
                              className="min-h-11 min-w-11 lg:min-h-9 lg:min-w-9"
                            />
                          </span>
                          <Link
                            href={companyHref(c)}
                            className="flex min-h-11 min-w-0 flex-1 items-center gap-2 text-sm text-slate-200 hover:text-gold-400"
                          >
                            <span className="truncate">{c.name}</span>
                            {c.ticker && c.ticker !== c.name && (
                              <span className="shrink-0 text-xs text-slate-500">
                                {c.ticker}
                              </span>
                            )}
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              );
            })}
          </div>
        </li>

        {/* 3. the Saturday email */}
        <li className="flex gap-3">
          <StepMarker n={3} done={emailDone} />
          <div className="min-w-0 flex-1">
            <EmailSwitch
              label="Email me my watchlist every Saturday"
              description="Price moves, releases, financings and insider trades at the companies you watch, Saturday mornings."
              checked={briefingEmail}
              busy={emailBusy}
              onChange={(next) => {
                if (next) {
                  trackDashboard("start_here_step", { step: "email" });
                }
                onSetBriefingEmail(next);
              }}
              name="Saturday watchlist briefing email"
            />
          </div>
        </li>
      </ol>
    </section>
  );
}

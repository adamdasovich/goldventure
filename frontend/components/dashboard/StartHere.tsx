"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import WatchButton from "@/components/WatchButton";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import EmailSwitch from "@/components/dashboard/EmailSwitch";
import { isWatchlistLoaded, useWatchedIds } from "@/hooks/useWatch";
import { trackDashboard } from "@/lib/analytics";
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
 * can serve. Watch a few companies (suggested per metal, largest first),
 * switch on the Saturday email, and ask Socrates about one of them. Each
 * step's state comes from stored data (the daily-briefing response's
 * `onboarding`), so nothing new is recorded; the block hides itself once
 * all three are done.
 */
export default function StartHere({
  onboarding,
  briefingEmail,
  emailBusy,
  onSetBriefingEmail,
  onWatchlistChanged,
}: StartHereProps) {
  const watchedIds = useWatchedIds();
  const [eligible] = useState(() => startHereEligible(onboarding));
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
  const askDone = !!onboarding?.has_dialogue;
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
        {/* 1. metals -> companies to watch */}
        <li className="flex gap-3">
          <StepMarker n={1} done={watchDone} />
          <div className="min-w-0 flex-1">
            <p className="font-medium text-slate-100">
              Pick your metals, then watch a few companies
            </p>
            <p className="mt-0.5 text-xs text-slate-500">
              The largest listed names for each metal. Tap the star to watch.
            </p>
            <div
              className="mt-3 flex flex-wrap gap-2"
              role="group"
              aria-label="Metals"
            >
              {METALS.map((m) => {
                const on = metals.includes(m.key);
                return (
                  <button
                    key={m.key}
                    type="button"
                    aria-pressed={on}
                    onClick={() => toggleMetal(m.key)}
                    className={`min-h-11 lg:min-h-9 rounded-full border px-4 text-sm transition-colors ${
                      on
                        ? "border-gold-500 bg-gold-500/15 text-gold-300"
                        : "border-slate-600 text-slate-300 hover:border-gold-500/50 hover:text-gold-300"
                    }`}
                  >
                    {m.label}
                  </button>
                );
              })}
            </div>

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
                            href={`/companies/${c.id}`}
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

        {/* 2. the Saturday email */}
        <li className="flex gap-3">
          <StepMarker n={2} done={emailDone} />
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

        {/* 3. one question to Socrates */}
        <li className="flex gap-3">
          <StepMarker n={3} done={askDone} />
          <div className="min-w-0 flex-1">
            {firstCompany ? (
              <>
                <span
                  className="inline-flex"
                  onClick={() =>
                    trackDashboard("start_here_step", {
                      step: "ask",
                      company_id: firstCompany.id,
                    })
                  }
                >
                  <AskSocratesLink
                    question={`What changed at ${firstCompany.name} this week?`}
                    companyId={firstCompany.id}
                    via="start_here"
                    className="min-h-11 text-sm"
                  >
                    Ask Socrates what changed at {firstCompany.name}
                  </AskSocratesLink>
                </span>
                <p className="mt-1.5 text-xs text-slate-500">
                  Socrates answers from the platform&apos;s own filings, news
                  and prices. Three questions a day on a free account.
                </p>
              </>
            ) : (
              <p className="text-sm text-slate-400">
                Ask Socrates what changed at a company you watch. Watch one
                first and the question is ready here.
              </p>
            )}
          </div>
        </li>
      </ol>
    </section>
  );
}

"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import Link from "next/link";
import { ChevronDown } from "lucide-react";
import {
  socratesAPI,
  type SocratesAgoraRow,
  type SocratesQuestionOfTheDay,
} from "@/lib/api";
import {
  APHORISMS,
  SOCRATES_ANSWERS_PATH,
  companyPrompts,
  examplePromptsFor,
  type ExamplePrompt,
  pickOne,
} from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";
import { indexesAPI } from "@/lib/indexes";
import { useAuth } from "@/contexts/AuthContext";

interface SocratesEmptyStateProps {
  /** A suggestion was picked. The modal and the dock send it. The full page
   *  fills the composer with it for a member and asks it for a visitor with
   *  no session, who gets the account card (SocratesConversation decides,
   *  and says which in `sends`). */
  onAsk: (question: string) => void;
  /** Whether a pick is asked (true) or only fills the box. On the full page
   *  it names the event: `chip_ask` with `via` (page_example, page_qotd,
   *  page_agora) when asked, the `*_prefill` events when not, so the
   *  funnel's "question" stays a send. */
  sends?: boolean;
  /** The full page shows the question of the day and the Agora behind
   *  collapsed rows; the modal and the dock keep to the chips, open. */
  full?: boolean;
  /** Company scope, if any: the chips become company questions. */
  companyName?: string | null;
  /** The scoped company's id: its "Against its index" chip shows only for
   *  an index member, which the benchmark endpoint says. */
  companyId?: number | null;
  /** The pop-up's chips alone, without the aphorism or the centring, under
   *  the capabilities message (SocratesConversation). */
  chipsOnly?: boolean;
}

function ago(iso: string) {
  const d = new Date(iso);
  const mins = Math.max(1, Math.round((Date.now() - d.getTime()) / 60_000));
  if (mins < 60) return `${mins}m ago`;
  const h = Math.round(mins / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.round(h / 24)}d ago`;
}

/**
 * Open/closed state of a disclosure row, remembered per browser so a
 * regular who likes the Agora open finds it open. `defaultOpen` is what a
 * browser that has never toggled the row sees: the example questions start
 * open, because of 26 people who opened Socrates in two weeks of October
 * only 7 asked anything, and a first visit used to see an empty composer.
 * Storage can be absent or throw (private windows, blocked site data); the
 * row then takes its default.
 */
function useDisclosure(
  storageKey: string,
  defaultOpen = false,
): [boolean, () => void] {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let stored: string | null = null;
    try {
      stored = localStorage.getItem(storageKey);
    } catch {
      /* the default */
    }
    if (stored === "1" || (stored === null && defaultOpen)) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- read after mount so the server HTML (closed) matches the first client render
      setOpen(true);
    }
  }, [storageKey, defaultOpen]);
  const toggle = useCallback(() => {
    setOpen((o) => {
      const next = !o;
      try {
        localStorage.setItem(storageKey, next ? "1" : "0");
      } catch {
        /* not remembered */
      }
      return next;
    });
  }, [storageKey]);
  return [open, toggle];
}

function DisclosureRow({
  id,
  label,
  hint,
  open,
  onToggle,
  children,
}: {
  id: string;
  label: string;
  hint?: string;
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  return (
    <div className="w-full">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        aria-controls={id}
        className="flex min-h-10 w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs uppercase tracking-[0.14em] text-slate-500 transition-colors hover:bg-slate-800/50 hover:text-slate-300"
      >
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 transition-transform ${open ? "rotate-180" : ""}`}
        />
        <span className="min-w-0 flex-1 truncate">{label}</span>
        {hint && (
          <span className="shrink-0 font-mono text-[11px] normal-case tracking-normal text-slate-600">
            {hint}
          </span>
        )}
      </button>
      {open && (
        <div id={id} className="px-1 pb-2 pt-1">
          {children}
        </div>
      )}
    </div>
  );
}

/**
 * The page before the first question. On the full page the composer sits
 * above this, so it is an aphorism and three collapsed rows: the question
 * Socrates poses today, example questions, and the Agora (what others
 * asked, anonymised). The modal and the dock keep the chips open.
 */
export default function SocratesEmptyState({
  onAsk,
  sends = false,
  full = false,
  companyName,
  companyId,
  chipsOnly = false,
}: SocratesEmptyStateProps) {
  /* Picked once per mount, after it: the server render and the browser's
     first render must agree, and a pick in the render itself drew one
     aphorism on the server and another in the browser, a hydration mismatch
     on every load of /ask-socrates (2026-11-22). Both render the first;
     the draw replaces it once mounted. */
  const [aphorism, setAphorism] = useState(APHORISMS[0]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a random pick must happen after hydration, once per mount
    setAphorism(pickOne(APHORISMS));
  }, []);
  const [qotd, setQotd] = useState<SocratesQuestionOfTheDay | null>(null);
  const [agora, setAgora] = useState<SocratesAgoraRow[]>([]);
  const [agoraLoaded, setAgoraLoaded] = useState(false);
  const [agoraError, setAgoraError] = useState(false);
  const agoraInFlight = useRef(false);
  const [tryOpen, toggleTry] = useDisclosure("socrates-row-try", true);
  const [agoraOpen, toggleAgoraRow] = useDisclosure("socrates-row-agora");

  useEffect(() => {
    if (!full) return;
    let cancelled = false;
    socratesAPI
      .questionOfTheDay()
      .then((q) => {
        if (!cancelled && q?.question) setQotd(q);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [full]);

  // The Agora is fetched the first time its row is opened (not on every
  // page load), and again when "Try again" clears a failure. Closing the
  // row mid-fetch does not cancel it: the result is kept for the reopen.
  useEffect(() => {
    if (!full || !agoraOpen || agoraLoaded || agoraError) return;
    if (agoraInFlight.current) return;
    agoraInFlight.current = true;
    socratesAPI
      .agora()
      .then((r) => {
        setAgora(r.results ?? []);
        setAgoraLoaded(true);
      })
      .catch(() => setAgoraError(true))
      .finally(() => {
        agoraInFlight.current = false;
      });
  }, [full, agoraOpen, agoraLoaded, agoraError]);

  // A reader's examples follow the role they chose at sign-up (item 17):
  // a prospector or a mining company had an investor's six.
  const { user } = useAuth();
  // Membership is asked for once per company; until it is known the chip
  // stays out (it joins a member's row a moment later, and never shows
  // for the 119 companies in no index).
  const [membership, setMembership] = useState<{
    id: number;
    member: boolean;
  } | null>(null);
  useEffect(() => {
    if (!companyId) return;
    let cancelled = false;
    indexesAPI
      .benchmark(companyId)
      .then((r) => {
        if (!cancelled) {
          setMembership({
            id: companyId,
            member: !!r.benchmark && r.benchmark.windows.length > 0,
          });
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [companyId]);
  const inIndex = !!companyId && membership?.id === companyId && membership.member;
  const chips: ExamplePrompt[] = companyName
    ? companyPrompts(companyName, inIndex)
    : examplePromptsFor(user?.user_type);

  const chip = (c: { label: string; prompt: string }) => (
    <button
      key={c.label}
      type="button"
      title={c.prompt}
      onClick={() => {
        // The page's example chips sent no event at all until
        // 2026-11-26. The modal's and the dock's still send none of
        // their own: there a pick is a `socrates_question`.
        if (full) {
          if (sends) {
            trackSocrates("chip_ask", {
              via: "page_example",
              label: c.label,
            });
          } else {
            trackSocrates("example_prefill", { label: c.label });
          }
        }
        onAsk(c.prompt);
      }}
      className="inline-flex min-h-11 shrink-0 items-center rounded-full border border-slate-700/50 bg-slate-800/60 px-4 py-2.5 text-sm text-slate-300 transition-all hover:border-gold-500/30 hover:bg-gold-500/10 hover:text-gold-400"
    >
      {c.label}
    </button>
  );

  const chipRow = (
    <div
      className={`flex flex-wrap gap-2 ${full ? "justify-start" : "justify-center"}`}
    >
      {chips.map((c) => chip(c))}
    </div>
  );

  // The full page's "What he can do" (item 1 of the engagement plan, built
  // 2026-11-27): each example with one line on what he does with it, so a
  // reader learns his range without spending a question on "What are your
  // capabilities?", which the mascot's hint offers.
  const canList = (
    <ul className="space-y-2">
      {chips.map((c) => (
        <li
          key={c.label}
          className="flex flex-col gap-1 sm:flex-row sm:items-center sm:gap-3"
        >
          {chip(c)}
          {c.does && (
            <span className="px-1 text-sm leading-snug text-slate-400 sm:px-0">
              {c.does}
            </span>
          )}
        </li>
      ))}
    </ul>
  );

  if (chipsOnly) {
    return (
      <div className="w-full pb-1 text-center">
        <p className="mb-2 text-xs uppercase tracking-[0.14em] text-slate-500">
          {companyName ? `Ask about ${companyName}` : "Or try one of these"}
        </p>
        {chipRow}
      </div>
    );
  }

  if (!full) {
    return (
      <div className="flex min-h-full flex-col items-center justify-center gap-6 py-6 text-center">
        <p className="max-w-md font-display text-lg italic leading-snug text-gold-300/90 text-balance">
          &ldquo;{aphorism}&rdquo;
        </p>
        <div className="w-full max-w-2xl">
          <p className="mb-2 text-xs uppercase tracking-[0.14em] text-slate-500">
            {companyName ? `Ask about ${companyName}` : "Or try one of these"}
          </p>
          {chipRow}
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col items-center gap-3 py-2">
      <p className="max-w-md text-center font-display text-base italic leading-snug text-gold-300/90 text-balance sm:text-lg">
        &ldquo;{aphorism}&rdquo;
      </p>

      <div className="w-full max-w-2xl">
        {qotd?.question && (
          <button
            type="button"
            onClick={() => {
              if (sends) trackSocrates("chip_ask", { via: "page_qotd" });
              else
                trackSocrates("qotd_prefill", { company: qotd.company?.name });
              onAsk(qotd.question!);
            }}
            title={
              qotd.release
                ? `Prompted by: ${qotd.release.title}${qotd.release.date ? ` · ${qotd.release.date}` : ""}`
                : undefined
            }
            className="group flex min-h-10 w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-gold-500/10"
          >
            <span className="shrink-0 font-mono text-[10px] uppercase tracking-widest text-gold-500">
              Socrates asks today
            </span>
            <span className="min-w-0 flex-1 truncate text-sm text-slate-200 group-hover:text-white">
              {qotd.question}
            </span>
            <span className="hidden shrink-0 text-xs text-gold-400 sm:inline">
              Ask him →
            </span>
          </button>
        )}

        <DisclosureRow
          id="socrates-try"
          label={companyName ? `Ask about ${companyName}` : "What he can do"}
          hint={String(chips.length)}
          open={tryOpen}
          onToggle={toggleTry}
        >
          {companyName ? chipRow : canList}
        </DisclosureRow>

        {/* Hidden while it has nothing to show: listing a dialogue is opt-in
            (`listed_in_agora`, off by default since 2026-10-24) and the feed
            sat empty for days, a row that said "Nothing asked yet today"
            (2026-12-02). It returns by itself once a question is listed. */}
        {!(agoraLoaded && !agoraError && agora.length === 0) && (
          <DisclosureRow
            id="socrates-agora"
            label="The Agora · what others asked"
            hint={agoraLoaded ? String(agora.length) : undefined}
            open={agoraOpen}
            onToggle={toggleAgoraRow}
          >
            {agoraError ? (
              <p className="px-2 py-2 text-sm text-slate-500">
                The Agora could not be loaded.{" "}
                <button
                  type="button"
                  onClick={() => setAgoraError(false)}
                  className="text-gold-400 underline-offset-2 hover:underline"
                >
                  Try again
                </button>
              </p>
            ) : !agoraLoaded ? (
              <p className="px-2 py-2 text-sm text-slate-500">Loading…</p>
            ) : agora.length === 0 ? (
              <p className="px-2 py-2 text-sm text-slate-500">
                Nothing asked yet today.
              </p>
            ) : (
              <>
                <ul className="divide-y divide-slate-800/80 rounded-xl border border-slate-800">
                  {agora.slice(0, 8).map((row, i) => (
                    <li key={`${row.asked_at}-${i}`}>
                      <button
                        type="button"
                        onClick={() => {
                          if (sends) {
                            trackSocrates("chip_ask", { via: "page_agora" });
                          } else trackSocrates("agora_prefill");
                          onAsk(row.question);
                        }}
                        className="flex w-full items-baseline justify-between gap-3 px-3 py-2 text-left text-sm text-slate-300 transition-colors hover:bg-slate-800/60 hover:text-gold-300"
                      >
                        <span className="min-w-0 flex-1 truncate">
                          {row.question}
                        </span>
                        <span className="shrink-0 text-[11px] text-slate-600">
                          {row.company ? `${row.company} · ` : ""}
                          {ago(row.asked_at)}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
                <p className="mt-1.5 text-[11px] text-slate-600">
                  Questions only, never who asked. Any dialogue can be kept out
                  of the Agora from its menu.
                </p>
              </>
            )}
          </DisclosureRow>
        )}

        {/* Answers staff published, readable without an account: what an
            answer looks like, with its sources, before spending a question. */}
        <Link
          href={SOCRATES_ANSWERS_PATH}
          onClick={() => trackSocrates("answers_open", { via: "empty_state" })}
          className="flex min-h-10 w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs uppercase tracking-[0.14em] text-slate-500 transition-colors hover:bg-slate-800/50 hover:text-slate-300"
        >
          <span className="w-3.5 shrink-0" aria-hidden="true" />
          <span className="min-w-0 flex-1 truncate">
            Read answers he has given
          </span>
          <span className="shrink-0 font-mono text-[11px] normal-case tracking-normal text-slate-600">
            →
          </span>
        </Link>
      </div>
    </div>
  );
}

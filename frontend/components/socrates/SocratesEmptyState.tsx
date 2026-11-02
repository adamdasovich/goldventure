"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { ChevronDown } from "lucide-react";
import {
  socratesAPI,
  type SocratesAgoraRow,
  type SocratesQuestionOfTheDay,
} from "@/lib/api";
import { APHORISMS, EXAMPLE_PROMPTS, pickOne } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";

interface SocratesEmptyStateProps {
  /** A suggestion was picked. The page prefills the composer with it; the
   *  modal and the dock send it. */
  onAsk: (question: string) => void;
  /** The full page shows the question of the day and the Agora behind
   *  collapsed rows; the modal and the dock keep to the chips, open. */
  full?: boolean;
  /** True when onAsk prefills rather than sends: the analytics events are
   *  then the *_prefill ones, so the funnel's "question" stays a send. */
  prefill?: boolean;
  /** Company scope, if any: the chips become company questions. */
  companyName?: string | null;
}

function companyPrompts(name: string) {
  return [
    {
      label: "Full dossier",
      prompt: `Give me the dossier on ${name}: projects, resource, cash, financings, insider trades and latest news.`,
    },
    {
      label: "Latest releases",
      prompt: `What has ${name} announced in its last five press releases?`,
    },
    {
      label: "How it is funded",
      prompt: `How has ${name} been funding itself, and on what terms?`,
    },
    {
      label: "Insider buying",
      prompt: `Have ${name}'s insiders been buying or selling?`,
    },
    {
      label: "Resource over time",
      prompt: `Has ${name}'s resource grown over time, and in which category?`,
    },
    {
      label: "Technical report",
      prompt: `What does ${name}'s most recent technical report assume?`,
    },
    {
      label: "Against its index",
      prompt: `How has ${name} done against its JMI index?`,
    },
  ];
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
 * regular who likes the Agora open finds it open and a first visit sees
 * the composer and nothing else. Storage can be absent or throw (private
 * windows, blocked site data); the row then just starts closed.
 */
function useDisclosure(storageKey: string): [boolean, () => void] {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    try {
      if (localStorage.getItem(storageKey) === "1") {
        // eslint-disable-next-line react-hooks/set-state-in-effect -- read after mount so the server HTML (closed) matches the first client render
        setOpen(true);
      }
    } catch {
      /* closed */
    }
  }, [storageKey]);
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
  full = false,
  prefill = false,
  companyName,
}: SocratesEmptyStateProps) {
  // Picked once per mount; the dependency-free memo is the point.
  const aphorism = useMemo(() => pickOne(APHORISMS), []);
  const [qotd, setQotd] = useState<SocratesQuestionOfTheDay | null>(null);
  const [agora, setAgora] = useState<SocratesAgoraRow[]>([]);
  const [agoraLoaded, setAgoraLoaded] = useState(false);
  const [agoraError, setAgoraError] = useState(false);
  /* 0 = not requested; each increment is a request (the first open, then
     every "Try again"). Closing and reopening the row does not refetch. */
  const [agoraRequest, setAgoraRequest] = useState(0);
  const [tryOpen, toggleTry] = useDisclosure("socrates-row-try");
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

  // The Agora is fetched the first time its row is opened, not on every
  // page load; a failure says so and offers a retry instead of posing as
  // an empty Agora.
  useEffect(() => {
    if (!full || agoraRequest === 0) return;
    let cancelled = false;
    socratesAPI
      .agora()
      .then((r) => {
        if (cancelled) return;
        setAgora(r.results ?? []);
        setAgoraLoaded(true);
      })
      .catch(() => {
        if (!cancelled) setAgoraError(true);
      });
    return () => {
      cancelled = true;
    };
  }, [full, agoraRequest]);

  // A row remembered open requests on mount; a row opened by hand requests
  // on the click.
  useEffect(() => {
    if (full && agoraOpen && !agoraLoaded && !agoraError) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- the request counter is what the fetch effect keys on; it moves 0 -> 1 once
      setAgoraRequest((n) => (n === 0 ? 1 : n));
    }
  }, [full, agoraOpen, agoraLoaded, agoraError]);

  const retryAgora = () => {
    setAgoraError(false);
    setAgoraRequest((n) => n + 1);
  };

  const chips = companyName ? companyPrompts(companyName) : EXAMPLE_PROMPTS;

  const chipRow = (
    <div
      className={`flex flex-wrap gap-2 ${full ? "justify-start" : "justify-center"}`}
    >
      {chips.map((c) => (
        <button
          key={c.label}
          type="button"
          title={c.prompt}
          onClick={() => onAsk(c.prompt)}
          className="inline-flex min-h-11 items-center rounded-full border border-slate-700/50 bg-slate-800/60 px-4 py-2.5 text-sm text-slate-300 transition-all hover:border-gold-500/30 hover:bg-gold-500/10 hover:text-gold-400"
        >
          {c.label}
        </button>
      ))}
    </div>
  );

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

  const agoraHint = agoraError
    ? undefined
    : agoraLoaded
      ? String(agora.length)
      : undefined;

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
              trackSocrates(prefill ? "qotd_prefill" : "qotd", {
                company: qotd.company?.name,
              });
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
          label={companyName ? `Ask about ${companyName}` : "Try one of these"}
          hint={String(chips.length)}
          open={tryOpen}
          onToggle={toggleTry}
        >
          {chipRow}
        </DisclosureRow>

        <DisclosureRow
          id="socrates-agora"
          label="The Agora · what others asked"
          hint={agoraHint}
          open={agoraOpen}
          onToggle={toggleAgoraRow}
        >
          {agoraError ? (
            <p className="px-2 py-2 text-sm text-slate-500">
              The Agora could not be loaded.{" "}
              <button
                type="button"
                onClick={retryAgora}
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
                        trackSocrates(prefill ? "agora_prefill" : "agora_pick");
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
                Questions only, never who asked. Any dialogue can be kept out of
                the Agora from its menu.
              </p>
            </>
          )}
        </DisclosureRow>
      </div>
    </div>
  );
}

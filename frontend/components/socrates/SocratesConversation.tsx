"use client";

import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import Image from "next/image";
import {
  AtSign,
  ChevronDown,
  CornerDownLeft,
  Scale,
  SendHorizonal,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { LoginModal, RegisterModal } from "@/components/auth";
import {
  socratesAPI,
  type SocratesGlossaryRow,
  type SocratesPublicRow,
} from "@/lib/api";
import { useAuth } from "@/contexts/AuthContext";
import {
  ASK_SOCRATES_PATH,
  CITES_NOT_RECOMMENDS,
  errorLine,
  notCountedNote,
  MEMBER_CARD_BODY,
  QUESTION_SAVED_LINE,
  FOLLOW_UP_HINT,
  LONG_FOLLOW_UP,
  QUESTION_SAVED_MEMBER_LINE,
  SIGN_IN_LINE,
  SIGN_IN_MEMBER_LINE,
  THESIS_CHIP_LABEL,
  THESIS_TURN_LABEL,
  READING_TIME_LINE,
  THINKING_LINES,
  pickOne,
  questionsADay,
  receiptLine,
  sourcesSoFar,
  sourcesSoFarLine,
  type SocratesMessage,
  type SocratesWelcomeOffer,
} from "@/lib/socrates";
import { loadProofAnswer, peekProofAnswer } from "@/lib/accountCardData";
import { companiesOfAnswer, companyOfAnswer } from "@/lib/capCopy";
import AnswerNextSteps from "./AnswerNextSteps";
import NotOnFileNotice from "./NotOnFileNotice";
import RelatedAnswerLine from "./RelatedAnswerLine";
import { useRelatedAnswer } from "@/hooks/useRelatedAnswer";
import CompanyMatchLine from "./CompanyMatchLine";
import { useCompanyMatch } from "@/hooks/useCompanyMatch";
import { chipAsksAtOnce } from "@/lib/chipAsk";
import { isEmailVisit } from "@/lib/emailVisit";
import { trackSocrates } from "@/lib/analytics";
import type { SocratesChat } from "@/hooks/useSocrates";
import SocratesMarkdown from "./SocratesMarkdown";
import CapActions from "./CapActions";
import CapPanel from "./CapPanel";
import EvidencePanel from "./EvidencePanel";
import { ReceiptSheet } from "./ReceiptCard";
import type { SocratesReceipt } from "@/lib/receipts";
import CompanyScope from "./CompanyScope";
import SocratesEmptyState from "./SocratesEmptyState";
import SocratesWelcome from "./SocratesWelcome";
import SocratesCapabilities from "./SocratesCapabilities";

interface SocratesConversationProps {
  chat: SocratesChat;
  variant: "page" | "modal" | "dock";
  glossary?: SocratesGlossaryRow[];
  /** Pages that own their login modals pass these; otherwise the
   *  conversation opens its own. */
  onSignIn?: () => void;
  onRegister?: () => void;
  /** A marker in an answer was pressed. The full page shows the receipt in
   *  its Evidence panel when that is in view and answers true; anywhere
   *  else (and when this answers false) it opens as a sheet here. */
  onReceipt?: (receipt: SocratesReceipt) => boolean;
  /** Sources under each answer (the modal and the dock; the page has the
   *  Evidence panel and shows them inline only below lg). */
  inlineSources?: "always" | "mobile" | "never";
  className?: string;
  /** The composer takes focus on mount. */
  autoFocus?: boolean;
  /** Sent once on mount — a suggestion tapped on a launcher. */
  initialPrompt?: string;
  /** The company the initial prompt was scoped to (a question kept
   *  through sign-up in the modal); it is sent under that scope. */
  initialScope?: { companyId: number; companyName: string } | null;
  /** A ref to the composer so a parent can focus it (the "/" shortcut). */
  composerRef?: React.RefObject<HTMLTextAreaElement | null>;
  /** The empty box's grey hint before the first question, in place of the
   *  default one (the homepage mascot's `?hint=`). Never typed or sent. */
  hint?: string | null;
  /** The first-question offer for a new account, shown before the first
   *  message in place of the example chips. One tap on it sends. */
  welcome?: SocratesWelcomeOffer | null;
  /** What Socrates can do, as his message before the first question, with
   *  the example chips under it (the header's "See what Socrates can do"). */
  capabilities?: boolean;
}

/** How close to the end (px) counts as "reading the tail": the stream is
 *  followed only from there, so a reader who scrolled up to read the start
 *  of a long answer is not dragged to its end on every delta. */
const FOLLOW_THRESHOLD = 80;
/** localStorage key: the first-answer hint has been shown in this browser. */
const FIRST_ANSWER_HINT_KEY = "socrates-first-answer-hint";
/** Tailwind's lg, where the page's conversation column takes over
 *  scrolling from the window. Kept as the CSS has it (rem), so a browser
 *  with a larger root font size switches both at the same width. */
const LG_QUERY = "(min-width: 64rem)";
/** Clearance under the sticky site header when the window scrolls. */
const HEADER_CLEARANCE = 80;
/** A scroll event this soon after a wheel, touch, scrollbar press or
 *  scroll key is the reader's. Later ones are the browser's own (a clamp
 *  after the document shrank, a phone's URL bar) or ours. */
const INTENT_WINDOW_MS = 1000;
const SCROLL_KEYS = new Set([
  "PageUp",
  "PageDown",
  "Home",
  "End",
  "ArrowUp",
  "ArrowDown",
  " ",
]);

/** The reader's question the answer at `idx` replied to: the message before
 *  it, or for a cross-examination (whose message is the button's fixed
 *  words) the question before that. */
function questionBefore(messages: SocratesMessage[], idx: number): string {
  let fallback = "";
  for (let i = idx - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role !== "user") continue;
    if (m.mode !== "cross_examine") return m.content;
    if (!fallback) fallback = m.content;
  }
  return fallback;
}

function Avatar({ size = 28 }: { size?: number }) {
  return (
    <Image
      src="/images/socrates-miner.png"
      alt=""
      width={size}
      height={size}
      /* The size as a style, not only as attributes: Tailwind's preflight
         gives every img `height: auto`, and an auto-height item in a flex
         row is stretched to the row. Beside a long answer the mascot was a
         strip 28px wide and as tall as the answer (419px measured on
         production, 2026-11-26). */
      style={{ width: size, height: size }}
      className="shrink-0 rounded-full bg-slate-800/60 object-cover"
      aria-hidden="true"
    />
  );
}

function InlineSources({
  message,
  className = "",
}: {
  message: SocratesMessage;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const n = message.sources?.length ?? 0;
  if (!n) return null;
  return (
    <div className={`mt-2 ${className}`}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="inline-flex min-h-8 items-center gap-1 text-xs font-medium text-slate-400 hover:text-gold-300"
        aria-expanded={open}
      >
        <ChevronDown
          className={`h-3.5 w-3.5 transition-transform ${open ? "rotate-180" : ""}`}
        />
        {n} source{n === 1 ? "" : "s"}
      </button>
      {open && (
        <EvidencePanel
          compact
          sources={message.sources ?? []}
          receipt={receiptLine(message.toolsCalled)}
          className="mt-1 rounded-lg border border-slate-800 bg-slate-900/60 p-1"
        />
      )}
    </div>
  );
}

/**
 * The conversation itself: messages, the typing bubble, Cross-examine, the
 * sign-in card, the quota banner and the composer with its @company scope
 * and the Socratic follow-up. Shared by the page, the modal and the company
 * dock; the parent owns the frame around it.
 *
 * On the page, before the first question, the composer sits at the top and
 * the suggestions under it; once there are messages it moves to the bottom
 * (the same node, re-ordered, so focus and an open picker survive) and the
 * list scrolls above it. The composer is first in the DOM either way, so
 * the tab order reaches the box before the suggestions that prefill it.
 */
export default function SocratesConversation({
  chat,
  variant,
  glossary,
  onSignIn,
  onRegister,
  onReceipt,
  inlineSources = "mobile",
  className = "",
  autoFocus = false,
  initialPrompt,
  initialScope,
  composerRef,
  hint,
  welcome,
  capabilities = false,
}: SocratesConversationProps) {
  const {
    messages,
    input,
    setInput,
    isLoading,
    streamStatus,
    liveSources,
    limitReached,
    paused,
    needsAccount,
    questionSaved,
    offer,
    tier,
    scope,
    scopeLocked,
    setCompanyScope,
    send,
    crossExamine,
    lastAssistant,
    usageRemaining,
    dailyLimit,
    isSignedIn,
    authLoading,
    resetsAt,
    resetsClock,
    capLimit,
    keptQuestion,
    takeKept,
    dismissKept,
    reminder,
    requestReminder,
    cancelReminder,
    unlimitedInterest,
    askForUnlimited,
    firstQuestion,
    setSaturday,
    dialogueId,
    dialogueMeta,
  } = chat;

  /* What a suggestion does when picked. The modal and the dock send it. The
     page fills the box for a member, who reads the question and presses
     send, so a click never spends one of the day's three by itself; a
     visitor with no session has none to spend, and for them the pick is
     asked: the question on screen with the account card under it, in one
     click where it took two (2026-11-26, lib/chipAsk.ts). */
  const pickSends =
    variant !== "page" || chipAsksAtOnce(authLoading, isSignedIn);

  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);

  /* One answer he has already given, linked from the account card: what
     the visitor's own question will get, readable without an account.
     About the company the question is scoped to when one is published,
     else the newest. Fetched only once the card shows. */
  const [proofAnswer, setProofAnswer] = useState<SocratesPublicRow | null>(
    null,
  );
  const scopeCompanyId = scope?.companyId;
  useEffect(() => {
    if (!needsAccount || !questionSaved) return;
    let cancelled = false;
    // Never rejects; null is no link, the card as it was.
    loadProofAnswer(scopeCompanyId).then((row) => {
      if (!cancelled) setProofAnswer(row);
    });
    return () => {
      cancelled = true;
    };
  }, [needsAccount, questionSaved, scopeCompanyId]);
  /* The copy the pop-up asked for at the click that opened it, when it has
     arrived (lib/accountCardData.ts): the card then draws with its link the
     first time, and the pop-up, which ends where the card ends, does not
     grow a moment later. */
  const proofLink =
    needsAccount && questionSaved
      ? // The company's own, once known; until then the newest, which is
        // what it will be unless an answer about the company is published.
        (peekProofAnswer(scopeCompanyId) ?? peekProofAnswer() ?? proofAnswer)
      : null;

  /* A visit that came from one of our emails is an account holder's
     (lib/emailVisit.ts): the card leads with signing in. Read when the card
     shows, which is only ever in the browser, after a press of Ask. */
  const fromEmail = useMemo(
    () => needsAccount && isEmailVisit(),
    [needsAccount],
  );

  const listRef = useRef<HTMLDivElement>(null);
  /* The account card and the block the composer sits in, for the scroll
     that keeps the card's button on screen (below). */
  const cardRef = useRef<HTMLDivElement>(null);
  const composerBoxRef = useRef<HTMLDivElement>(null);
  const localComposer = useRef<HTMLTextAreaElement | null>(null);
  const composer = composerRef ?? localComposer;
  const thinking = useMemo(() => pickOne(THINKING_LINES), []);
  const readSoFar = useMemo(() => sourcesSoFar(liveSources), [liveSources]);

  // The page below lg scrolls the window, not the list. One MediaQueryList,
  // made on first use.
  const lgQuery = useRef<MediaQueryList | null>(null);
  const windowScrolls = useCallback(() => {
    if (variant !== "page") return false;
    lgQuery.current ??= window.matchMedia(LG_QUERY);
    return !lgQuery.current.matches;
  }, [variant]);

  /* Where the reader is, and whether a scroll was theirs:
     - followRef: the stream is followed to its end. True until a question
       is sent; the reader scrolling to the end turns it back on, scrolling
       up turns it off. A loaded dialogue opens at its end.
     - pinRef: from a send until the question has reached the top of the
       view or the stream ends. A list with little below the question
       cannot scroll it there yet, so each delta re-pins until the answer
       below it is tall enough.
     - ownTopRef: the position our last programmatic scroll produced, kept
       until the one scroll event it causes has been seen.
     - intentAtRef: when the reader last did something that scrolls. */
  const followRef = useRef(true);
  const pinRef = useRef(false);
  const ownTopRef = useRef<number | null>(null);
  const intentAtRef = useRef(0);

  const currentTop = useCallback(
    () =>
      windowScrolls() ? window.scrollY : (listRef.current?.scrollTop ?? 0),
    [windowScrolls],
  );

  /** Scrolls to `target` (clamped by the browser) and records the result,
   *  or forgets it when nothing moved, since no event will follow. Returns
   *  the position reached. */
  const scrollTo = useCallback(
    (target: number) => {
      const el = listRef.current;
      const before = currentTop();
      if (windowScrolls()) window.scrollTo({ top: target });
      else if (el) el.scrollTop = target;
      const after = currentTop();
      ownTopRef.current = after !== before ? after : null;
      return after;
    },
    [currentTop, windowScrolls],
  );

  const scrollToBottom = useCallback(() => {
    const el = listRef.current;
    if (!el) return;
    scrollTo(
      windowScrolls() ? document.documentElement.scrollHeight : el.scrollHeight,
    );
  }, [scrollTo, windowScrolls]);

  /** Scrolls the latest question to the top of the view. Returns true once
   *  it is there; false when the scroll clamped short of it. */
  const scrollQuestionToTop = useCallback((): boolean => {
    const el = listRef.current;
    if (!el) return true;
    const nodes = el.querySelectorAll<HTMLElement>('[data-role="user"]');
    const q = nodes[nodes.length - 1];
    if (!q) return true;
    const target = windowScrolls()
      ? Math.max(
          0,
          q.getBoundingClientRect().top + window.scrollY - HEADER_CLEARANCE,
        )
      : Math.max(
          0,
          q.getBoundingClientRect().top -
            el.getBoundingClientRect().top +
            el.scrollTop -
            8,
        );
    return Math.abs(scrollTo(target) - target) < 2;
  }, [scrollTo, windowScrolls]);

  const onScroll = useCallback(() => {
    const top = currentTop();
    if (ownTopRef.current !== null && Math.abs(top - ownTopRef.current) < 2) {
      ownTopRef.current = null; // the one event our scroll caused
      return;
    }
    if (Date.now() - intentAtRef.current > INTENT_WINDOW_MS) return; // the browser's
    pinRef.current = false;
    let distance: number;
    if (windowScrolls()) {
      distance =
        document.documentElement.scrollHeight -
        window.scrollY -
        window.innerHeight;
    } else {
      const el = listRef.current;
      if (!el) return;
      distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    }
    followRef.current = distance < FOLLOW_THRESHOLD;
  }, [currentTop, windowScrolls]);

  // What counts as the reader meaning to scroll: wheel, touch, a press on
  // a scrollbar, or a scroll key outside a text field.
  useEffect(() => {
    const mark = () => {
      intentAtRef.current = Date.now();
    };
    const onKey = (e: KeyboardEvent) => {
      if (!SCROLL_KEYS.has(e.key)) return;
      const t = e.target as HTMLElement | null;
      const tag = t?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || t?.isContentEditable) return;
      mark();
    };
    const opts: AddEventListenerOptions = { passive: true, capture: true };
    window.addEventListener("wheel", mark, opts);
    window.addEventListener("touchmove", mark, opts);
    window.addEventListener("mousedown", mark, opts);
    window.addEventListener("keydown", onKey, opts);
    if (variant === "page") window.addEventListener("scroll", onScroll, opts);
    return () => {
      window.removeEventListener("wheel", mark, opts);
      window.removeEventListener("touchmove", mark, opts);
      window.removeEventListener("mousedown", mark, opts);
      window.removeEventListener("keydown", onKey, opts);
      window.removeEventListener("scroll", onScroll, opts);
    };
  }, [variant, onScroll]);

  const prevLen = useRef(0);
  const prevLoading = useRef(false);
  useEffect(() => {
    const last = messages[messages.length - 1];
    if (prevLoading.current && !isLoading) pinRef.current = false; // stream over
    prevLoading.current = isLoading;
    if (messages.length !== prevLen.current) {
      const grew = messages.length > prevLen.current;
      prevLen.current = messages.length;
      if (messages.length === 0) {
        followRef.current = true;
        pinRef.current = false;
      } else if (grew && last?.role === "user") {
        followRef.current = false;
        pinRef.current = !scrollQuestionToTop();
      } else if (pinRef.current) {
        pinRef.current = !scrollQuestionToTop();
      } else if (followRef.current) {
        scrollToBottom();
      }
    } else if (isLoading && (pinRef.current || followRef.current)) {
      // Streaming: place the text after React commits it.
      requestAnimationFrame(() => {
        if (pinRef.current) pinRef.current = !scrollQuestionToTop();
        else if (followRef.current) scrollToBottom();
      });
    }
  }, [messages, isLoading, scrollToBottom, scrollQuestionToTop]);

  /* The account card's button has to be on screen without scrolling: it is
     the one thing a visitor with no session can do next. Measured on
     production on 2026-11-26, it was not. The question is scrolled to the
     top of the list (above) and the card comes under it, but the list is
     only what the panel's header and composer leave: in the pop-up 314px
     of a 390x844 phone (button cut), 190px at 375x667 (button out of
     view; with a news row's long question, the card's headline too) and
     under 70px at 320x568 or on a phone held sideways; in a company's dock
     the button was cut on a 1366x900 desktop. Three things, all only while
     the card shows:
     - in the pop-up and the dock the composer steps aside (`hidden`
       below): nothing can be asked until there is a session, and on a
       phone its two-line hint cost 120 to 180px;
     - the panel takes the height a short screen has, and in the pop-up
       ends where the card does on a taller one (ChatInterface,
       CompanyChatbot);
     - the list, or the window on the page below lg, scrolls just far
       enough to bring the button's lower edge into view, so as much of
       the question as fits stays above it. Never upward, and not once the
       reader has scrolled for themselves. Again whenever the card changes
       height: its offer line is the fallback until the server's arrives,
       a line or two longer, and one scroll made at the first frame left
       the button 13 to 36px short on three of the phones measured. */
  const composerHidden = variant !== "page" && needsAccount;
  useEffect(() => {
    if (!needsAccount) return;
    const card = cardRef.current;
    const shownAt = Date.now();
    const reveal = () => {
      if (intentAtRef.current > shownAt) return;
      const button = cardRef.current?.querySelector("button");
      const el = listRef.current;
      if (!button || !el) return;
      const margin = 12;
      const edge = button.getBoundingClientRect().bottom + margin;
      if (windowScrolls()) {
        const bar = composerBoxRef.current?.getBoundingClientRect();
        const over = edge - (bar ? bar.top : window.innerHeight);
        if (over > 0) scrollTo(window.scrollY + over);
      } else {
        const over = edge - el.getBoundingClientRect().bottom;
        if (over > 0) scrollTo(el.scrollTop + over);
      }
    };
    // After the commit that drew the card, the taller panel and the
    // question's own scroll.
    const frame = requestAnimationFrame(reveal);
    const observer =
      card && typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(reveal)
        : null;
    if (card) observer?.observe(card);
    return () => {
      cancelAnimationFrame(frame);
      observer?.disconnect();
    };
  }, [needsAccount, messages.length, scrollTo, windowScrolls]);

  /* A layout effect, so the first frame painted already holds the question
     (and, for a visitor with no session, the account card): the state it
     sets is applied before the browser paints. As a passive effect the
     pop-up could paint the example chips for a frame first, which did not
     matter in a frame of fixed height and does now that the account card's
     frame ends where its content does (ChatInterface). */
  const firedInitial = useRef(false);
  useLayoutEffect(() => {
    if (initialPrompt && !firedInitial.current) {
      firedInitial.current = true;
      if (initialScope && !scopeLocked) {
        // The chip shows the scope; the send uses it now, before the
        // state update has landed.
        setCompanyScope({
          id: initialScope.companyId,
          name: initialScope.companyName,
        });
        send(initialPrompt, "", initialScope);
      } else {
        send(initialPrompt);
      }
    }
    // Firing once is the whole point; the ref is the control.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialPrompt]);

  useEffect(() => {
    if (autoFocus) composer.current?.focus();
  }, [autoFocus, composer]);

  const scopePicking = !scopeLocked && input.startsWith("@");

  const lastUserMode = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === "user") return messages[i].mode || "";
    }
    return "";
  }, [messages]);

  const lastIsAnswer =
    !!lastAssistant &&
    !lastAssistant.error &&
    !isLoading &&
    messages[messages.length - 1]?.role === "assistant";

  /* A thesis answer is a cross-examination already (Cross-Examine My
     Thesis): no second one under it. */
  const canCrossExamine =
    lastIsAnswer &&
    !limitReached &&
    lastUserMode !== "cross_examine" &&
    lastUserMode !== "thesis";
  const afterThesis = lastUserMode === "thesis";

  /* The Socratic follow-up: the question the model ended its answer with,
     offered where the reader's eyes go next (the composer), and gone the
     moment they start typing their own. */
  const followUp =
    lastIsAnswer && !limitReached && !input ? lastAssistant?.followUp : null;
  /* Over the box the chip is taken out of the answer's room, and in the
     pop-up and the dock that room is only what the frame leaves. Measured
     on 2026-12-04 with the chip over the box: on a 320x568 phone and on a
     phone held sideways the list was 24px, all of it padding, and a long
     one (a counter-question, shown whole: five or six lines on a phone)
     pushed the box 61px past the pop-up's frame. So on a screen 600px tall
     or less the chip stands under the answer, in the list, where the
     reading ends; a taller screen keeps it over the box. Both are in the
     page and the screen's height shows one. */
  // A thesis's one question back is the point of the answer: whole, never
  // cut at one line behind its longer label.
  const followUpIsLong =
    !!followUp && (afterThesis || followUp.length > LONG_FOLLOW_UP);
  const followUpInList = !!followUp && variant !== "page";
  const followUpChip = (where: "box" | "list") =>
    followUp ? (
      <button
        type="button"
        onClick={() => {
          trackSocrates("follow_up");
          send(followUp);
        }}
        title="Ask this next (↑ in the empty box puts it there first)"
        data-testid="follow-up-chip"
        className={`group min-h-10 w-full items-center gap-2 rounded-lg ${afterThesis ? "flex-wrap max-sm:gap-y-1" : ""} border border-slate-700/60 px-3 py-2 text-left text-sm text-slate-300 transition-colors hover:border-gold-500/50 hover:bg-gold-500/5 hover:text-gold-200 animate-fade-in ${
          where === "list"
            ? "hidden [@media(max-height:600px)]:flex"
            : followUpInList
              ? "mb-2 flex [@media(max-height:600px)]:hidden"
              : "mb-2 flex"
        }`}
      >
        {/* "One question back" is three words: on a phone it stands over
            the question, which keeps the row's width. */}
        <span
          className={`shrink-0 font-mono text-[10px] uppercase tracking-widest text-gold-500 ${
            afterThesis ? "max-sm:basis-full" : ""
          }`}
        >
          {afterThesis ? THESIS_CHIP_LABEL : "Next"}
        </span>
        {/* A counter-question is a figure and then its question:
            shown whole (lib/socrates LONG_FOLLOW_UP). */}
        <span
          className={`min-w-0 flex-1 ${
            followUpIsLong ? "leading-snug" : "truncate"
          }`}
        >
          {followUp}
        </span>
        <kbd className="hidden shrink-0 rounded border border-slate-700 px-1.5 py-0.5 font-mono text-[10px] text-slate-500 group-hover:text-slate-400 sm:inline">
          ↑
        </kbd>
        <CornerDownLeft className="hidden h-3.5 w-3.5 shrink-0 text-slate-600 group-hover:text-gold-400 sm:inline" />
      </button>
    ) : null;

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (scopePicking) return; // CompanyScope owns Enter/Escape while open
    if (e.key === "ArrowUp" && !input && followUp) {
      // Up in an empty box takes the follow-up in; Enter then sends it.
      // (Not Tab: that must keep moving focus for keyboard readers.)
      e.preventDefault();
      setInput(followUp);
      return;
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send(input);
    }
  };

  const openSignIn = () => (onSignIn ? onSignIn() : setShowLogin(true));
  const openRegister = () =>
    onRegister ? onRegister() : setShowRegister(true);

  const inlineClass =
    inlineSources === "always"
      ? ""
      : inlineSources === "mobile"
        ? "lg:hidden"
        : "hidden";

  const placeholder = paused
    ? "Socrates is paused until the account is topped up"
    : isLoading
      ? "Socrates is reading…"
      : variant !== "page" && messages.length > 0
        ? // A conversation under way in the pop-up or the dock: one line.
          // The box grows to its hint, and the default one is four lines
          // (128px) in a pop-up on a 320px phone, taken from the answer.
          FOLLOW_UP_HINT
        : scope
          ? `Ask about ${scope.companyName}…`
          : scopeLocked
            ? "Ask a question…"
            : hint && messages.length === 0
              ? hint
              : "Ask about a company, a financing, a report… (@ to scope to a company)";

  /* ── The day's questions are used (lib/capCopy.ts) ──
     The box steps aside for the cap panel: when they are back, the
     question that is kept, one button. Under the last answer, the two
     things that can still be set going. */
  const capped = limitReached && isSignedIn;
  useEffect(() => {
    if (capped) trackSocrates("cap_shown", { surface: variant });
  }, [capped, variant]);

  /* An example chip picked before the first question. At the cap there is
     no box to fill: the pick goes to send, which keeps it for when the
     questions are back. */
  const pickExample = (q: string) => {
    if (pickSends || capped) {
      send(q);
    } else {
      setInput(q);
      composer.current?.focus();
    }
  };
  /* The company the day's last answer is about, for "Watch {company}". */
  const capCompany = useMemo(
    () => (capped ? companyOfAnswer(lastAssistant?.sources, scope) : null),
    [capped, lastAssistant, scope],
  );
  /* Before the cap, the same reading for AnswerNextSteps (2026-12-02):
     Watch for one company, "Watch these N" for an answer about several. */
  const answerCompany = useMemo(
    () => (capped ? null : companyOfAnswer(lastAssistant?.sources, scope)),
    [capped, lastAssistant, scope],
  );
  const answerCompanies = useMemo(
    () => (capped ? [] : companiesOfAnswer(lastAssistant?.sources)),
    [capped, lastAssistant],
  );
  const { user } = useAuth();
  const consentEligible =
    isSignedIn &&
    !user?.is_superuser &&
    !!dialogueId &&
    dialogueMeta?.id === dialogueId &&
    dialogueMeta.publish_consent === false &&
    !dialogueMeta.is_public &&
    // The editor has asked for this very dialogue: the full page says so
    // in its own banner over the conversation, and one ask is enough.
    !(variant === "page" && dialogueMeta.publish_requested) &&
    sourcesSoFar(lastAssistant?.sources ?? []) > 0;
  const allowPublish = useCallback(
    async (on: boolean) => {
      if (!dialogueId) return;
      const d = await socratesAPI.updateDialogue(dialogueId, {
        publish_consent: on,
      });
      chat.setDialogueMeta((m) =>
        m && m.id === dialogueId
          ? {
              ...m,
              publish_consent: d.publish_consent ?? on,
              // Consent answers the editor's request, if he had made one.
              publish_requested: d.publish_requested ?? m.publish_requested,
            }
          : m,
      );
    },
    [dialogueId, chat],
  );
  /* Back with questions to spend: the one that was kept, offered above the
     box (never sent for them). Not when it is the "Next" chip's own
     question, which already stands there. */
  const keptChip =
    !capped &&
    keptQuestion &&
    !isLoading &&
    !input &&
    keptQuestion.question !== followUp
      ? keptQuestion
      : null;

  /* "He has answered this": a published answer to the words in the box,
     one line under it (hooks/useRelatedAnswer.ts). A link only: nothing is
     sent and no question is spent. Not while he is answering, at the cap
     or with the account card up, nor while the box is picking a company;
     and in the pop-up and the dock not on a screen 600px tall or less,
     where the box's block has no line to spare (the hook leaves it out). */
  const relatedAnswer = useRelatedAnswer(input, {
    enabled: !isLoading && !capped && !needsAccount && !scopePicking,
    companyId: scope?.companyId,
    compact: variant !== "page",
  });
  /* The companies on file that a name or ticker in the box names, each a
     link to its profile, or "No company by that name is covered on this
     site" (hooks/useCompanyMatch.ts, 2026-12-08). Under the same
     conditions as the line above; when it has something to say, the
     published-answer line waits (one line under the box). */
  const companyMatch = useCompanyMatch(input, {
    enabled: !isLoading && !capped && !needsAccount && !scopePicking,
    companyId: scope?.companyId,
    compact: variant !== "page",
  });

  // Auto-grow the composer to four lines. The placeholder is a dependency
  // too: an empty box is as tall as its placeholder, and "New dialogue"
  // swaps the one-line "reading" placeholder for the two-line default
  // without changing the (empty) text.
  // The box has to be able to shrink as well. Until 2026-12-04 it could
  // not: it carried `transition: all`, so the height read back right after
  // the reset to 0 was the transition's first frame, the old height, and a
  // box that had held a four-line hint or question stayed four lines tall
  // (124px over a one-line hint, measured). Its transition is on colours
  // only now.
  useEffect(() => {
    const el = composer.current;
    if (!el) return;
    el.style.height = "0px";
    el.style.height = `${Math.min(el.scrollHeight, 128)}px`;
  }, [input, placeholder, composer]);

  /* What a question costs, next to where it is spent. Before the first
     answer the limit is the tier's; after it, the server's count. */
  const quotaHint = useMemo(() => {
    if (!isSignedIn) return null;
    if (usageRemaining && usageRemaining.message_limit > 0) {
      const left = Math.max(
        0,
        usageRemaining.message_limit - usageRemaining.messages_today,
      );
      return `${left} of ${usageRemaining.message_limit} left today`;
    }
    if (dailyLimit > 0 && dailyLimit <= 100) return questionsADay(dailyLimit);
    return null;
  }, [isSignedIn, usageRemaining, dailyLimit]);

  const composerOnTop = variant === "page" && messages.length === 0;

  /* Under a reader's first finished answer, once per browser: a line on the
     two things that make him different (the sources and the cross-
     examination). Taught in place instead of a tour before the first
     question; marked seen the moment it shows. */
  const [hintFor, setHintFor] = useState<string | null>(null);

  /* Show me the receipts: the marker pressed, open as a sheet. */
  const [receiptOpen, setReceiptOpen] = useState<SocratesReceipt | null>(null);
  const openReceipt = (receipts: SocratesReceipt[], n: number) => {
    const receipt = receipts.find((r) => r.n === n);
    if (!receipt) return;
    trackSocrates("receipt_open", {
      surface: variant,
      kind: receipt.refs[0]?.kind,
    });
    if (onReceipt?.(receipt)) return;
    setReceiptOpen(receipt);
  };
  /* Only an answer this page waited for: a saved dialogue opened from the
     rail (or ?dialogue=) also ends on an assistant turn, and the hint used
     to land under that old answer and spend its one showing there. */
  const askedHere = useRef(false);
  useEffect(() => {
    if (isLoading) askedHere.current = true;
  }, [isLoading]);
  const lastMessage = messages[messages.length - 1];
  const firstAnswerId =
    !isLoading &&
    lastMessage?.role === "assistant" &&
    !lastMessage.error &&
    lastMessage.content.trim()
      ? lastMessage.id
      : null;
  useEffect(() => {
    if (!firstAnswerId || hintFor || !askedHere.current) return;
    try {
      if (localStorage.getItem(FIRST_ANSWER_HINT_KEY)) return;
      localStorage.setItem(FIRST_ANSWER_HINT_KEY, "1");
    } catch {
      return; // no storage: it would show on every answer
    }
    // eslint-disable-next-line react-hooks/set-state-in-effect -- shown once, after the answer finishes; storage decides and is read only on the client
    setHintFor(firstAnswerId);
  }, [firstAnswerId, hintFor]);

  return (
    <div className={`flex min-h-0 flex-1 flex-col ${className}`}>
      {/* ── Composer ── first in the DOM (tab order), drawn last once there
          are messages. One node, so moving it keeps focus and the picker. */}
      <div
        ref={composerBoxRef}
        className={`${composerHidden ? "hidden" : ""} ${composerOnTop ? "" : "order-last"} ${
          composerOnTop
            ? "px-1 pb-2 pt-1 sm:px-2"
            : variant === "page"
              ? "sticky bottom-0 z-10 rounded-b-2xl border-t border-slate-700/50 bg-slate-900/95 px-1 pb-3 pt-3 backdrop-blur sm:px-2"
              : "border-t border-slate-700/50 px-4 pb-3 pt-3"
        }`}
      >
        {capped ? (
          <CapPanel
            limit={capLimit}
            resetsAt={resetsAt}
            resetsClock={resetsClock}
            kept={keptQuestion}
            reminder={reminder}
            onRemind={requestReminder}
            onCancelReminder={cancelReminder}
            canUpgrade={tier === "explorer"}
            unlimitedInterest={unlimitedInterest}
            onAskForUnlimited={askForUnlimited}
          />
        ) : (
          <>
            {scope && !scopeLocked && (
              <div className="mb-2 flex items-center gap-2">
                <span className="inline-flex items-center gap-1.5 rounded-full border border-gold-500/40 bg-gold-500/10 py-1 pl-3 pr-1.5 text-xs text-gold-200">
                  Socrates on:{" "}
                  <strong className="font-semibold">{scope.companyName}</strong>
                  <button
                    type="button"
                    onClick={() => setCompanyScope(null)}
                    aria-label="Remove company scope"
                    className="rounded-full p-1 text-gold-300/80 hover:bg-gold-500/20 hover:text-white"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              </div>
            )}
            {followUpChip("box")}
            {keptChip && (
              <div
                data-testid="kept-chip"
                className="mb-2 flex items-stretch gap-1 animate-fade-in"
              >
                <button
                  type="button"
                  onClick={() => {
                    void takeKept().then(() => composer.current?.focus());
                  }}
                  title="Put it in the box"
                  className="flex min-h-11 min-w-0 flex-1 items-center gap-2 rounded-lg border border-gold-500/30 bg-gold-500/5 px-3 py-2 text-left text-sm text-slate-300 transition-colors hover:border-gold-500/60 hover:text-gold-200"
                >
                  <span className="shrink-0 font-mono text-[10px] uppercase tracking-widest text-gold-500">
                    Kept
                  </span>
                  <span className="min-w-0 flex-1 truncate">
                    {keptChip.question}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={dismissKept}
                  aria-label="Drop the kept question"
                  title="Drop it"
                  className="inline-flex min-h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-500 transition-colors hover:bg-slate-800/60 hover:text-slate-200"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            )}
            <div className="relative flex items-end gap-2">
              {scopePicking && (
                <CompanyScope
                  query={input.slice(1)}
                  onPick={(c) => {
                    setCompanyScope(c);
                    setInput("");
                    composer.current?.focus();
                  }}
                  onDismiss={() => setInput("")}
                  placement={composerOnTop ? "below" : "above"}
                />
              )}
              {!scopeLocked && !scope && (
                <button
                  type="button"
                  onClick={() => {
                    setInput("@");
                    composer.current?.focus();
                  }}
                  title="Scope to a company"
                  aria-label="Scope to a company"
                  className="hidden h-11 w-11 shrink-0 items-center justify-center rounded-[var(--radius-sm)] border border-slate-600 text-slate-400 transition-colors hover:border-gold-500/50 hover:text-gold-300 sm:inline-flex"
                >
                  <AtSign className="h-4 w-4" />
                </button>
              )}
              <textarea
                ref={composer}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                rows={1}
                maxLength={8000}
                placeholder={placeholder}
                disabled={isLoading || paused}
                aria-label="Your question for Socrates"
                className="glass-light min-h-11 flex-1 resize-none rounded-[var(--radius-sm)] border border-slate-600 px-4 py-2.5 text-[15px] text-slate-100 placeholder-slate-500 transition-colors focus:border-gold-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
              />
              <Button
                onClick={() => send(input)}
                disabled={isLoading || !input.trim() || paused || scopePicking}
                variant="primary"
                aria-label="Send"
                className="h-11 px-4"
              >
                <SendHorizonal className="h-4 w-4" />
                <span className="ml-1.5 hidden sm:inline">Ask</span>
              </Button>
            </div>
            {companyMatch ? (
              <CompanyMatchLine match={companyMatch} surface={variant} />
            ) : (
              relatedAnswer && (
                <RelatedAnswerLine answer={relatedAnswer} surface={variant} />
              )
            )}
            {(variant !== "page" || quotaHint) && (
              <div className="mt-1.5 flex items-baseline justify-between gap-3 text-[11px] text-slate-500">
                <span>{variant !== "page" ? CITES_NOT_RECOMMENDS : ""}</span>
                {quotaHint && <span className="shrink-0">{quotaHint}</span>}
              </div>
            )}
          </>
        )}
      </div>

      {/* ── Messages ── */}
      <div
        ref={listRef}
        onScroll={onScroll}
        className={`flex-1 overscroll-contain ${
          variant === "page"
            ? "overflow-visible px-1 py-2 sm:px-2 lg:overflow-y-auto"
            : "overflow-y-auto px-4 py-3"
        }`}
      >
        {messages.length === 0 && welcome ? (
          <SocratesWelcome
            question={welcome.question}
            dailyLimit={dailyLimit}
            onAsk={() => {
              trackSocrates("first_offer_sent", { key: welcome.kind });
              if (welcome.scope && !scopeLocked) {
                // As a replayed question does: the chip shows the scope and
                // the send uses it now, before the state update has landed.
                setCompanyScope({
                  id: welcome.scope.companyId,
                  name: welcome.scope.companyName,
                });
                send(welcome.question, "", welcome.scope);
              } else {
                send(welcome.question);
              }
            }}
          />
        ) : messages.length === 0 && capabilities ? (
          /* The header's "See what Socrates can do": his capabilities in the
             frame his answers have, then the example chips. Shown, not
             asked: nothing is sent and no question is spent. */
          <div className="space-y-5">
            <div
              data-testid="socrates-capabilities"
              className="flex gap-2.5 animate-slide-in-up"
            >
              <Avatar />
              <div className="min-w-0 flex-1">
                <div className="mb-1 text-xs font-medium text-slate-400">
                  Socrates
                </div>
                <div className="glass rounded-[var(--radius-md)] border border-slate-700 px-4 py-3">
                  <SocratesCapabilities
                    signedIn={isSignedIn}
                    dailyLimit={dailyLimit}
                  />
                </div>
              </div>
            </div>
            <SocratesEmptyState
              onAsk={pickExample}
              sends={pickSends}
              companyName={scope?.companyName}
              companyId={scope?.companyId}
              chipsOnly
            />
          </div>
        ) : messages.length === 0 ? (
          <SocratesEmptyState
            onAsk={pickExample}
            sends={pickSends}
            full={variant === "page"}
            companyName={scope?.companyName}
            companyId={scope?.companyId}
          />
        ) : (
          <div className="space-y-4">
            {messages.map((m, idx) => {
              const isLast = idx === messages.length - 1;
              if (m.role === "user") {
                return (
                  <div
                    key={m.id}
                    data-role="user"
                    className="flex justify-end animate-slide-in-up"
                  >
                    <div className="max-w-[85%] rounded-[var(--radius-md)] gradient-gold px-4 py-2.5 text-white sm:max-w-[75%]">
                      {m.mode === "cross_examine" && (
                        <div className="mb-0.5 flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wide text-white/80">
                          <Scale className="h-3 w-3" /> Cross-examination
                        </div>
                      )}
                      {m.mode === "recurring" && (
                        <div className="mb-0.5 text-[11px] font-semibold uppercase tracking-wide text-white/80">
                          Asked again on Saturday
                        </div>
                      )}
                      {m.mode === "thesis" && (
                        <div
                          data-testid="thesis-label"
                          className="mb-0.5 flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wide text-white/80"
                        >
                          <Scale className="h-3 w-3" /> {THESIS_TURN_LABEL}
                        </div>
                      )}
                      <div className="whitespace-pre-wrap text-[15px] leading-relaxed">
                        {m.content}
                      </div>
                    </div>
                  </div>
                );
              }
              return (
                <div key={m.id} className="flex gap-2.5 animate-slide-in-up">
                  <Avatar />
                  <div className="min-w-0 max-w-[92%] flex-1">
                    <div className="mb-1 text-xs font-medium text-slate-400">
                      Socrates
                    </div>
                    <div
                      className={`rounded-[var(--radius-md)] border px-4 py-3 ${
                        m.error
                          ? "border-red-500/30 bg-red-500/5"
                          : "glass border-slate-700"
                      }`}
                    >
                      {m.error ? (
                        <p className="text-sm text-red-200">
                          {errorLine({
                            paused: m.paused,
                            counted: m.counted,
                            afterTools: m.afterTools,
                            limit: dailyLimit,
                          })}
                          <span className="mt-1 block text-xs text-red-300/70">
                            {m.content}
                          </span>
                        </p>
                      ) : (
                        <SocratesMarkdown
                          text={m.content}
                          glossary={glossary}
                          receipts={m.receipts}
                          onReceipt={
                            m.receipts?.length
                              ? (n) => openReceipt(m.receipts ?? [], n)
                              : undefined
                          }
                        />
                      )}
                      {/* An answer that was never written gave its
                          question back: said here, to a reader with a cap. */}
                      {!m.error && notCountedNote(m.counted, dailyLimit) && (
                        <p
                          data-testid="socrates-not-counted"
                          className="mt-3 text-xs text-slate-400"
                        >
                          {notCountedNote(m.counted, dailyLimit)}
                        </p>
                      )}
                      {m.toolsCalled && m.toolsCalled.length > 0 && (
                        <p className="mt-3 text-[11px] text-slate-500">
                          {receiptLine(m.toolsCalled)}
                        </p>
                      )}
                      {/* The not-advice line stays under a thesis answer
                          (the doc's guardrail), on every surface. */}
                      {!m.error && messages[idx - 1]?.mode === "thesis" && (
                        <p
                          data-testid="thesis-not-advice"
                          className="mt-2 text-[11px] italic text-slate-500"
                        >
                          {CITES_NOT_RECOMMENDS}
                        </p>
                      )}
                      {inlineSources !== "never" && (
                        <InlineSources message={m} className={inlineClass} />
                      )}
                    </div>

                    {hintFor === m.id && (
                      <p className="mt-2 rounded-lg border border-gold-500/20 bg-gold-500/5 px-3 py-2 text-xs leading-relaxed text-slate-300 animate-fade-in">
                        {variant === "page"
                          ? "Every source he checked is listed under Evidence; open one to read it yourself. "
                          : "Every source he checked is listed under the answer; open one to read it yourself. "}
                        {/* A thesis answer has no Cross-examine button. */}
                        {messages[idx - 1]?.mode !== "thesis" && (
                          <>
                            <span className="text-gold-300">Cross-examine</span>{" "}
                            asks him what the evidence does not support.
                          </>
                        )}
                      </p>
                    )}

                    {/* Cross-examine, under the last answer only. The
                        follow-up question lives on the composer. */}
                    {isLast && canCrossExamine && (
                      <div className="mt-1.5 flex justify-end">
                        <button
                          type="button"
                          onClick={crossExamine}
                          title="What does the evidence not support?"
                          className="inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2 py-1 text-xs text-slate-400 transition-colors hover:bg-slate-800/60 hover:text-gold-300"
                        >
                          <Scale className="h-3.5 w-3.5" />
                          Cross-examine
                        </button>
                      </div>
                    )}

                    {/* The day's last answer: what can still be set going
                        with no question left (CapActions). */}
                    {isLast && capped && lastIsAnswer && (
                      <CapActions
                        saturdayQuestion={dialogueId ? firstQuestion : null}
                        saturdayOn={dialogueMeta?.recurring_weekly === true}
                        onSaturday={setSaturday}
                        company={capCompany}
                      />
                    )}

                    {/* A company the question named is not on file: the
                        editor has been told, and one email can say when it
                        is added (NotOnFileNotice, 2026-12-07). At the cap
                        too: it costs no question. */}
                    {isLast &&
                      lastIsAnswer &&
                      isSignedIn &&
                      !!m.notOnFile?.length && (
                        <NotOnFileNotice
                          surface={variant}
                          names={m.notOnFile}
                          question={questionBefore(messages, idx)}
                        />
                      )}

                    {/* Before the cap: Watch for what the answer is about,
                        or, where none applies, the one-time publish-consent
                        prompt (AnswerNextSteps, 2026-12-02). */}
                    {isLast && !capped && lastIsAnswer && isSignedIn && (
                      <AnswerNextSteps
                        surface={variant}
                        company={answerCompany}
                        companies={answerCompanies}
                        consentEligible={consentEligible}
                        onConsent={allowPublish}
                      />
                    )}

                    {/* Before the cap, the Saturday tap alone, under the
                        latest answer of a saved conversation (2026-11-27,
                        item 17): it was in the full page's menu only,
                        where no reader switched it on. It re-asks the
                        conversation's first question, which it names, so
                        it stands under the latest answer, not under each. */}
                    {isLast &&
                      !capped &&
                      lastIsAnswer &&
                      isSignedIn &&
                      dialogueId &&
                      firstQuestion && (
                        <CapActions
                          saturdayQuestion={firstQuestion}
                          saturdayOn={dialogueMeta?.recurring_weekly === true}
                          onSaturday={setSaturday}
                          company={null}
                        />
                      )}
                  </div>
                </div>
              );
            })}

            {/* Typing bubble: hidden once the streamed answer starts
                rendering as a real assistant message above. */}
            {isLoading &&
              messages[messages.length - 1]?.role !== "assistant" && (
                <div className="flex gap-2.5 animate-fade-in">
                  <Avatar />
                  <div className="glass rounded-[var(--radius-md)] border border-slate-700 px-4 py-3">
                    <div className="flex items-center gap-2">
                      <span className="animate-shimmer h-2 w-2 rounded-full bg-gold-500"></span>
                      <span
                        className="animate-shimmer h-2 w-2 rounded-full bg-gold-500"
                        style={{ animationDelay: "0.2s" }}
                      ></span>
                      <span
                        className="animate-shimmer h-2 w-2 rounded-full bg-gold-500"
                        style={{ animationDelay: "0.4s" }}
                      ></span>
                      <span className="pl-1 text-sm text-slate-400">
                        {streamStatus ? `${streamStatus}…` : thinking}
                      </span>
                    </div>
                    {/* How long, and how far he has got: until 2026-11-27
                        (item 16) the wait had no time on it, and the
                        sources he had read showed only in the full page's
                        Evidence panel, which a phone does not show. */}
                    <p className="mt-1 text-xs text-slate-500">
                      {READING_TIME_LINE}
                      {readSoFar > 0 && ` ${sourcesSoFarLine(readSoFar)}.`}
                    </p>
                  </div>
                </div>
              )}

            {/* A step he starts after his first words (a preamble, then a
                tool round): its label used to vanish with the first words,
                and the answer looked stalled for the whole round. */}
            {isLoading &&
              streamStatus &&
              messages[messages.length - 1]?.role === "assistant" && (
                <div
                  data-testid="socrates-step"
                  className="flex gap-2.5 text-sm text-slate-400"
                >
                  <span className="w-7 shrink-0" aria-hidden="true" />
                  <span className="flex items-center gap-2">
                    <span className="animate-shimmer h-2 w-2 rounded-full bg-gold-500" />
                    {streamStatus}…
                    {readSoFar > 0 && (
                      <span className="text-xs text-slate-500">
                        {sourcesSoFarLine(readSoFar)}
                      </span>
                    )}
                  </span>
                </div>
              )}

            {followUpInList && followUpChip("list")}

            {needsAccount && (
              <div
                ref={cardRef}
                data-testid="account-card"
                className="rounded-xl border border-gold-500/40 bg-slate-900/70 p-5 animate-slide-in-up"
              >
                <p className="mb-1 font-semibold text-white">
                  {fromEmail
                    ? questionSaved
                      ? QUESTION_SAVED_MEMBER_LINE
                      : SIGN_IN_MEMBER_LINE
                    : questionSaved
                      ? QUESTION_SAVED_LINE
                      : SIGN_IN_LINE}
                </p>
                <p className="mb-4 text-sm leading-relaxed text-slate-300">
                  {fromEmail
                    ? MEMBER_CARD_BODY
                    : offer.beta_free_access
                      ? `Free during the open beta: ${questionsADay(offer.signup_chat_limit).toLowerCase()} for Socrates, plus every company, every investor tool and every open financing. No credit card.`
                      : offer.free_trial_enabled
                        ? `It also starts a ${offer.free_trial_days}-day trial: ${questionsADay(offer.signup_chat_limit).toLowerCase()} for Socrates, every company, every investor tool and every open financing. No credit card.`
                        : `You get ${questionsADay(offer.fallback_chat_limit).toLowerCase()}, free. No credit card.`}
                </p>
                {fromEmail ? (
                  <div
                    data-testid="account-card-member"
                    className="flex flex-col gap-3 sm:flex-row"
                  >
                    <Button variant="primary" onClick={openSignIn}>
                      {questionSaved ? "Sign in and get my answer" : "Sign in"}
                    </Button>
                    <button
                      type="button"
                      onClick={openRegister}
                      className="min-h-11 px-3 py-2 text-left text-sm text-slate-400 transition-colors hover:text-gold-300 sm:text-center"
                    >
                      No account yet? Create one free
                    </button>
                  </div>
                ) : (
                  <div className="flex flex-col gap-3 sm:flex-row">
                    <Button variant="primary" onClick={openRegister}>
                      {offer.free_trial_enabled && !offer.beta_free_access
                        ? "Start free trial"
                        : questionSaved
                          ? "Create free account and get my answer"
                          : "Create free account"}
                    </Button>
                    <button
                      type="button"
                      onClick={openSignIn}
                      className="min-h-11 px-3 py-2 text-left text-sm text-slate-400 transition-colors hover:text-gold-300 sm:text-center"
                    >
                      Already have an account? Sign in
                    </button>
                  </div>
                )}
                {proofLink && (
                  <a
                    href={`${ASK_SOCRATES_PATH}/q/${proofLink.slug}`}
                    target="_blank"
                    rel="noopener"
                    onClick={() =>
                      trackSocrates("answer_click", {
                        slug: proofLink.slug,
                        via: "account_card",
                      })
                    }
                    className="mt-1 block min-h-11 py-2 text-sm leading-relaxed text-slate-400 transition-colors hover:text-gold-300"
                  >
                    {/* Wraps rather than truncates: on a phone one line
                        left eleven characters of the title. The arrow is
                        tied to the last word so it never wraps alone. */}
                    Read an answer he gave:{" "}
                    <span className="text-slate-300">
                      {proofLink.title}
                      {"\u00a0"}
                      <span aria-hidden="true">&rarr;</span>
                    </span>
                  </a>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {receiptOpen && (
        <ReceiptSheet
          receipt={receiptOpen}
          onClose={() => setReceiptOpen(null)}
        />
      )}
      {showLogin && (
        <LoginModal
          onClose={() => setShowLogin(false)}
          onSwitchToRegister={() => {
            setShowLogin(false);
            setShowRegister(true);
          }}
        />
      )}
      {showRegister && (
        <RegisterModal
          onClose={() => setShowRegister(false)}
          onSwitchToLogin={() => {
            setShowRegister(false);
            setShowLogin(true);
          }}
        />
      )}
    </div>
  );
}

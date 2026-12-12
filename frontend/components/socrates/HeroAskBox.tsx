"use client";

import {
  useCallback,
  useImperativeHandle,
  useRef,
  useState,
  useSyncExternalStore,
  type Ref,
} from "react";
import { useAssistant } from "@/contexts/AssistantContext";
import { useAuth } from "@/contexts/AuthContext";
import { CHIP_SHAPE } from "@/components/socrates/AskSocratesLink";
import { chipAsksAtOnce } from "@/lib/chipAsk";
import { questionsADay } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";
import { CAPABILITIES_LABEL } from "@/lib/socratesCapabilities";
import PublishedAnswerSheet from "@/components/socrates/PublishedAnswerSheet";
import { useAbArm, useAbExposure } from "@/components/ab/useAbTest";

/** What the page can do to the box: put a question in it, for the reader
 *  to read and send (the example picker's pick, for a member). */
export interface HeroAskBoxHandle {
  fill: (question: string) => void;
}

interface HeroAskBoxProps {
  /** Questions a day a new account gets, from the offer payload (fetched on
   *  the server), so the line under the box cannot promise more than
   *  registration grants. 0 means unlimited. */
  dailyLimit: number;
  ref?: Ref<HeroAskBoxHandle>;
}

/* The grey hint in the box, at the length and size the box has room for. A
   hint wider than the box is cut with an ellipsis mid-phrase, and it is the
   first thing a visitor reads there. The box has no Ask button beside it
   (below sm since 2026-12-01, at every width later that day: the owner), so
   the hint says whom the question goes to. Each width takes the first entry
   that fits, measured against the box beside the send icon: the middle one
   is about 340px at 16px and the phone box leaves 226px (320px screen) to
   336px (430px), so a phone takes the largest size down to 13px at which it
   fits, and where none does (screens under about 375px) the short one, whole
   rather than cut mid-word. From sm the long one (about 440px) leads: the
   box has 446px of room at 768px. */
const HINT_LONG = "Ask Socrates about a company, a financing, a drill result…";
const HINT_MIDDLE = "Ask Socrates about a company, a financing…";
const HINT_SHORT = "Ask Socrates about a company…";
const PHONE_HINTS: ReadonlyArray<readonly [string, number]> = [
  [HINT_MIDDLE, 16],
  [HINT_MIDDLE, 15],
  [HINT_MIDDLE, 14],
  [HINT_MIDDLE, 13],
  [HINT_SHORT, 15],
  [HINT_SHORT, 14],
  [HINT_SHORT, 13],
];
/* Not offered below sm, whose hints stay as they were: from 540px a phone's
   box would take it. */
const WIDE_HINTS: ReadonlyArray<readonly [string, number]> = [
  [HINT_LONG, 16],
  ...PHONE_HINTS,
];
/* The server's and the first paint's, until the box is measured: no media
   query matches there, so it is an entry of WIDE_HINTS. */
const FIRST_PAINT_HINT = 1;

/** The hero's breakpoint: below Tailwind's sm (640px) the hero is the
 *  phone layout. */
const PHONE_QUERY = "(max-width: 639.98px)";

function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    () => window.matchMedia(query).matches,
    // The server, and the first paint: no query matches.
    () => false,
  );
}

let measurer: CanvasRenderingContext2D | null | undefined;

/**
 * Which of `hints` fits the box: measured against the room the input has
 * beside the send icon, again when the box is resized or the web font
 * arrives (the same measure as AskBox's useFittingHint, over font sizes as
 * well as wordings). The last entry where none fits.
 *
 * Measured only then: the result is kept until the box is resized, the font
 * arrives or the list of hints changes, so a keystroke (which renders the
 * hero again) reads no layout. Until 2026-12-03 every render measured.
 */
function useFittingHint(
  inputRef: React.RefObject<HTMLInputElement | null>,
  hints: ReadonlyArray<readonly [string, number]>,
): readonly [string, number] {
  const firstPaint = WIDE_HINTS[FIRST_PAINT_HINT];
  const measured = useRef<{
    hints: ReadonlyArray<readonly [string, number]>;
    fit: readonly [string, number];
  } | null>(null);
  const subscribe = useCallback(
    (onChange: () => void) => {
      const input = inputRef.current;
      if (!input || typeof ResizeObserver === "undefined") return () => {};
      const remeasure = () => {
        measured.current = null;
        onChange();
      };
      const observer = new ResizeObserver(remeasure);
      observer.observe(input);
      let live = true;
      document.fonts?.ready
        .then(() => {
          if (live) remeasure();
        })
        .catch(() => {});
      return () => {
        live = false;
        observer.disconnect();
      };
    },
    [inputRef],
  );
  const getSnapshot = () => {
    const input = inputRef.current;
    if (!input) return firstPaint;
    if (measured.current?.hints === hints) return measured.current.fit;
    const fit = measureFit(input, hints);
    if (fit) measured.current = { hints, fit };
    return fit ?? firstPaint;
  };
  return useSyncExternalStore(subscribe, getSnapshot, () => firstPaint);
}

/** The first of `hints` that fits `input`'s text room, the last when none
 *  does; null when the page cannot measure text. */
function measureFit(
  input: HTMLInputElement,
  hints: ReadonlyArray<readonly [string, number]>,
): readonly [string, number] | null {
  if (measurer === undefined) {
    measurer = document.createElement("canvas").getContext("2d");
  }
  if (!measurer) return null;
  const style = getComputedStyle(input);
  // From the border box: for a text input Chrome's clientWidth already
  // leaves the padding out (see AskBox).
  const room =
    input.getBoundingClientRect().width -
    parseFloat(style.borderLeftWidth) -
    parseFloat(style.borderRightWidth) -
    parseFloat(style.paddingLeft) -
    parseFloat(style.paddingRight);
  const fits = hints.find(([text, px]) => {
    measurer!.font = `${style.fontStyle} ${style.fontWeight} ${px}px ${style.fontFamily}`;
    // Two pixels of slack: a hint that fits to the pixel still shows its
    // ellipsis in some browsers.
    return measurer!.measureText(text).width + 2 <= room;
  });
  return fits ?? hints[hints.length - 1];
}

/**
 * The homepage hero's question box (2026-11-26). Typing a question and
 * pressing Ask opens the site-wide Socrates modal with it already sent: a
 * signed-out visitor sees their question and the account card (the question
 * is kept through sign-up, lib/pendingAction.ts), a member sees the answer
 * start.
 *
 * It took the place of the gold "See what Socrates can do!" pill, which
 * typed "What are your capabilities?" into the box on /ask-socrates. Asked
 * on 2026-11-26 that question returned a 285-word feature list with no
 * company, number or source, and it spent one of a visitor's three
 * questions a day. Of the 230 visitors to the home page in the 28 days to
 * 2026-11-25, 24 pressed Ask; a question a visitor has typed is also what
 * carries them through sign-up (six of the seven who signed up from the
 * account card asked, four of the nineteen who signed up elsewhere).
 *
 * The gold "Ask Socrates" button beside the box (under it below md) is gone
 * and a send icon sits inside the box's right end; Return (the keyboard's
 * "send" key) submits as before. Below sm first (2026-12-01: the stacked
 * button cost a phone 52px of the hero), then at every width the same day
 * (the owner), which gives the box the button's width from md.
 */
export default function HeroAskBox({ dailyLimit, ref }: HeroAskBoxProps) {
  const [question, setQuestion] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const { open, warm } = useAssistant();
  const { user } = useAuth();
  const phone = useMediaQuery(PHONE_QUERY);
  const [hint, hintPx] = useFittingHint(
    inputRef,
    phone ? PHONE_HINTS : WIDE_HINTS,
  );

  useImperativeHandle(
    ref,
    () => ({
      fill: (text: string) => {
        setQuestion(text);
        inputRef.current?.focus();
      },
    }),
    [],
  );

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const text = question.trim();
    if (!text) {
      inputRef.current?.focus();
      return;
    }
    open(text, "home_ask_box");
    setQuestion("");
  };

  return (
    <form
      onSubmit={onSubmit}
      /* Before a question is put: what the account card shows
         (lib/accountCardData). */
      onPointerEnter={warm}
      onTouchStart={warm}
      onFocus={warm}
      aria-label="Ask Socrates"
      /* mb-2 and the offer line's mt-1 below sm: the owner wanted the
         phone's height back (2026-12-01). */
      className="mb-2 w-full max-w-2xl sm:mb-4"
    >
      {/* The box alone, with the send icon laid over its right end (relative
          is for that). */}
      <div className="relative flex">
        <label htmlFor="hero-ask-box" className="sr-only">
          Your question for Socrates
        </label>
        {/* 16px text: iOS zooms the page on focus for anything smaller. The
            hint alone may be smaller (--hint-size): zoom follows the input's
            font, not the placeholder's. text-ellipsis is the fallback should
            a hint still not fit. */}
        <input
          ref={inputRef}
          id="hero-ask-box"
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          maxLength={8000}
          placeholder={hint}
          enterKeyHint="send"
          autoComplete="off"
          style={{ "--hint-size": `${hintPx}px` } as React.CSSProperties}
          className="min-h-11 w-full min-w-0 flex-1 text-ellipsis rounded-full border border-slate-600 bg-slate-800/60 py-2 pl-4 pr-11 text-base text-white placeholder-slate-400 placeholder:text-[length:var(--hint-size,16px)] focus:border-gold-500 focus:outline-none focus:ring-2 focus:ring-gold-500/60 sm:pl-5"
        />
        {/* The send icon inside the box, a 44px target around a 32px gold
            disc; the form's only submit button, so Return submits. */}
        <button
          type="submit"
          aria-label="Ask Socrates"
          title="Ask Socrates"
          className="group absolute inset-y-0 right-0 flex w-11 cursor-pointer items-center justify-center rounded-full focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-gold-300"
        >
          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-gold-500 text-slate-950 shadow-sm transition-colors group-hover:bg-gold-400 group-active:bg-gold-600">
            <svg
              className="h-4 w-4"
              fill="none"
              stroke="currentColor"
              strokeWidth={2.5}
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M12 19V5m0 0l-6 6m6-6l6 6"
              />
            </svg>
          </span>
        </button>
      </div>
      {/* Kept in the layout for a member, so signing in moves nothing. */}
      <p
        className={`mt-1 text-sm text-slate-400 sm:mt-2 ${user ? "invisible" : ""}`}
        aria-hidden={user ? true : undefined}
      >
        Free account. {questionsADay(dailyLimit)}. No credit card.
      </p>
    </form>
  );
}

export interface HeroExample {
  /** What the option says. */
  label: string;
  /** The question it stands for. */
  question: string;
}

interface HeroExamplePickerProps {
  examples: HeroExample[];
  /** Puts a member's pick in the hero's box (HeroAskBoxHandle.fill). */
  onFill: (question: string) => void;
  className?: string;
  /** Question -> slug of the answer published to it (lib/experiments.ts
   *  matchPublishedAnswers): the hero's A/B arm B′ (home1). */
  answers?: Record<string, string>;
}

/** GA4 `via` for the picker. The chips it replaced sent `home_hero` (below
 *  sm until the morning of 2026-12-01, from sm until later that day). */
const PICKER_VIA = "home_hero_menu";

/* The list's first entry is not a question: "See what Socrates can do"
   opens the pop-up on his capabilities, as every header's button does
   (AskAssistantButton, openCapabilities): nothing is sent and none of the
   day's three is spent, for a visitor or a member (the owner, 2026-12-01).
   Its own `via`, so GA4 tells it from the questions and the header. */
const CAPABILITIES_VALUE = "capabilities";
const CAPABILITIES_VIA = "home_hero_capabilities";

/** Keys a closed select takes as a pick (see the picker's onKeyDown). */
const PICK_KEYS = new Set([
  "ArrowUp",
  "ArrowDown",
  "PageUp",
  "PageDown",
  "Home",
  "End",
]);

/**
 * The hero's example questions as one dropdown (2026-12-01): the three chips
 * took a phone four rows, about 200px, under the box, and a 640px screen as
 * much; from md two rows with the news link. Below sm first, then at every
 * width the same day (the owner).
 *
 * A pick does what a chip does (lib/chipAsk.ts): a member's goes into the
 * box above, to read and send, because a send spends one of the day's three;
 * a visitor with no session has none to spend, and theirs is asked at once
 * in the pop-up, which shows the account card.
 *
 * The control is a native select, laid transparent over a chip-shaped label:
 * the phone's own picker, keyboard and screen reader for free, closed by a
 * tap outside. Not a visible select: one is as wide as its longest option
 * (298px here), and its text must be 16px or iOS zooms the page when it
 * opens; the transparent one keeps 16px and the label sizes the pill, so it
 * shares a row with the news link from 360px. Its value stays on the
 * placeholder, so the same question can be picked twice.
 */
export function HeroExamplePicker({
  examples,
  onFill,
  className = "",
  answers = {},
}: HeroExamplePickerProps) {
  const { accessToken, isLoading } = useAuth();
  const { open, warm, openCapabilities } = useAssistant();

  /* The hero's A/B test (lib/experiments.ts, home1; B′, the owner's choice
     of 2026-12-11): a signed-out visitor in arm B who picks a question
     reads the answer the editor published to it. Only while every question
     in the list has one, so arm B is the same treatment for everyone in it;
     members are not in the test (their picks fill the box). The sign-ups
     are counted from the accounts (User.ab_arms). */
  const allAnswered =
    examples.length > 0 && examples.every((q) => Boolean(answers[q.question]));
  const arm = useAbArm("home1", {
    enabled: !isLoading && !accessToken && allAnswered,
  });
  useAbExposure("home1", arm);
  const [sheet, setSheet] = useState<{
    slug: string;
    question: string;
  } | null>(null);

  const onChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    if (e.target.value === CAPABILITIES_VALUE) {
      // openCapabilities() sends `socrates_open` with this `via` itself.
      openCapabilities(CAPABILITIES_VIA);
      return;
    }
    const picked = examples[Number(e.target.value)];
    if (!picked) return;
    const published = answers[picked.question];
    if (
      arm === "b" &&
      published &&
      chipAsksAtOnce(isLoading, Boolean(accessToken))
    ) {
      trackSocrates("answer_click", { via: "home_hero_published" });
      setSheet({ slug: published, question: picked.question });
      return;
    }
    if (chipAsksAtOnce(isLoading, Boolean(accessToken))) {
      // open() sends `socrates_open` with this `via` itself.
      open(picked.question, PICKER_VIA);
      return;
    }
    trackSocrates("box_prefill", { via: PICKER_VIA, label: picked.label });
    onFill(picked.question);
  };

  /* A closed select on Windows takes an arrow key or a typed letter as a
     pick, with no list shown: tabbing to the picker and pressing ArrowDown
     asked the first question at once (measured in Chrome, 2026-12-01, when
     the picker reached desktops). Those keys open the list instead, where
     they move through it and Return picks. Where showPicker() is missing the
     browser's own handling stays. */
  const onKeyDown = (e: React.KeyboardEvent<HTMLSelectElement>) => {
    const select = e.currentTarget;
    if (typeof select.showPicker !== "function") return;
    const typed =
      e.key.length === 1 &&
      e.key !== " " &&
      !e.ctrlKey &&
      !e.metaKey &&
      !e.altKey;
    if (!PICK_KEYS.has(e.key) && !typed) return;
    e.preventDefault();
    try {
      select.showPicker();
    } catch {
      // Already open, or not allowed here: nothing is picked either way.
    }
  };

  return (
    <div
      className={`${CHIP_SHAPE} relative border-gold-500/40 text-gold-300 hover:border-gold-400 hover:bg-gold-500/10 hover:text-gold-200 has-[select:focus-visible]:border-gold-400 has-[select:focus-visible]:ring-2 has-[select:focus-visible]:ring-gold-500/60 ${className}`}
    >
      <label htmlFor="hero-examples" className="sr-only">
        Example questions for Socrates
      </label>
      {/* What shows; the select below is what is pressed. */}
      <span aria-hidden="true">Try asking…</span>
      <svg
        className="h-3.5 w-3.5 shrink-0"
        fill="none"
        stroke="currentColor"
        strokeWidth={2.5}
        viewBox="0 0 24 24"
        aria-hidden="true"
      >
        <path strokeLinecap="round" strokeLinejoin="round" d="M6 9l6 6 6-6" />
      </svg>
      <select
        id="hero-examples"
        value=""
        onChange={onChange}
        onKeyDown={onKeyDown}
        /* Before the pick: what the account card shows (lib/accountCardData). */
        onFocus={warm}
        onTouchStart={warm}
        onPointerEnter={warm}
        /* -inset-px: over the pill's border too, so the target is the
           pill's full 44px. */
        className="absolute -inset-px cursor-pointer appearance-none rounded-full text-base opacity-0 scheme-dark"
      >
        <option value="" disabled>
          Try asking…
        </option>
        <option value={CAPABILITIES_VALUE}>{CAPABILITIES_LABEL}</option>
        {examples.map((q, i) => (
          <option key={q.label} value={i}>
            {q.label}
          </option>
        ))}
      </select>
      {sheet && (
        <PublishedAnswerSheet
          slug={sheet.slug}
          question={sheet.question}
          onClose={() => setSheet(null)}
          onUnavailable={() => {
            // Taken down since the page was built: what arm A does.
            setSheet(null);
            open(sheet.question, PICKER_VIA);
          }}
        />
      )}
    </div>
  );
}

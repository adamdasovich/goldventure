"use client";

import { useCallback, useRef, useState, useSyncExternalStore } from "react";
import { useAssistant } from "@/contexts/AssistantContext";
import { useAuth } from "@/contexts/AuthContext";
import { chipAsksAtOnce } from "@/lib/chipAsk";
import { goldCtaClasses } from "@/components/ui/Button";
import { CHIP_SHAPE } from "@/components/socrates/AskSocratesLink";
import { trackSocrates } from "@/lib/analytics";

export interface AskBoxChip {
  /** What the chip says. */
  label: string;
  /** The question it stands for. */
  prompt: string;
}

interface AskBoxProps {
  /** The input's id: one box a page. */
  id: string;
  /** Which box this is, for GA4 (`socrates_open` and `socrates_box_*`). */
  via: string;
  /** The grey hint, and a shorter one for a narrower box. The longest that
   *  fits is shown (useFittingHint); when neither does, "Ask Socrates…". */
  hint: string;
  hintShort: string;
  chips?: AskBoxChip[];
  /** "fill": a chip puts its question in the box, for a member to read and
   *  send (the rule on every page where a click must not spend a question);
   *  a visitor with no session has none to spend, and for them the chip
   *  asks at once, which shows the account card (lib/chipAsk.ts).
   *  "send": a chip asks at once for everyone, as the dock's own chips do. */
  chipMode?: "fill" | "send";
  /** Where a question goes. Default: the site-wide pop-up, already sent. */
  onAsk?: (question: string) => void;
  /** Extra GA4 parameters (a guide's slug, a company's id). */
  context?: Record<string, string | number>;
  /** "center" for a centred hero; "start" in a column of text. */
  align?: "center" | "start";
  className?: string;
}

/** The hint every box can show: 113px at 16px, and the narrowest box (a
 *  320px phone, inside a profile's card) has 112px to 146px of room. */
const HINT_FALLBACK = "Ask Socrates…";

let measurer: CanvasRenderingContext2D | null | undefined;

/**
 * The first of `hints` that fits the box, measured against the room the
 * input really has. Not a breakpoint: the same box is 494px wide in a guide's
 * header and 399px in a profile's card at the same screen width, and a hint
 * chosen by screen width was cut with an ellipsis in nine of the twenty-two
 * places first measured (2026-11-26). The server and the first paint send
 * the shortest, which always fits; the measure follows once the input is
 * on the page, and again when it is resized or the web font arrives.
 */
function useFittingHint(
  inputRef: React.RefObject<HTMLInputElement | null>,
  hints: string[],
): string {
  const fallback = hints[hints.length - 1];
  const subscribe = useCallback(
    (onChange: () => void) => {
      const input = inputRef.current;
      if (!input || typeof ResizeObserver === "undefined") return () => {};
      const observer = new ResizeObserver(onChange);
      observer.observe(input);
      let live = true;
      document.fonts?.ready
        .then(() => {
          if (live) onChange();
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
    if (!input) return fallback;
    if (measurer === undefined) {
      measurer = document.createElement("canvas").getContext("2d");
    }
    if (!measurer) return fallback;
    const style = getComputedStyle(input);
    measurer.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    // From the border box, not clientWidth: for a text input Chrome's
    // clientWidth already leaves the padding out (248 for a 282px box with
    // 16px either side), and taking the padding off again judged every
    // hint against 32 to 40px less room than it had.
    const room =
      input.getBoundingClientRect().width -
      parseFloat(style.borderLeftWidth) -
      parseFloat(style.borderRightWidth) -
      parseFloat(style.paddingLeft) -
      parseFloat(style.paddingRight);
    // Two pixels of slack: a hint that fits to the pixel still shows its
    // ellipsis in some browsers.
    return (
      hints.find((h) => measurer!.measureText(h).width + 2 <= room) ?? fallback
    );
  };
  return useSyncExternalStore(subscribe, getSnapshot, () => fallback);
}

/**
 * A question box for Socrates on a page that is about something else: the
 * company directory, a guide, a company's Overview tab. One row at every
 * width (the input and its button), and optionally a row of chips.
 *
 * Why: in the 28 days to 2026-11-25, /companies had 159 visitors and the
 * guides 220, and 5 to 7 of each pressed Ask; nothing on /companies named
 * Socrates but the header button, and a guide's block sat 1.5 to 5 screens
 * down. The home page's box (HeroAskBox) is its own component: it carries
 * the offer line and three hint lengths measured for that layout.
 *
 * A typed question opens the pop-up already sent (a signed-out visitor
 * sees it with the account card, and it is kept through sign-up). So does
 * a chip for that visitor, since 2026-11-26; a member's chip fills the box.
 */
export default function AskBox({
  id,
  via,
  hint,
  hintShort,
  chips = [],
  chipMode = "fill",
  onAsk,
  context = {},
  align = "start",
  className = "",
}: AskBoxProps) {
  const [question, setQuestion] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const { open, warm } = useAssistant();
  const { accessToken, isLoading: authLoading } = useAuth();
  const placeholder = useFittingHint(inputRef, [
    hint,
    hintShort,
    HINT_FALLBACK,
  ]);

  const ask = (text: string, label?: string) => {
    trackSocrates("box_ask", {
      via,
      ...context,
      ...(label ? { label } : {}),
    });
    if (onAsk) onAsk(text);
    else open(text, via);
  };

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const text = question.trim();
    if (!text) {
      inputRef.current?.focus();
      return;
    }
    ask(text);
    setQuestion("");
  };

  const onChip = (chip: AskBoxChip) => {
    if (
      chipMode === "send" ||
      chipAsksAtOnce(authLoading, Boolean(accessToken))
    ) {
      ask(chip.prompt, chip.label);
      return;
    }
    trackSocrates("box_prefill", { via, ...context, label: chip.label });
    setQuestion(chip.prompt);
    inputRef.current?.focus();
  };

  return (
    <div
      className={`w-full max-w-2xl ${className}`}
      /* Before a question is put: what the account card shows
         (lib/accountCardData). */
      onPointerEnter={warm}
      onTouchStart={warm}
      onFocus={warm}
    >
      <form
        onSubmit={onSubmit}
        aria-label="Ask Socrates"
        /* An A/B test's goal when a test counts on this page
           (components/ab/useAbTest.ts); inert otherwise. */
        data-ab-goal-form=""
        className="flex gap-2"
      >
        <label htmlFor={id} className="sr-only">
          Your question for Socrates
        </label>
        {/* 16px text: iOS zooms the page on focus for anything smaller.
            text-ellipsis is the fallback should a hint still not fit. */}
        <input
          ref={inputRef}
          id={id}
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          maxLength={8000}
          placeholder={placeholder}
          enterKeyHint="send"
          autoComplete="off"
          className="min-h-11 w-full min-w-0 flex-1 text-ellipsis rounded-full border border-slate-600 bg-slate-800/60 px-4 py-2 text-left text-base text-white placeholder-slate-400 focus:border-gold-500 focus:outline-none focus:ring-2 focus:ring-gold-500/60 sm:px-5"
        />
        <button
          type="submit"
          className={goldCtaClasses(
            "shrink-0 justify-center rounded-full px-4 py-2 uppercase tracking-[0.12em] sm:px-5",
          )}
        >
          Ask<span className="hidden sm:inline">&nbsp;Socrates</span>
        </button>
      </form>
      {chips.length > 0 && (
        /* One swipeable row on a phone, wrapped from sm: three chips
           stacked would cost the page 150px before its own content. */
        <div
          className={`mt-2 flex gap-2 overflow-x-auto scrollbar-none sm:flex-wrap sm:overflow-visible ${
            align === "center" ? "sm:justify-center" : ""
          }`}
        >
          {chips.map((chip) => (
            <button
              key={chip.label}
              type="button"
              title={chip.prompt}
              data-ab-goal=""
              onClick={() => onChip(chip)}
              className={`${CHIP_SHAPE} shrink-0 whitespace-nowrap border-gold-500/40 text-gold-300 hover:border-gold-400 hover:bg-gold-500/10 hover:text-gold-200`}
            >
              {chip.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

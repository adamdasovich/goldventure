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
import { goldCtaClasses } from "@/components/ui/Button";
import { CHIP_SHAPE } from "@/components/socrates/AskSocratesLink";
import { chipAsksAtOnce } from "@/lib/chipAsk";
import { questionsADay } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";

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

/* The grey hint in the box, at the length the box has room for. A hint
   wider than the box is cut with an ellipsis mid-phrase, and it is the first
   thing a visitor reads there. Measured at 16px (2026-11-26): the long one
   is 367px and needs a 409px box, which the row layout gives from 1024px
   (462px); the middle one needs 289px, which the box gives at every width
   from sm (342px at 640px). */
const HINT_LONG = "Ask about a company, a financing, a drill result…";
const HINT_MIDDLE = "Ask about a company, a financing…";

/* Below sm (2026-12-01) the box has no Ask button beside it, so the hint
   says whom the question goes to. The full hint is about 340px at 16px and
   the phone box leaves 226px (320px screen) to 336px (430px) beside the send
   icon, so it takes the largest size down to 13px at which it fits, measured
   against the box; where none does (screens under about 375px) the shorter
   one, whole rather than cut mid-word. The last entry is the server's and
   the first paint's. */
const HINT_PHONE = "Ask Socrates about a company, a financing…";
const HINT_PHONE_SHORT = "Ask Socrates about a company…";
const PHONE_HINTS: ReadonlyArray<readonly [string, number]> = [
  [HINT_PHONE, 16],
  [HINT_PHONE, 15],
  [HINT_PHONE, 14],
  [HINT_PHONE, 13],
  [HINT_PHONE_SHORT, 15],
  [HINT_PHONE_SHORT, 14],
  [HINT_PHONE_SHORT, 13],
];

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
    // The server, and the first paint: no query matches, so the middle
    // hint is sent, as it always was.
    () => false,
  );
}

let measurer: CanvasRenderingContext2D | null | undefined;

/**
 * Which of PHONE_HINTS fits the box, as an index: measured against the room
 * the input has beside the send icon, again when the box is resized or the
 * web font arrives (the same measure as AskBox's useFittingHint, over font
 * sizes as well as wordings).
 */
function usePhoneHint(
  inputRef: React.RefObject<HTMLInputElement | null>,
  active: boolean,
): number {
  const fallback = PHONE_HINTS.length - 1;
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
    if (!active || !input) return fallback;
    if (measurer === undefined) {
      measurer = document.createElement("canvas").getContext("2d");
    }
    if (!measurer) return fallback;
    const style = getComputedStyle(input);
    // From the border box: for a text input Chrome's clientWidth already
    // leaves the padding out (see AskBox).
    const room =
      input.getBoundingClientRect().width -
      parseFloat(style.borderLeftWidth) -
      parseFloat(style.borderRightWidth) -
      parseFloat(style.paddingLeft) -
      parseFloat(style.paddingRight);
    const fits = PHONE_HINTS.findIndex(([text, px]) => {
      measurer!.font = `${style.fontStyle} ${style.fontWeight} ${px}px ${style.fontFamily}`;
      // Two pixels of slack: a hint that fits to the pixel still shows its
      // ellipsis in some browsers.
      return measurer!.measureText(text).width + 2 <= room;
    });
    return fits === -1 ? fallback : fits;
  };
  return useSyncExternalStore(subscribe, getSnapshot, () => fallback);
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
 * Below sm (2026-12-01) the gold "Ask Socrates" button under the box is gone
 * and a send icon sits inside the box's right end; Return (the keyboard's
 * "send" key) submits as before. The stacked button cost a phone 52px of
 * the hero.
 */
export default function HeroAskBox({ dailyLimit, ref }: HeroAskBoxProps) {
  const [question, setQuestion] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const { open, warm } = useAssistant();
  const { user } = useAuth();
  const wide = useMediaQuery("(min-width: 1024px)");
  const phone = useMediaQuery(PHONE_QUERY);
  const phoneHint = PHONE_HINTS[usePhoneHint(inputRef, phone)];
  const hint = wide ? HINT_LONG : phone ? phoneHint[0] : HINT_MIDDLE;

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
      {/* One row from md. Between 640px and 768px a row left the box 206px,
          too narrow to read a question back in. Below sm only the box shows,
          with the send icon laid over its right end (relative is for that,
          and phone-only: from sm it changed the box's paint by a shade). */}
      <div className="flex flex-col gap-2 max-sm:relative md:flex-row">
        <label htmlFor="hero-ask-box" className="sr-only">
          Your question for Socrates
        </label>
        {/* 16px text: iOS zooms the page on focus for anything smaller. The
            hint alone may be smaller on a phone (--hint-size): zoom follows
            the input's font, not the placeholder's. text-ellipsis is the
            fallback should a hint still not fit. */}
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
          style={
            phone
              ? ({ "--hint-size": `${phoneHint[1]}px` } as React.CSSProperties)
              : undefined
          }
          className="min-h-11 w-full min-w-0 flex-1 text-ellipsis rounded-full border border-slate-600 bg-slate-800/60 px-5 py-2 text-base text-white placeholder-slate-400 focus:border-gold-500 focus:outline-none focus:ring-2 focus:ring-gold-500/60 max-sm:pl-4 max-sm:pr-11 max-sm:placeholder:text-[length:var(--hint-size,16px)]"
        />
        {/* The default button, so Return submits at every width; display:
            none below sm, which leaves implicit submission working. */}
        <button
          type="submit"
          className={goldCtaClasses(
            "shrink-0 justify-center gap-1.5 rounded-full px-5 py-2 uppercase tracking-[0.12em] max-sm:hidden",
          )}
        >
          Ask Socrates
        </button>
        {/* Below sm: the send icon inside the box, a 44px target around a
            32px gold disc. */}
        <button
          type="submit"
          aria-label="Ask Socrates"
          title="Ask Socrates"
          className="group absolute inset-y-0 right-0 flex w-11 cursor-pointer items-center justify-center rounded-full focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-gold-300 sm:hidden"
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
}

/** GA4 `via` for the picker, beside the chips' `home_hero`. */
const PICKER_VIA = "home_hero_menu";

/**
 * The hero's example questions as one dropdown, below sm (2026-12-01): the
 * three chips took a phone four rows, about 200px, under the box.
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
}: HeroExamplePickerProps) {
  const { accessToken, isLoading } = useAuth();
  const { open, warm } = useAssistant();

  const onChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const picked = examples[Number(e.target.value)];
    if (!picked) return;
    if (chipAsksAtOnce(isLoading, Boolean(accessToken))) {
      // open() sends `socrates_open` with this `via` itself.
      open(picked.question, PICKER_VIA);
      return;
    }
    trackSocrates("box_prefill", { via: PICKER_VIA, label: picked.label });
    onFill(picked.question);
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
        {examples.map((q, i) => (
          <option key={q.label} value={i}>
            {q.label}
          </option>
        ))}
      </select>
    </div>
  );
}

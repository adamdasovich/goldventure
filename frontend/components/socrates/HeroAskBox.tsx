"use client";

import { useRef, useState, useSyncExternalStore } from "react";
import { useAssistant } from "@/contexts/AssistantContext";
import { useAuth } from "@/contexts/AuthContext";
import { goldCtaClasses } from "@/components/ui/Button";
import { questionsADay } from "@/lib/socrates";

interface HeroAskBoxProps {
  /** Questions a day a new account gets, from the offer payload (fetched on
   *  the server), so the line under the box cannot promise more than
   *  registration grants. 0 means unlimited. */
  dailyLimit: number;
}

/* The grey hint in the box, at the length the box has room for. A hint
   wider than the box is cut with an ellipsis mid-phrase, and it is the first
   thing a visitor reads there. Measured at 16px (2026-11-26): the long one
   is 367px and needs a 409px box, which the row layout gives from 1024px
   (462px); the middle one needs 289px, which every phone from 360px wide
   gives (328px and up); the short one is for narrower phones (288px box). */
const HINT_LONG = "Ask about a company, a financing, a drill result…";
const HINT_MIDDLE = "Ask about a company, a financing…";
const HINT_SHORT = "Ask about a company…";

function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    () => window.matchMedia(query).matches,
    // The server, and the first paint: neither query matches, so the middle
    // hint is sent, which fits every screen but the narrowest phones.
    () => false,
  );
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
 */
export default function HeroAskBox({ dailyLimit }: HeroAskBoxProps) {
  const [question, setQuestion] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const { open, warm } = useAssistant();
  const { user } = useAuth();
  const wide = useMediaQuery("(min-width: 1024px)");
  const narrow = useMediaQuery("(max-width: 359px)");
  const hint = wide ? HINT_LONG : narrow ? HINT_SHORT : HINT_MIDDLE;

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
      className="mb-4 w-full max-w-2xl"
    >
      {/* One row from md. Between 640px and 768px a row left the box 206px,
          too narrow to read a question back in. */}
      <div className="flex flex-col gap-2 md:flex-row">
        <label htmlFor="hero-ask-box" className="sr-only">
          Your question for Socrates
        </label>
        {/* 16px text: iOS zooms the page on focus for anything smaller.
            text-ellipsis is the fallback should a hint still not fit. */}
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
          className="min-h-11 w-full min-w-0 flex-1 text-ellipsis rounded-full border border-slate-600 bg-slate-800/60 px-5 py-2 text-base text-white placeholder-slate-400 focus:border-gold-500 focus:outline-none focus:ring-2 focus:ring-gold-500/60"
        />
        <button
          type="submit"
          className={goldCtaClasses(
            "shrink-0 justify-center gap-1.5 rounded-full px-5 py-2 uppercase tracking-[0.12em]",
          )}
        >
          Ask Socrates
        </button>
      </div>
      {/* Kept in the layout for a member, so signing in moves nothing. */}
      <p
        className={`mt-2 text-sm text-slate-400 ${user ? "invisible" : ""}`}
        aria-hidden={user ? true : undefined}
      >
        Free account. {questionsADay(dailyLimit)}. No credit card.
      </p>
    </form>
  );
}

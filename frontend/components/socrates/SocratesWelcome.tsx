"use client";

import { Button } from "@/components/ui/Button";
import {
  WELCOME_HEADLINE,
  WELCOME_SUBLINE,
  questionsADay,
} from "@/lib/socrates";

interface SocratesWelcomeProps {
  /** The question on offer, written out in full: the new member reads what
   *  one tap will send. */
  question: string;
  /** The account's daily limit; 0 or less is no limit and the line under
   *  the question then says nothing of a count. */
  dailyLimit: number;
  onAsk: () => void;
}

/**
 * The pop-up before a new account's first question, in place of the example
 * chips: two lines saying the account exists, one question already written,
 * one button. Opened by FirstQuestionOffer on the page load that follows a
 * registration; the composer under it stays live for a question of their
 * own.
 *
 * The button has to be on screen without scrolling, on every phone: the
 * pop-up's list is what is left between its header and the composer, 222px
 * of a 375x667 screen when this was first measured, with the button 46px
 * below it. So the pop-up is taller while this shows (ChatInterface) and
 * the panel sheds what it can by the screen's HEIGHT, not its width: under
 * 600px the line under the question goes and the question is set smaller,
 * and under 480px (a phone on its side) the two lines share one and the
 * button sits beside the question. No picture in it for the same reason: a
 * dossier question for a long company name runs to five lines on a phone.
 */
export default function SocratesWelcome({
  question,
  dailyLimit,
  onAsk,
}: SocratesWelcomeProps) {
  return (
    <div
      data-testid="socrates-welcome"
      className="flex min-h-full flex-col items-center justify-center gap-4 py-1 [@media(max-height:600px)]:gap-2 [@media(max-height:600px)]:py-0"
    >
      <div className="max-w-xl text-center [@media(max-height:480px)]:flex [@media(max-height:480px)]:flex-wrap [@media(max-height:480px)]:items-baseline [@media(max-height:480px)]:justify-center [@media(max-height:480px)]:gap-x-2">
        <p className="font-display text-xl font-semibold leading-snug text-white sm:text-2xl [@media(max-height:480px)]:text-lg">
          {WELCOME_HEADLINE}
        </p>
        <p className="mt-0.5 text-base text-slate-300 [@media(max-height:480px)]:mt-0 [@media(max-height:480px)]:text-sm">
          {WELCOME_SUBLINE}
        </p>
      </div>

      {/* The two short-screen ranges do not overlap (481-600px and up to
          480px) wherever they set the same property: two media variants of
          one property have no order to rely on. */}
      <div className="w-full max-w-xl rounded-xl border border-gold-500/40 bg-gold-500/5 p-4 [@media(max-height:600px)]:px-3 [@media(min-height:481px)_and_(max-height:600px)]:py-3 [@media(max-height:480px)]:flex [@media(max-height:480px)]:max-w-none [@media(max-height:480px)]:items-center [@media(max-height:480px)]:gap-3 [@media(max-height:480px)]:py-2">
        <p
          data-testid="socrates-welcome-question"
          className="text-[15px] leading-relaxed text-slate-100 text-pretty [@media(max-height:600px)]:text-sm [@media(max-height:600px)]:leading-snug [@media(max-height:480px)]:min-w-0 [@media(max-height:480px)]:flex-1"
        >
          {question}
        </p>
        <div className="mt-3 flex justify-end [@media(min-height:481px)_and_(max-height:600px)]:mt-2 [@media(max-height:480px)]:mt-0 [@media(max-height:480px)]:shrink-0">
          <Button
            variant="primary"
            onClick={onAsk}
            className="w-full sm:w-auto"
          >
            Ask Socrates
            <span aria-hidden="true" className="ml-1.5">
              &rarr;
            </span>
          </Button>
        </div>
      </div>

      <p className="text-center text-xs text-slate-500 [@media(max-height:600px)]:hidden">
        One tap sends it.
        {dailyLimit > 0 && dailyLimit <= 100
          ? ` ${questionsADay(dailyLimit)}.`
          : ""}
      </p>
    </div>
  );
}

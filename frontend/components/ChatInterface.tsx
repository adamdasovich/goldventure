"use client";

import { useEffect } from "react";
import Link from "next/link";
import { ExternalLink } from "lucide-react";
import { Card, CardHeader, CardTitle, CardContent } from "./ui/Card";
import { Badge } from "./ui/Badge";
import { useSocrates } from "@/hooks/useSocrates";
import { useGlossaryTerms } from "@/hooks/useGlossaryTerms";
import {
  ASK_SOCRATES_PATH,
  WELCOME_COMPOSER_HINT,
  type SocratesWelcomeOffer,
} from "@/lib/socrates";
import { BETA_FREE_ACCESS } from "@/lib/beta";
import SocratesConversation from "@/components/socrates/SocratesConversation";

export { EXAMPLE_PROMPTS } from "@/lib/socrates";

interface ChatInterfaceProps {
  /** Sent once on mount — a suggestion tapped on the launcher. */
  initialPrompt?: string;
  /** The company that prompt was scoped to (a question kept through
   *  sign-up), sent under that scope. */
  initialScope?: { companyId: number; companyName: string } | null;
  /** The first-question offer for a new account (AssistantContext
   *  openWelcome): shown before the first message, one tap sends it. */
  welcome?: SocratesWelcomeOffer | null;
  /** What Socrates can do, as his first message (AssistantContext
   *  openCapabilities, the header's button): shown until a question is
   *  put. */
  capabilities?: boolean;
  /** Called once a question has been put here, the offered one or the
   *  reader's own, so the opener can tell an offer used from one closed. */
  onAsked?: () => void;
  /** Rendered as a close control in the header when present. */
  onClose?: () => void;
  className?: string;
}

/**
 * Ask Socrates in a card: the site-wide modal (AssistantContext) and the
 * embed on the NI 43-101 analyzer page. The conversation is the same
 * component the /ask-socrates page uses; this is the compact frame around
 * it, with a link to the full page for the Evidence panel and the dialogues.
 */
export default function ChatInterface({
  initialPrompt,
  initialScope,
  welcome,
  capabilities = false,
  onAsked,
  onClose,
  className = "",
}: ChatInterfaceProps = {}) {
  const chat = useSocrates({ surface: onClose ? "modal" : "embed" });
  const glossary = useGlossaryTerms();
  const asked = chat.messages.length > 0;
  useEffect(() => {
    if (asked) onAsked?.();
    // The opener's callback may be a new function each render; the change
    // that matters is the first message.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asked]);
  const fullPage = chat.dialogueId
    ? `${ASK_SOCRATES_PATH}?dialogue=${chat.dialogueId}`
    : ASK_SOCRATES_PATH;
  /* The account card is up, or is about to be: a question opened the pop-up
     and there is no session to send it with. Known from the first render, so
     the card does not open at one height and grow a frame later. */
  const accountCard =
    chat.needsAccount ||
    (Boolean(initialPrompt) && !chat.isSignedIn && !chat.authLoading);
  /* The card's frame: one steady box, so answers of any length scroll
     inside it. 70dvh on a screen 823px tall or more; a shorter one gets up
     to 36rem, never past the modal's own cap. It was a fixed 70dvh at every
     height until the first-question offer (at 70dvh a 375x667 phone left the
     list 222px and the offer's button sat below it) and the cap panel (cut
     by 21px on a 320x568 screen) each took the taller frame; since
     2026-12-04 an ordinary conversation has it too. Measured that day at
     70dvh, with an answer and its "Next" chip: the list was 24px on a
     320x568 phone and on a phone held sideways, all of it padding, so none
     of the answer was in view, and a counter-question's chip pushed the box
     61px past the frame's lower edge.
     With the account card up the frame ends where the card ends, up to
     that same cap: the card is all there is (its composer is hidden), and
     at a fixed height a 1366x900 screen showed 220px of blank panel under
     it (the owner, 2026-11-26: "get rid of the empty space"). On a phone
     the card is taller than the cap, so the frame is the cap and the list
     scrolls, as measured in SocratesConversation. */
  const frame = accountCard
    ? "max-h-[max(70dvh,min(calc(100dvh-2rem),36rem))]"
    : "h-[max(70dvh,min(calc(100dvh-2rem),36rem))] max-h-[calc(100dvh-2rem)]";

  return (
    <Card
      id="chat-panel"
      variant="glass-strong"
      /* Opaque rather than glass: over a modal scrim the translucency let
         the page bleed through and the panel looked unfinished. */
      className={`flex w-full flex-col !bg-slate-900 !backdrop-blur-none border border-slate-700 ${frame} ${className}`}
    >
      <CardHeader className="border-b border-slate-700/50 !py-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <CardTitle id="assistant-title">Ask Socrates</CardTitle>
            <p className="mt-0.5 text-xs text-slate-500">
              He reads the filings. You keep the judgment.
            </p>
          </div>
          <div className="flex items-center gap-2 self-start sm:self-auto">
            {chat.isSignedIn &&
              chat.dailyLimit > 0 &&
              (chat.tier === "explorer" || BETA_FREE_ACCESS) &&
              (BETA_FREE_ACCESS ? (
                <Badge
                  variant="slate"
                  className="whitespace-nowrap"
                  title="Three questions a day on the free tier. The count resets at midnight, Toronto time."
                >
                  {chat.usageRemaining
                    ? `${Math.max(0, chat.usageRemaining.message_limit - chat.usageRemaining.messages_today)} of ${chat.usageRemaining.message_limit} left today`
                    : `${chat.dailyLimit} a day`}
                </Badge>
              ) : (
                <Link
                  href="/pricing"
                  className="inline-flex min-h-11 shrink-0 items-center self-start"
                >
                  <Badge
                    variant="slate"
                    className="cursor-pointer whitespace-nowrap transition-colors hover:border-gold-400/50"
                  >
                    {chat.dailyLimit} a day &middot; Upgrade
                  </Badge>
                </Link>
              ))}
            <Link
              href={fullPage}
              onClick={onClose}
              className="inline-flex min-h-11 items-center gap-1 rounded-lg px-2 text-xs text-slate-400 transition-colors hover:text-gold-300 lg:min-h-0"
              title="Open the full page with the Evidence panel and your dialogues"
            >
              <ExternalLink className="h-3.5 w-3.5" />
              Full page
            </Link>
            {onClose && (
              <button
                type="button"
                onClick={onClose}
                aria-label="Close Ask Socrates"
                className="-mr-2 p-2 text-slate-400 transition-colors hover:text-white"
              >
                <svg
                  className="h-5 w-5"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M6 18L18 6M6 6l12 12"
                  />
                </svg>
              </button>
            )}
          </div>
        </div>
      </CardHeader>

      <CardContent className="flex min-h-0 flex-1 flex-col !p-0">
        <SocratesConversation
          chat={chat}
          variant="modal"
          glossary={glossary}
          inlineSources="always"
          initialPrompt={initialPrompt}
          initialScope={initialScope}
          welcome={welcome}
          capabilities={capabilities}
          hint={welcome ? WELCOME_COMPOSER_HINT : undefined}
          /* With the offer up the button is the first thing to press; an
             open keyboard on a phone would cover it. Nor when a question
             opened the pop-up: a visitor's next press is the account
             card's button, and a member's box is disabled while he reads.
             Nor over the capabilities, which are there to be read. */
          autoFocus={
            Boolean(onClose) && !welcome && !initialPrompt && !capabilities
          }
        />
      </CardContent>
    </Card>
  );
}

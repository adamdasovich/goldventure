"use client";

import Link from "next/link";
import { ExternalLink } from "lucide-react";
import { Card, CardHeader, CardTitle, CardContent } from "./ui/Card";
import { Badge } from "./ui/Badge";
import { useSocrates } from "@/hooks/useSocrates";
import { useGlossaryTerms } from "@/hooks/useGlossaryTerms";
import { ASK_SOCRATES_PATH } from "@/lib/socrates";
import { BETA_FREE_ACCESS } from "@/lib/beta";
import SocratesConversation from "@/components/socrates/SocratesConversation";

export { EXAMPLE_PROMPTS } from "@/lib/socrates";

interface ChatInterfaceProps {
  /** Sent once on mount — a suggestion tapped on the launcher. */
  initialPrompt?: string;
  /** The company that prompt was scoped to (a question kept through
   *  sign-up), sent under that scope. */
  initialScope?: { companyId: number; companyName: string } | null;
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
  onClose,
  className = "",
}: ChatInterfaceProps = {}) {
  const chat = useSocrates({ surface: onClose ? "modal" : "embed" });
  const glossary = useGlossaryTerms();
  const fullPage = chat.dialogueId
    ? `${ASK_SOCRATES_PATH}?dialogue=${chat.dialogueId}`
    : ASK_SOCRATES_PATH;

  return (
    <Card
      id="chat-panel"
      variant="glass-strong"
      /* Height comes from the modal; the card just fills it. Opaque rather
         than glass: over a modal scrim the translucency let the page bleed
         through and the panel looked unfinished. */
      className={`flex h-[70dvh] max-h-[70dvh] w-full flex-col !bg-slate-900 !backdrop-blur-none border border-slate-700 ${className}`}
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
                  title="Three questions a day on the free tier. The count resets after midnight."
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
          autoFocus={Boolean(onClose)}
        />
      </CardContent>
    </Card>
  );
}

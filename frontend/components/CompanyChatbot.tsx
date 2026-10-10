"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { ExternalLink } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { useSocrates } from "@/hooks/useSocrates";
import { useGlossaryTerms } from "@/hooks/useGlossaryTerms";
import { ASK_SOCRATES_PATH } from "@/lib/socrates";
import SocratesConversation from "@/components/socrates/SocratesConversation";

interface CompanyChatbotProps {
  companyId: number;
  companyName: string;
}

/**
 * Ask Socrates about one company: the dock on the company page. Scoped to
 * the company endpoint, so every question is about this issuer unless the
 * reader says otherwise, and the full page can take the dialogue over.
 */
export default function CompanyChatbot({
  companyId,
  companyName,
}: CompanyChatbotProps) {
  const [isOpen, setIsOpen] = useState(false);
  const scope = useMemo(
    () => ({ companyId, companyName }),
    [companyId, companyName],
  );
  const chat = useSocrates({ scope, surface: "dock" });
  const glossary = useGlossaryTerms(isOpen);

  if (!isOpen) {
    return (
      <button
        onClick={() => setIsOpen(true)}
        className="fixed bottom-[calc(1.5rem+env(safe-area-inset-bottom))] right-4 z-50 flex max-w-[calc(100vw-2rem)] items-center gap-2 rounded-full bg-gradient-to-r from-gold-500 to-copper-500 px-4 py-2.5 font-semibold text-black shadow-lg transition-all hover:scale-105 hover:from-gold-600 hover:to-copper-600 sm:right-6 sm:px-5"
        aria-label={`Ask Socrates about ${companyName}`}
      >
        <Image
          src="/images/socrates-miner.png"
          alt=""
          width={28}
          height={28}
          className="h-7 w-7 rounded-full bg-slate-900/20 object-cover"
          aria-hidden="true"
        />
        {/* The company name is what overruns a 375px screen, and it also
            collides with the forum button pinned to the other corner. */}
        <span className="hidden sm:inline">
          Ask Socrates about {companyName}
        </span>
        <span className="sm:hidden">Ask Socrates</span>
      </button>
    );
  }

  return (
    <div className="fixed inset-x-3 bottom-[calc(0.75rem+env(safe-area-inset-bottom))] z-50 sm:inset-x-auto sm:bottom-6 sm:right-6 sm:w-[26rem]">
      <Card
        variant="glass-card"
        className="flex max-h-[min(36rem,calc(100dvh-2rem))] flex-col !bg-slate-900 shadow-2xl"
      >
        <CardHeader className="flex flex-row items-start justify-between gap-3 !p-4 pb-3">
          <div className="min-w-0">
            <CardTitle className="text-base">Ask Socrates</CardTitle>
            <p className="truncate text-xs text-slate-400">
              about {companyName}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <Link
              href={`${ASK_SOCRATES_PATH}?company=${companyId}${chat.dialogueId ? `&dialogue=${chat.dialogueId}` : ""}`}
              className="rounded-lg p-2 text-slate-400 transition-colors hover:text-gold-300"
              title="Open on the full page"
              aria-label="Open on the full page"
            >
              <ExternalLink className="h-4 w-4" />
            </Link>
            <button
              onClick={() => setIsOpen(false)}
              className="rounded-lg p-2 text-slate-400 transition-colors hover:text-white"
              aria-label="Close"
            >
              <svg
                className="h-5 w-5"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M6 18L18 6M6 6l12 12"
                />
              </svg>
            </button>
          </div>
        </CardHeader>

        <CardContent className="flex min-h-0 flex-1 flex-col !p-0">
          <div className="flex h-[min(26rem,55dvh)] min-h-0 flex-col">
            <SocratesConversation
              chat={chat}
              variant="dock"
              glossary={glossary}
              inlineSources="always"
              autoFocus
            />
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

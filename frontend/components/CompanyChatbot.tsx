"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { ExternalLink } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { useSocrates } from "@/hooks/useSocrates";
import { useGlossaryTerms } from "@/hooks/useGlossaryTerms";
import { ASK_SOCRATES_PATH, SOCRATES_ANSWERS_PATH } from "@/lib/socrates";
import { socratesAPI } from "@/lib/api";
import { trackSocrates } from "@/lib/analytics";
import { usePublishPageCompany } from "@/lib/pageCompany";
import { onCompanyDockAsk, onCompanyDockPrefill } from "@/lib/companyDock";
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
  // The root layout's first-question offer asks about this company by name.
  usePublishPageCompany(companyId, companyName);
  const scope = useMemo(
    () => ({ companyId, companyName }),
    [companyId, companyName],
  );
  // A question asked here before signing up is sent after the reload; the
  // dock opens itself so the reader sees it answered.
  const chat = useSocrates({
    scope,
    surface: "dock",
    onReplay: () => setIsOpen(true),
  });
  const glossary = useGlossaryTerms(isOpen);

  // A question put in the Overview tab's box (lib/companyDock.ts): the dock
  // opens and sends it, as if it had been typed here.
  const { send, setInput } = chat;
  useEffect(
    () =>
      onCompanyDockAsk((question) => {
        setIsOpen(true);
        void send(question);
      }),
    [send],
  );

  // "Cross-examine my thesis" (CompanyAskBox): the dock opens with "I'm
  // looking at {company} because " in its box and the caret after it, for
  // the reader to write their reasons. Nothing is sent.
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  useEffect(
    () =>
      onCompanyDockPrefill((text) => {
        setIsOpen(true);
        setInput(text);
        // After the open and the box's own autofocus have landed.
        window.setTimeout(() => {
          const box = composerRef.current;
          if (!box) return;
          box.focus();
          box.setSelectionRange(text.length, text.length);
        }, 60);
      }),
    [setInput],
  );

  /* Published answers about this company, readable without an account:
     what an answer looks like before spending a question. Fetched when the
     dock first opens, not on every profile view. */
  const [answerCount, setAnswerCount] = useState(0);
  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    socratesAPI
      .publicList(companyId)
      .then((r) => {
        if (!cancelled) setAnswerCount(r.results?.length ?? 0);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [isOpen, companyId]);

  if (!isOpen) {
    return (
      <button
        onClick={() => {
          // Opening the dock sent no event until 2026-11-26: only a
          // question or the account card showed it had been used.
          trackSocrates("open", {
            surface: "dock",
            via: "company_dock",
            company_id: companyId,
          });
          setIsOpen(true);
        }}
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
            {answerCount > 0 && (
              <Link
                href={`${SOCRATES_ANSWERS_PATH}?company=${companyId}`}
                onClick={() =>
                  trackSocrates("answers_open", {
                    via: "dock",
                    company_id: companyId,
                  })
                }
                className="mt-0.5 inline-block text-xs text-gold-400 hover:text-gold-300"
              >
                {answerCount === 1
                  ? "1 published answer about it →"
                  : `${answerCount} published answers about it →`}
              </Link>
            )}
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
          {/* While the account card shows, a short screen gives the list the
              height it has (never past the card's own cap above): at 55dvh
              a phone on its side left it 91px and the card's button was out
              of view (SocratesConversation has the numbers). */}
          <div
            className={`flex min-h-0 flex-col ${
              // The cap panel too (CapPanel): it is taller than the box it
              // stands in for, and the answer above it needs the room. And
              // any conversation under way (2026-12-04): at 55dvh, with an
              // answer and a counter-question's chip over the box, the list
              // was 34px on a 320x568 phone and none of the answer showed.
              chat.needsAccount || chat.limitReached || chat.messages.length > 0
                ? "h-[min(26rem,max(55dvh,calc(100dvh-7rem)))]"
                : "h-[min(26rem,55dvh)]"
            }`}
          >
            <SocratesConversation
              chat={chat}
              variant="dock"
              glossary={glossary}
              inlineSources="always"
              autoFocus
              composerRef={composerRef}
            />
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

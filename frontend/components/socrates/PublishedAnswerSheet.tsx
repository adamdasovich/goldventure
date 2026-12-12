"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Modal } from "@/components/ui/Modal";
import SocratesMarkdown from "@/components/socrates/SocratesMarkdown";
import { useAuthModal } from "@/contexts/AuthModalContext";
import { socratesAPI } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { trackSocrates } from "@/lib/analytics";

/**
 * Arm B′ of the homepage hero's A/B test (lib/experiments.ts, home1): a
 * signed-out visitor who picks one of the dropdown's questions reads the
 * answer the editor published to it, at once and with no model call, then
 * is offered an account to ask their own. Only answers the editor chose are
 * shown (nothing is published by this); the page link carries the sources.
 */
export default function PublishedAnswerSheet({
  slug,
  question,
  onClose,
  onUnavailable,
}: {
  slug: string;
  question: string;
  onClose: () => void;
  /** The answer did not load (taken down since the page was built). */
  onUnavailable?: () => void;
}) {
  const { openRegister } = useAuthModal();
  const [answer, setAnswer] = useState<{
    text: string;
    askedAt: string;
  } | null>(null);
  const [failed, setFailed] = useState(false);

  // The latest callback without re-running the fetch when it changes.
  const unavailable = useRef(onUnavailable);
  useEffect(() => {
    unavailable.current = onUnavailable;
  }, [onUnavailable]);

  useEffect(() => {
    let live = true;
    const fail = () => {
      if (!live) return;
      if (unavailable.current) unavailable.current();
      else setFailed(true);
    };
    socratesAPI
      .publicAnswer(slug)
      .then((d) => {
        if (!live) return;
        const first = d.turns.find((t) => t.role === "assistant");
        if (!first) {
          fail();
          return;
        }
        setAnswer({ text: first.content, askedAt: d.asked_at });
      })
      .catch(fail);
    return () => {
      live = false;
    };
  }, [slug]);

  const href = `/ask-socrates/q/${slug}`;

  return (
    <Modal onClose={onClose} size="lg" labelledBy="published-answer-heading">
      <div
        className="flex max-h-[85dvh] flex-col"
        data-testid="published-answer-sheet"
      >
        <div className="min-h-0 flex-1 overflow-y-auto p-5 sm:p-6">
          <p className="mb-1 text-xs font-semibold uppercase tracking-widest text-gold-400/80">
            Socrates has answered this
          </p>
          <h2
            id="published-answer-heading"
            className="mb-2 text-lg font-bold text-white sm:text-xl"
          >
            {question}
          </h2>
          {answer && (
            <p className="mb-4 text-sm text-slate-400">
              Asked {fmtDate(answer.askedAt)}. Figures are as of that day.
            </p>
          )}
          {answer ? (
            <SocratesMarkdown
              text={answer.text}
              glossaryLinks={false}
              className="text-slate-200"
            />
          ) : failed ? (
            <p className="text-slate-300">
              The answer did not load.{" "}
              <Link href={href} className="text-gold-400 hover:underline">
                Open it on its page
              </Link>
              .
            </p>
          ) : (
            <p className="text-slate-400">Loading the answer…</p>
          )}
        </div>
        <div className="border-t border-slate-700 bg-slate-900/80 p-4 sm:px-6">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <button
              type="button"
              onClick={() => {
                trackSocrates("signin_prompt", { via: "home_hero_published" });
                onClose();
                openRegister();
              }}
              className="inline-flex min-h-11 items-center justify-center rounded-lg bg-gold-500 px-5 py-2.5 font-semibold text-slate-900 transition-colors hover:bg-gold-400"
            >
              Ask your own question
            </button>
            <Link
              href={href}
              onClick={() =>
                trackSocrates("answer_click", { via: "home_hero_published" })
              }
              className="inline-flex min-h-11 items-center justify-center px-2 text-sm font-medium text-gold-400 hover:text-gold-300"
            >
              The full answer, with its sources →
            </Link>
          </div>
          <p className="mt-2 text-xs text-slate-400">
            Free account: 3 questions a day, no card.
          </p>
        </div>
      </div>
    </Modal>
  );
}

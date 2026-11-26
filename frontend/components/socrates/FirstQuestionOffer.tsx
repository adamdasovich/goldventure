"use client";

import { useEffect, useRef } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { preloadAssistant, useAssistant } from "@/contexts/AssistantContext";
import {
  firstQuestionFor,
  firstQuestionPlace,
  takeNewAccountMark,
} from "@/lib/firstQuestion";
import { waitForPageCompany } from "@/lib/pageCompany";

/** How long a company's page gets to say which company it is showing
 *  before the offer falls back to the general question. */
const COMPANY_WAIT_MS = 3000;

/**
 * On the page load that follows a registration with no saved question or
 * Watch (register() leaves the mark, lib/firstQuestion.ts), opens the Ask
 * Socrates pop-up on the first-question offer: "Your account is ready. Ask
 * your first question.", one question written for the page the account
 * landed on, one button. Once: the mark is taken on the first look, so a
 * reload or the next page shows nothing. Renders nothing itself.
 *
 * No effect cleanup, as components/PendingActions.tsx: under React
 * StrictMode (next dev) a cleanup would cancel the one run the ref allows.
 */
export default function FirstQuestionOffer() {
  const { accessToken, isLoading } = useAuth();
  const { openWelcome } = useAssistant();
  const ran = useRef(false);

  useEffect(() => {
    if (ran.current || isLoading || !accessToken) return;
    ran.current = true;
    if (!takeNewAccountMark()) return;
    const pathname = window.location.pathname;
    const place = firstQuestionPlace(pathname);
    if (place.kind === "none") return;
    (async () => {
      // The pop-up's code and what the question needs, together: the
      // pop-up then opens with the offer in it, not empty.
      const [company, toolQuestion] = await Promise.all([
        place.kind === "company"
          ? waitForPageCompany(place.companyId, COMPANY_WAIT_MS)
          : null,
        place.kind === "tool"
          ? import("@/app/investor-tools/tools")
              .then(
                ({ toolBySlug, toolSocratesQuestion }) =>
                  (slug: string) => {
                    const tool = toolBySlug(slug);
                    return tool?.available
                      ? toolSocratesQuestion(tool.socratesPrompt)
                      : null;
                  },
              )
              .catch(() => undefined)
          : undefined,
        preloadAssistant(),
      ]);
      // The new member moved on while this loaded: the offer was for the
      // page they landed on.
      if (window.location.pathname !== pathname) return;
      const offer = firstQuestionFor(pathname, { company, toolQuestion });
      if (offer) openWelcome(offer);
    })();
  }, [accessToken, isLoading, openWelcome]);

  return null;
}

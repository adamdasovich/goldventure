"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";
import Link from "next/link";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import { companyAPI } from "@/lib/api";
import { trackTool } from "@/lib/analytics";
import { toolSocratesQuestion, type ToolSocratesPrompt } from "./tools";
import { getToolCompany, subscribeToolCompany } from "./toolCompany";

/*
 * The client edges of a tool page. ToolPageLayout (and the drill scanner's
 * own shell) stay server components so the prose and JSON-LD render into the
 * HTML; these are the few pieces that need the browser: the page-view event,
 * the Socrates link that reads ?company_id=, and the Related-tools clicks.
 */

/** `tool_view`, once per tool page. Renders nothing. */
export function ToolViewTracker({ tool }: { tool: string }) {
  useEffect(() => {
    // ?via=socrates marks a visit from an answer's Evidence link
    // (claude_integration/socrates.py tool_links), so it can be told from
    // any other visit. Read off window.location: the page is prerendered.
    const via = new URLSearchParams(window.location.search).get("via");
    trackTool(
      "view",
      via && /^[a-z_]{1,32}$/.test(via) ? { tool, via } : { tool },
    );
  }, [tool]);
  return null;
}

/** A Related-tools card that records which tool it was followed from. */
export function RelatedToolLink({
  tool,
  from,
  href,
  className,
  children,
}: {
  tool: string;
  from: string;
  href: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Link
      href={href}
      onClick={() => trackTool("related", { tool, from })}
      className={className}
    >
      {children}
    </Link>
  );
}

const subscribeNever = () => () => {};

/**
 * ?company_id= as a number, or null. Read through useSyncExternalStore so
 * the server render (no URL) and the first client render agree, and the
 * real value follows straight after hydration without a mismatch. Read off
 * window.location rather than useSearchParams for the reason
 * DilutionTrackerClient gives: the hook forces a Suspense boundary on a
 * statically prerendered page.
 */
function useRequestedCompanyId(): number | null {
  const raw = useSyncExternalStore(
    subscribeNever,
    () => new URLSearchParams(window.location.search).get("company_id"),
    () => null,
  );
  return raw && /^\d+$/.test(raw) ? Number(raw) : null;
}

/**
 * "Ask Socrates" under a tool's intro, with a question about what the tool
 * measures. A page opened from another tool's chips (?company_id=) asks
 * about that company and scopes the dialogue to it, and a company picked in
 * a single-company tool replaces it; otherwise the question is sector-wide.
 * The link prefills /ask-socrates and never sends.
 */
export function ToolAskSocrates({
  tool,
  prompt,
}: {
  tool: string;
  prompt: ToolSocratesPrompt;
}) {
  const requestedId = useRequestedCompanyId();
  // A pick made inside the tool wins over ?company_id= (toolCompany.ts).
  const picked = useSyncExternalStore(
    subscribeToolCompany,
    getToolCompany,
    () => undefined,
  );
  const companyId = picked === undefined ? requestedId : null;
  const [resolved, setResolved] = useState<{
    id: number;
    name: string;
  } | null>(null);
  const [failedId, setFailedId] = useState<number | null>(null);

  useEffect(() => {
    if (companyId === null) return;
    let cancelled = false;
    companyAPI
      .getById(companyId)
      .then((c) => {
        if (!cancelled && c?.name) setResolved({ id: companyId, name: c.name });
        else if (!cancelled) setFailedId(companyId);
      })
      .catch(() => {
        if (!cancelled) setFailedId(companyId);
      });
    return () => {
      cancelled = true;
    };
  }, [companyId]);

  const scoped =
    picked !== undefined
      ? picked
      : resolved && resolved.id === companyId
        ? resolved
        : null;
  // Hidden (not removed) while the name loads, so the sector question does
  // not flash before the company one and the header keeps its height. An
  // unknown id falls back to the sector question, unscoped.
  const pending = companyId !== null && !scoped && failedId !== companyId;
  const question = toolSocratesQuestion(prompt, scoped?.name);

  return (
    <div
      className={`mt-5 flex flex-wrap items-center justify-center gap-x-3 gap-y-2 ${pending ? "invisible" : ""}`}
    >
      {/* The wrapper takes the click as it bubbles; AskSocratesLink records
          socrates_open itself and has no onClick of its own to extend. */}
      <span
        onClick={() =>
          trackTool("ask_socrates", {
            tool,
            ...(scoped ? { company_id: scoped.id } : {}),
          })
        }
      >
        <AskSocratesLink
          question={question}
          companyId={scoped?.id}
          companyName={scoped?.name}
          via="tool_page"
          variant="chip"
        >
          Ask Socrates
        </AskSocratesLink>
      </span>
      <span className="text-sm text-slate-400 max-w-xl">{question}</span>
    </div>
  );
}

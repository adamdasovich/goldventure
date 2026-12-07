"use client";

import React, { useEffect, useId, useState } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import SocratesMarkdown from "@/components/socrates/SocratesMarkdown";
import { companyHref } from "@/lib/companyUrl";
import { fmtDayToronto } from "@/lib/format";
import {
  askToPublish,
  citedCount,
  transcriptPath,
  whenToronto,
  type Transcript,
  type TranscriptTurn,
} from "@/lib/readerQuestionsApi";
import { AskMyself, LoadError, plural } from "./shared";
import { useAdminGet } from "./useAdminGet";

const MODE_LABELS: Record<string, string> = {
  cross_examine: "Cross-examination",
  thesis: "Thesis",
  recurring: "Saturday re-ask",
};

/** "12 s · 3 rounds · tools: company_dossier, news_search" under an answer. */
function runLine(t: TranscriptTurn): string {
  const parts: string[] = [];
  if (t.duration_ms !== null && t.duration_ms !== undefined)
    parts.push(`${Math.round(t.duration_ms / 1000)} s`);
  if (t.rounds !== null && t.rounds !== undefined)
    parts.push(plural(t.rounds, "round"));
  const tools = Array.from(new Set(t.tools_called ?? []));
  parts.push(tools.length ? `tools: ${tools.join(", ")}` : "no tools");
  return parts.join(" · ");
}

/**
 * The whole dialogue a reader's question is in, for the owner to read. The
 * one write here asks the reader to offer the dialogue for publication (or
 * takes that request back); publishing itself stays on
 * /admin/socrates-answers.
 */
export function TranscriptModal({
  turnId,
  onClose,
}: {
  turnId: number;
  onClose: () => void;
}) {
  const headingId = useId();
  const { data, error, loading, reload, replace } = useAdminGet<Transcript>(
    transcriptPath(turnId),
  );
  const [busy, setBusy] = useState(false);
  const [askError, setAskError] = useState<string | null>(null);

  // Bring the question that was opened into view once the dialogue is in.
  const loaded = data !== null;
  useEffect(() => {
    if (!loaded) return;
    document
      .getElementById(`rq-turn-${turnId}`)
      ?.scrollIntoView({ block: "nearest" });
  }, [loaded, turnId]);

  const ask = async (dialogueId: number, yes: boolean) => {
    setBusy(true);
    setAskError(null);
    try {
      const next = await askToPublish(dialogueId, yes);
      // The endpoint answers with the dialogue again; anything else is read
      // afresh.
      if (Array.isArray(next.turns)) replace(next);
      else reload();
    } catch (err) {
      setAskError(
        err instanceof Error ? err.message : "That did not go through",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal onClose={onClose} labelledBy={headingId} size="2xl">
      <div className="rounded-lg border border-slate-700 bg-slate-800">
        <div className="sticky top-0 z-10 flex items-start justify-between gap-3 rounded-t-lg border-b border-slate-700 bg-slate-800 p-4">
          <div className="min-w-0">
            <h2
              id={headingId}
              className="break-words text-lg font-semibold text-slate-100"
            >
              {data ? data.reader.label : "Reader's dialogue"}
            </h2>
            {data && (
              <p className="mt-0.5 break-words text-xs text-slate-400">
                Started {fmtDayToronto(data.asked_at)}
                {data.company && (
                  <>
                    {" · "}
                    <Link
                      href={companyHref(data.company)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-gold-400 hover:text-gold-300"
                    >
                      {data.company.name}
                      {data.company.ticker ? ` (${data.company.ticker})` : ""}
                    </Link>
                  </>
                )}
              </p>
            )}
          </div>
          <Button size="sm" variant="ghost" onClick={onClose}>
            Close
          </Button>
        </div>

        <div className="space-y-4 p-4">
          {error && <LoadError error={error} onReload={reload} />}
          {loading && !data && (
            <p className="text-sm text-slate-400">Loading…</p>
          )}

          {data && (
            <>
              <div className="rounded-lg border border-slate-700/60 bg-slate-900/50 p-3 text-sm">
                {data.is_public ? (
                  <p className="text-emerald-300">Published</p>
                ) : data.consent ? (
                  <p className="text-slate-200">
                    The reader has offered this dialogue: it is in your{" "}
                    <Link
                      href="/admin/socrates-answers"
                      className="text-gold-400 hover:text-gold-300"
                    >
                      Socrates answers
                    </Link>{" "}
                    queue
                  </p>
                ) : data.publish_request_declined_at ? (
                  <p className="text-slate-300">
                    The reader said no to publishing
                  </p>
                ) : data.publish_requested_at ? (
                  <div className="flex flex-wrap items-center gap-3">
                    <p className="min-w-0 text-slate-200">
                      Asked to publish on{" "}
                      {fmtDayToronto(data.publish_requested_at)}: waiting for
                      the reader
                    </p>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busy}
                      onClick={() => ask(data.dialogue_id, false)}
                    >
                      Take the request back
                    </Button>
                  </div>
                ) : (
                  <div className="flex flex-wrap items-center gap-3">
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={busy}
                      onClick={() => ask(data.dialogue_id, true)}
                    >
                      Ask to publish
                    </Button>
                    <p className="min-w-0 flex-1 basis-56 text-xs text-slate-400">
                      The reader sees the request on this dialogue the next time
                      they open Ask Socrates. No email is sent. A yes puts it in
                      your queue.
                    </p>
                  </div>
                )}
                {askError && (
                  <p
                    role="alert"
                    className="mt-2 break-words text-sm text-red-400"
                  >
                    {askError}
                  </p>
                )}
              </div>

              {data.turns.length === 0 && (
                <p className="text-sm text-slate-400">
                  This dialogue holds no turns.
                </p>
              )}

              {data.turns.map((t) =>
                t.role === "user" ? (
                  <div
                    key={t.id}
                    id={`rq-turn-${t.id}`}
                    className="scroll-mt-24"
                  >
                    <p
                      className={`whitespace-pre-wrap break-words rounded-lg bg-gold-500/10 px-3 py-2 text-[15px] text-gold-100 ${
                        t.id === turnId ? "ring-1 ring-gold-400/60" : ""
                      }`}
                    >
                      <span className="mr-2 font-mono text-[10px] uppercase tracking-widest text-gold-500">
                        {MODE_LABELS[t.mode] ?? "Question"}
                      </span>
                      {t.content}
                    </p>
                    <div className="mt-1 flex flex-wrap items-center gap-x-3 text-xs text-slate-500">
                      <span>{whenToronto(t.created_at)}</span>
                      {t.content.trim() && (
                        <AskMyself question={t.content} look="text" />
                      )}
                    </div>
                  </div>
                ) : (
                  <div
                    key={t.id}
                    className="min-w-0 rounded-lg border border-slate-700 px-3 py-2"
                  >
                    <p className="mb-1 text-[11px] text-slate-500">
                      Socrates · {plural(citedCount(t.sources ?? []), "source")}
                      {t.partial ? " · cut off" : ""}
                      {t.negative ? " · found nothing" : ""}
                    </p>
                    {t.content.trim() ? (
                      <SocratesMarkdown
                        text={t.content}
                        glossaryLinks={false}
                        className="break-words"
                      />
                    ) : (
                      <p className="text-sm text-red-300">
                        This answer is empty.
                      </p>
                    )}
                    <p className="mt-2 break-words text-xs text-slate-500">
                      {runLine(t)}
                    </p>
                    {(t.tool_log ?? [])
                      .filter((entry) => entry.error)
                      .map((entry, i) => (
                        <p
                          key={i}
                          className="break-words text-xs text-amber-300/90"
                        >
                          {entry.tool || "tool"}: {entry.error}
                        </p>
                      ))}
                  </div>
                ),
              )}
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}

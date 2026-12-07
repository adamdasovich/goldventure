"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { socratesAPI } from "@/lib/api";
import { trackSocrates } from "@/lib/analytics";

/**
 * Under the latest answer when his tools could not find a company the
 * question named (the final event's `not_on_file`, backend
 * core/company_requests.py; 2026-12-07). The server has already recorded the
 * name for the editor; this says so and offers one email when the company is
 * added, with the question that asked for it ready to ask again.
 *
 * One button, for the first name. Several names are counted in the sentence
 * ("and 2 more"); the server keeps a name and its ticker missed in one
 * answer as one request, so the first name's email covers both.
 *
 * Mounted with the answer and gone with the next one. The names are not
 * stored with a saved dialogue, so a dialogue opened later shows none.
 */

interface Props {
  /** Where the conversation is (page, modal, dock), for analytics. */
  surface: string;
  /** The names the answer's tools could not find, in the order asked. */
  names: string[];
  /** The reader's question that produced the answer. */
  question: string;
}

export default function NotOnFileNotice({ surface, names, question }: Props) {
  const [status, setStatus] = useState<"idle" | "watching" | "on_file">("idle");
  // The name as the server keeps it, once it has answered.
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  const name = names[0];
  if (!name) return null;
  const more = names.length - 1;

  const watch = async () => {
    if (busy) return;
    setBusy(true);
    setFailed(false);
    try {
      const r = await socratesAPI.watchCompanyRequest(name, question);
      setLabel(r.label || name);
      if (r.watching) {
        setStatus("watching");
        // Never the company's name or the question.
        trackSocrates("notify_added", { surface });
      } else if (r.on_file) {
        setStatus("on_file");
      } else {
        setFailed(true);
      }
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  const cancel = async () => {
    if (busy) return;
    setBusy(true);
    setFailed(false);
    try {
      await socratesAPI.unwatchCompanyRequest(name);
      setStatus("idle");
      trackSocrates("notify_added_cancel", { surface });
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      data-testid="not-on-file"
      className="mt-2 rounded-lg border border-slate-700/70 bg-slate-800/40 px-3 py-2.5"
    >
      {status === "on_file" ? (
        <p className="break-words text-sm text-slate-200">
          {label || name} is on file now. Ask again.
        </p>
      ) : (
        <>
          <p className="break-words text-sm text-slate-200">
            {more > 0
              ? `${name} and ${more} more are not on file yet.`
              : `${name} is not on file yet.`}{" "}
            The editor has been told.
          </p>
          {status === "watching" ? (
            /* Stacked on a phone: beside the sentence, Cancel left it a
               column a few words wide in a 320px pop-up. */
            <div className="mt-1 flex flex-col sm:flex-row sm:items-center sm:gap-2">
              <p
                data-testid="not-on-file-watching"
                className="min-w-0 flex-1 break-words text-sm leading-snug text-gold-300"
              >
                You will get one email when {label || name} is added, with your
                question ready to ask.
              </p>
              <button
                type="button"
                disabled={busy}
                onClick={cancel}
                className="-ml-2 min-h-11 shrink-0 self-start px-2 text-sm text-slate-400 underline-offset-2 transition-colors hover:text-gold-300 hover:underline disabled:opacity-60 sm:ml-0 sm:self-auto lg:min-h-9"
              >
                Cancel
              </button>
            </div>
          ) : (
            <div className="mt-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={busy}
                onClick={watch}
                data-testid="not-on-file-watch"
              >
                Email me when it is added
              </Button>
            </div>
          )}
        </>
      )}
      {failed && (
        <p role="alert" className="mt-1 text-xs text-red-300">
          Could not save that. Try again.
        </p>
      )}
    </div>
  );
}

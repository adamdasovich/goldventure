"use client";

import React, { useState } from "react";
import { Button } from "@/components/ui/Button";
import {
  DISMISS_REASONS,
  fetchLine,
  fileName,
  formatDateOnly,
  heldPick,
  huntLine,
  offered,
  onFileLine,
  rowDoubt,
  splitVerdict,
  standing,
  type FlagGroup,
  type HuntCandidate,
  type ReportFlag,
} from "@/lib/reportFlags";

// Shortlist rows shown before "Show all": the hunt's first three, and Jev's
// pick wherever it stands.
const ROWS_SHOWN = 3;

export interface FlagCardProps {
  flag: ReportFlag;
  group: FlagGroup;
  /** What is in flight for this flag ("approve", "reject", a URL...), if anything. */
  busy?: string;
  /** The endpoint's refusal of the last action on this flag. */
  error?: string;
  /** Queue a shortlist entry as the report (process-report). */
  onUse: (candidate: HuntCandidate, place: number, total: number) => void;
  /** Approve the held pick: queued at once. */
  onApprove: () => void;
  /** Open the "Not this one" dialog for the held pick. */
  onReject: () => void;
  /** Open the "Submit a URL or PDF" form. */
  onOther: () => void;
  /** Dismiss with one of the fixed reasons. */
  onDismiss: (notes: string) => void;
  /** Open the dialog for a reason of one's own. */
  onDismissOther: () => void;
}

const BORDER: Record<FlagGroup, string> = {
  approve: "border-purple-500/40",
  suggested: "border-slate-700",
  unfound: "border-slate-700",
  none: "border-slate-700",
};

// The chip on a row whose address a job already holds, by what became of it.
const ON_FILE_CHIP: Record<"done" | "busy" | "dead", string> = {
  done: "bg-emerald-500/20 text-emerald-300",
  busy: "bg-blue-500/20 text-blue-300",
  dead: "bg-red-500/20 text-red-300",
};

function facts(c: HuntCandidate): string {
  const parts: string[] = [];
  if (c.size_mb) parts.push(`${c.size_mb.toFixed(1)} MB`);
  if (typeof c.score === "number") parts.push(`score ${c.score}`);
  if (c.jev_pick && typeof c.jev_confidence === "number")
    parts.push(`Jev confidence ${c.jev_confidence.toFixed(2)}`);
  if (c.jev_existing_job) parts.push(`on file as job #${c.jev_existing_job}`);
  return parts.join(" · ");
}

/**
 * One pending report flag: the release, what the hunt read in it, the
 * documents the hunt found, and every decision that can be made about it.
 */
export function FlagCard({
  flag,
  group,
  busy,
  error,
  onUse,
  onApprove,
  onReject,
  onOther,
  onDismiss,
  onDismissOther,
}: FlagCardProps) {
  const [showAll, setShowAll] = useState(false);
  const [dismissing, setDismissing] = useState(false);

  const held = heldPick(flag);
  const approved = flag.hunt_status === "approved";
  const list = offered(flag);
  // An approved flag whose shortlist lost the marked entry is held on its
  // report_url alone: that address is then the one row.
  const rows = held && !list.includes(held) ? [held, ...list] : list;
  const visible = showAll
    ? rows
    : rows.filter((c, i) => i < ROWS_SHOWN || c.jev_pick || c === held);
  const hidden = rows.length - visible.length;
  const line = huntLine(flag);
  // Whether this flag needs a person now, said in words (lib/reportFlags.ts).
  const stands = standing(flag);

  return (
    <article
      className={`bg-slate-800/50 border ${BORDER[group]} rounded-lg p-4 sm:p-5`}
      data-testid="report-flag"
      data-flag={flag.id}
    >
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div className="flex-1 min-w-0">
          <div className="flex items-baseline gap-3 flex-wrap mb-1">
            <h3 className="text-slate-100 font-semibold">
              {flag.company_name}
            </h3>
            <span className="text-xs text-slate-500">Flag #{flag.id}</span>
            {flag.news_date && (
              <span className="text-xs text-slate-500">
                {formatDateOnly(flag.news_date)}
              </span>
            )}
          </div>
          <a
            href={flag.news_url}
            target="_blank"
            rel="noopener noreferrer"
            className="block text-sm text-slate-300 hover:text-slate-100 break-words"
          >
            {flag.news_title}
          </a>
          {line.length > 0 && (
            <p className="text-xs text-slate-500 mt-1 break-words">
              {line.join(" · ")}
            </p>
          )}
          {flag.detected_keywords?.length > 0 && (
            <p className="text-xs text-slate-500 mt-0.5 break-words">
              Flagged for: {flag.detected_keywords.join(", ")}
            </p>
          )}
          <p
            className="text-sm mt-2 break-words"
            data-testid="flag-standing"
            data-kind={stands.kind}
          >
            <span
              className={`font-semibold ${
                stands.kind === "act" ? "text-amber-300" : "text-emerald-300"
              }`}
            >
              {stands.lead}
            </span>{" "}
            <span className="text-slate-300">{stands.text}</span>
          </p>
        </div>

        <div className="flex gap-2 flex-wrap justify-end">
          {dismissing ? (
            <>
              {DISMISS_REASONS.map((reason) => (
                <Button
                  key={reason.label}
                  variant="secondary"
                  size="sm"
                  disabled={!!busy}
                  onClick={() => {
                    setDismissing(false);
                    onDismiss(reason.notes);
                  }}
                >
                  {reason.label}
                </Button>
              ))}
              <Button
                variant="secondary"
                size="sm"
                disabled={!!busy}
                onClick={() => {
                  setDismissing(false);
                  onDismissOther();
                }}
              >
                Other…
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setDismissing(false)}
              >
                Keep
              </Button>
            </>
          ) : (
            <Button
              variant="ghost"
              size="sm"
              disabled={!!busy}
              onClick={() => setDismissing(true)}
            >
              {busy === "dismiss" ? "Dismissing..." : "Dismiss"}
            </Button>
          )}
        </div>
      </div>

      {rows.length > 0 && (
        <div className="bg-slate-900/50 border border-slate-700 rounded mt-3">
          <ul className="divide-y divide-slate-700/70">
            {visible.map((c) => {
              const isHeld = c === held;
              const verdict = c.jev_pick ? splitVerdict(c.jev_verdict) : null;
              const place = rows.indexOf(c) + 1;
              const name = fileName(c.url);
              // A row the hunt itself doubts (an earlier report, a release
              // or deck, a file too small or not named as a report): greyed
              // and labelled, so it does not read as a choice on a par with
              // the others. It can still be taken: the hunt reads a file's
              // name, folder and size, and can be wrong.
              const doubt = isHeld ? null : rowDoubt(c);
              const older = !!doubt;
              // The GPU worker would refuse this address: said on the row,
              // held pick or not, with what to do in its place.
              const noFetch = fetchLine(c);
              // A job already holds this address: the row says what "Use
              // this" will do there (close on the copy, or queue a failed
              // job again) before it is clicked.
              const onFile = isHeld ? null : onFileLine(c);
              return (
                <li
                  key={place}
                  className="flex items-start justify-between gap-3 flex-wrap p-3"
                  data-older={older ? "1" : undefined}
                  data-doubt={doubt?.key}
                >
                  <div
                    className={`flex-1 min-w-0 ${older ? "opacity-55" : ""}`}
                  >
                    <div className="flex items-center gap-2 flex-wrap">
                      {c.jev_pick && (
                        <span className="px-2 py-0.5 rounded text-xs bg-purple-500/20 text-purple-300">
                          Jev&apos;s pick
                        </span>
                      )}
                      {doubt && (
                        <span className="px-2 py-0.5 rounded text-xs bg-slate-700 text-slate-200">
                          {doubt.label}
                        </span>
                      )}
                      {isHeld && approved && (
                        <span className="px-2 py-0.5 rounded text-xs bg-emerald-500/20 text-emerald-300">
                          approved
                        </span>
                      )}
                      {onFile && (
                        <span
                          className={`px-2 py-0.5 rounded text-xs ${ON_FILE_CHIP[onFile.tone]}`}
                          data-testid="on-file"
                        >
                          {onFile.label}
                        </span>
                      )}
                      {noFetch && (
                        <span
                          className="px-2 py-0.5 rounded text-xs bg-amber-500/20 text-amber-300"
                          data-testid="no-fetch"
                        >
                          {noFetch.label}
                        </span>
                      )}
                      <a
                        href={c.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={`text-sm break-all ${
                          older
                            ? "text-slate-300 hover:text-slate-100"
                            : "text-gold-400 hover:text-gold-300"
                        }`}
                      >
                        {name}
                      </a>
                    </div>
                    {c.text && c.text !== name && (
                      <p className="text-xs text-slate-400 mt-0.5 break-words">
                        {c.text}
                      </p>
                    )}
                    {facts(c) && (
                      <p className="text-xs text-slate-500 mt-0.5">
                        {facts(c)}
                      </p>
                    )}
                    {onFile && (
                      <p className="text-xs text-slate-300 mt-0.5 break-words">
                        {onFile.text}
                      </p>
                    )}
                    {noFetch && (
                      <p className="text-xs text-amber-200 mt-0.5 break-words">
                        {noFetch.text}
                      </p>
                    )}
                    {isHeld && approved && c.approved_by && (
                      <p className="text-xs text-slate-400 mt-0.5">
                        Approved by {c.approved_by}
                        {c.approved_at
                          ? ` on ${new Date(c.approved_at).toLocaleString()}`
                          : ""}
                        ; the 04:00 ET hunt queues it.
                      </p>
                    )}
                    {isHeld && (c.jev_gates_passed?.length ?? 0) > 0 && (
                      <ul className="text-xs text-slate-400 mt-1 list-disc pl-5 space-y-0.5">
                        {c.jev_gates_passed!.map((gate) => (
                          <li key={gate} className="break-words">
                            {gate}
                          </li>
                        ))}
                      </ul>
                    )}
                    {!isHeld && verdict && verdict.kind && (
                      <p className="text-xs mt-0.5 break-words">
                        <span className="text-amber-300">{verdict.kind}</span>
                        {verdict.reason && (
                          <span className="text-slate-400">
                            {": "}
                            {verdict.reason}
                          </span>
                        )}
                      </p>
                    )}
                    {!isHeld && (c.score_reasons?.length ?? 0) > 0 && (
                      <p className="text-xs text-slate-500 mt-0.5 break-words">
                        {c.score_reasons!.slice(0, 4).join("; ")}
                      </p>
                    )}
                  </div>
                  <div className="flex gap-2 shrink-0">
                    {isHeld ? (
                      <>
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={!!busy}
                          onClick={onApprove}
                        >
                          {busy === "approve"
                            ? "Queueing..."
                            : approved
                              ? "Process now"
                              : "Approve"}
                        </Button>
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={!!busy}
                          onClick={onReject}
                        >
                          Not this one
                        </Button>
                      </>
                    ) : (
                      <Button
                        variant={older || noFetch ? "ghost" : "secondary"}
                        size="sm"
                        disabled={!!busy}
                        onClick={() => onUse(c, place, rows.length)}
                      >
                        {busy === c.url ? "Queueing..." : "Use this"}
                      </Button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
          {(hidden > 0 || showAll) && rows.length > ROWS_SHOWN && (
            <button
              type="button"
              onClick={() => setShowAll((s) => !s)}
              className="w-full text-left text-xs text-slate-400 hover:text-slate-200 px-3 py-2 min-h-11 lg:min-h-0 border-t border-slate-700/70"
            >
              {showAll ? "Show fewer" : `Show ${hidden} more`}
            </button>
          )}
        </div>
      )}

      <div className="flex items-center gap-x-4 gap-y-2 flex-wrap mt-3 text-sm">
        <Button variant="ghost" size="sm" disabled={!!busy} onClick={onOther}>
          Submit a URL or PDF…
        </Button>
        {flag.company_website && (
          <a
            href={flag.company_website}
            target="_blank"
            rel="noopener noreferrer"
            className="text-gold-400 hover:text-gold-300"
          >
            Company website &rarr;
          </a>
        )}
      </div>

      {flag.review_notes && (
        <details className="mt-2" open={group === "approve"}>
          {/* Padded below lg so the row is a 44px target on a phone. */}
          <summary className="text-xs text-slate-500 cursor-pointer py-3.5 lg:py-0">
            Notes on this flag
          </summary>
          <p className="text-xs text-slate-500 mt-1 break-words whitespace-pre-line">
            {flag.review_notes}
          </p>
        </details>
      )}

      {error && (
        <p className="text-sm text-red-400 mt-2 break-words" role="alert">
          {error}
        </p>
      )}
    </article>
  );
}

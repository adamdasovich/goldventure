"use client";

import React, { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { fmtDate, fmtDayToronto } from "@/lib/format";
import {
  EFFORT_WORDS,
  NEEDS_PATH,
  ORIGIN_TAG,
  decideNeed,
  reasonWords,
  type Need,
  type NeedsBoard,
  type Proposal,
} from "@/lib/readerQuestionsApi";
import {
  AskMyself,
  Chip,
  CopyButton,
  LoadError,
  Panel,
  ServedChip,
  plural,
} from "./shared";
import { useAdminGet } from "./useAdminGet";

const DECLINE_NOTE =
  "Declined needs come back only if the readers behind them double.";

/** "planned" / "done": what BACKLOG.md says of the need's line. */
function BacklogChip({ state }: { state: "" | "planned" | "done" }) {
  if (state === "planned") return <Chip tone="sky">planned</Chip>;
  if (state === "done") return <Chip tone="green">done</Chip>;
  return null;
}

function ProposalCard({
  proposal,
  busy,
  error,
  onDecide,
}: {
  proposal: Proposal;
  busy: boolean;
  error?: string;
  onDecide: (action: "decline" | "reopen") => void;
}) {
  const declined = proposal.status === "declined";
  return (
    <li className="rounded-lg border border-slate-700/60 bg-slate-800/40 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="min-w-0 break-words text-[15px] font-medium text-slate-100">
          {proposal.title}
        </h3>
        <Chip>effort: {EFFORT_WORDS[proposal.effort] ?? proposal.effort}</Chip>
        <BacklogChip state={proposal.backlog} />
        {declined && <Chip tone="amber">declined</Chip>}
      </div>
      <p className="mt-1 text-sm text-slate-300">
        {plural(proposal.questions, "question")} from{" "}
        {plural(proposal.readers, "reader")} did not get this
      </p>
      <p className="mt-1 break-words text-sm text-slate-400">
        Need: {proposal.need.phrase}
      </p>

      <dl className="mt-3 space-y-2 text-sm">
        <div>
          <dt className="text-xs uppercase tracking-wide text-slate-500">
            Today
          </dt>
          <dd className="whitespace-pre-wrap break-words text-slate-200">
            {proposal.what_exists}
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase tracking-wide text-slate-500">
            Change
          </dt>
          <dd className="whitespace-pre-wrap break-words text-slate-200">
            {proposal.smallest_change}
          </dd>
        </div>
      </dl>

      {proposal.on_backlog && (
        <p className="mt-3 break-words text-sm text-amber-300">
          Already on the backlog: {proposal.on_backlog}
        </p>
      )}

      <pre className="mt-3 whitespace-pre-wrap break-words rounded-lg border border-slate-700 bg-slate-900 p-3 font-mono text-xs text-slate-200">
        {proposal.backlog_line}
      </pre>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <CopyButton text={proposal.backlog_line} label="Copy backlog line" />
        <p className="min-w-0 flex-1 basis-56 text-xs text-slate-500">
          BACKLOG.md stays the only to-do list: paste this line there (or tell
          Claude &apos;add to backlog&apos;). Its need:{proposal.need.id} tag is
          how this page later knows the change shipped.
        </p>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-slate-700/60 pt-3">
        {declined ? (
          <Button
            size="sm"
            variant="ghost"
            disabled={busy}
            onClick={() => onDecide("reopen")}
          >
            {busy ? "Saving…" : "Reopen"}
          </Button>
        ) : (
          <Button
            size="sm"
            variant="ghost"
            disabled={busy}
            onClick={() => onDecide("decline")}
          >
            {busy ? "Saving…" : "Decline"}
          </Button>
        )}
        <p className="min-w-0 flex-1 basis-56 text-xs text-slate-500">
          {DECLINE_NOTE}
        </p>
      </div>
      {error && (
        <p role="alert" className="mt-2 break-words text-sm text-red-400">
          {error}
        </p>
      )}
    </li>
  );
}

function NeedRow({
  need,
  open,
  focused,
  busy,
  error,
  onToggle,
  onDecide,
  onRead,
}: {
  need: Need;
  open: boolean;
  /** The need the address names (`?need=`). */
  focused: boolean;
  busy: boolean;
  error?: string;
  onToggle: () => void;
  onDecide: (action: "decline" | "reopen") => void;
  onRead: (turnId: number) => void;
}) {
  const s = need.stats;
  const listId = `need-${need.id}-questions`;
  return (
    <li
      id={`need-${need.id}`}
      className={`scroll-mt-4 rounded-lg border bg-slate-800/40 ${
        focused ? "border-gold-500/60" : "border-slate-700/60"
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3 p-4">
        <div className="min-w-0 flex-1 basis-64">
          <h3 className="break-words text-[15px] font-medium text-slate-100">
            {need.phrase}
          </h3>
          <p className="mt-1 text-xs text-slate-400">
            {need.kind} · asked {s.questions} · readers {s.readers} · not served{" "}
            {s.unserved} from {s.unserved_readers}
          </p>
          {(need.status === "declined" || need.backlog) && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {need.status === "declined" && <Chip tone="amber">declined</Chip>}
              <BacklogChip state={need.backlog} />
            </div>
          )}
          {need.status === "declined" && need.note && (
            <p className="mt-1 break-words text-xs text-slate-500">
              {need.note}
            </p>
          )}
          {need.score && (
            <p className="mt-2 text-sm text-slate-300">
              Since it shipped: {need.score.since.served} of{" "}
              {need.score.since.asked} served. Before:{" "}
              {need.score.before.served} of {need.score.before.asked}.
            </p>
          )}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            aria-expanded={open}
            aria-controls={open ? listId : undefined}
            onClick={onToggle}
          >
            {open
              ? "Hide the questions"
              : `Show the questions (${need.examples.length})`}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={busy}
            title={need.status === "declined" ? undefined : DECLINE_NOTE}
            onClick={() =>
              onDecide(need.status === "declined" ? "reopen" : "decline")
            }
          >
            {busy
              ? "Saving…"
              : need.status === "declined"
                ? "Reopen"
                : "Decline"}
          </Button>
        </div>
      </div>
      {error && (
        <p role="alert" className="break-words px-4 pb-3 text-sm text-red-400">
          {error}
        </p>
      )}

      {open && (
        <ul
          id={listId}
          className="divide-y divide-slate-700/60 border-t border-slate-700/60 px-4"
        >
          {need.examples.length === 0 && (
            <li className="py-3 text-sm text-slate-400">
              No question is filed under this need.
            </li>
          )}
          {need.examples.map((ex) => {
            const reason = reasonWords(ex.served, ex.reason);
            return (
              <li key={ex.id} className="py-3">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500">
                  <span>Reader {ex.reader_id}</span>
                  <span>{fmtDayToronto(ex.asked_at)}</span>
                  {ex.origin !== "typed" && (
                    <Chip>{ORIGIN_TAG[ex.origin] ?? ex.origin}</Chip>
                  )}
                </div>
                <p className="mt-1 whitespace-pre-wrap break-words text-sm font-medium text-slate-100">
                  {ex.question}
                </p>
                <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-slate-300">
                  <span className="min-w-0 break-words">wanted: {ex.want}</span>
                  <ServedChip served={ex.served} />
                  {reason && (
                    <span className="text-xs text-slate-400">{reason}</span>
                  )}
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  {ex.turn_id !== null && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => {
                        if (ex.turn_id !== null) onRead(ex.turn_id);
                      }}
                    >
                      Read
                    </Button>
                  )}
                  {ex.question && <AskMyself question={ex.question} />}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </li>
  );
}

interface Props {
  /** The page's Reload button. */
  tick: number;
  /** `?need=<id>`: the need to scroll to and open. */
  focusNeed: number | null;
  onRead: (turnId: number) => void;
}

/**
 * Tab 4: what Reader Needs proposes. This week's proposals, each with the
 * line to paste into BACKLOG.md, and every need on file with the questions
 * behind it. Declining or reopening a need is the only write.
 */
export function IdeasTab({ tick, focusNeed, onRead }: Props) {
  const { data, error, loading, reload, replace } = useAdminGet<NeedsBoard>(
    NEEDS_PATH,
    tick,
  );
  const [open, setOpen] = useState<Set<number>>(
    () => new Set(focusNeed ? [focusNeed] : []),
  );
  const [busy, setBusy] = useState<number | null>(null);
  const [errors, setErrors] = useState<Record<number, string>>({});

  // A new need in the address is opened in the render that sees it.
  const [seenFocus, setSeenFocus] = useState(focusNeed);
  if (seenFocus !== focusNeed) {
    setSeenFocus(focusNeed);
    if (focusNeed && !open.has(focusNeed))
      setOpen(new Set(open).add(focusNeed));
  }

  // ...and scrolled to once the list it is in has arrived.
  const loaded = data !== null;
  useEffect(() => {
    if (!loaded || !focusNeed) return;
    document
      .getElementById(`need-${focusNeed}`)
      ?.scrollIntoView({ block: "start" });
  }, [loaded, focusNeed]);

  const toggle = (id: number) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const decide = async (needId: number, action: "decline" | "reopen") => {
    setBusy(needId);
    setErrors((errs) => {
      const next = { ...errs };
      delete next[needId];
      return next;
    });
    try {
      // The endpoint answers with the whole board.
      replace(await decideNeed(needId, { action }));
    } catch (err) {
      setErrors((errs) => ({
        ...errs,
        [needId]:
          err instanceof Error ? err.message : "That did not go through",
      }));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-6">
      {error && <LoadError error={error} onReload={reload} />}
      {loading && <p className="text-sm text-slate-400">Loading…</p>}

      {data && (
        <div className="space-y-6" aria-busy={loading}>
          <p className="max-w-3xl text-sm text-slate-400">
            Reader Needs reads each question (what the reader wanted, whether
            they got it), files it under a need, and each Monday proposes at
            most {data.max_proposals} changes for needs with unserved questions
            from {data.min_readers} or more readers. Cost in the last 30 days:
            US${data.cost_30_days_usd.toFixed(2)}.
          </p>

          <Panel
            title="This week's proposals"
            aside={
              data.week ? (
                <span className="text-xs text-slate-400">
                  Week of {fmtDate(data.week)}
                </span>
              ) : undefined
            }
          >
            {data.proposals.length === 0 ? (
              <p className="text-sm text-slate-400">Nothing proposed yet</p>
            ) : (
              <ul className="space-y-3">
                {data.proposals.map((p) => (
                  <ProposalCard
                    key={p.id}
                    proposal={p}
                    busy={busy === p.need.id}
                    error={errors[p.need.id]}
                    onDecide={(action) => decide(p.need.id, action)}
                  />
                ))}
              </ul>
            )}
          </Panel>

          <Panel
            title={`All needs (${data.needs.length})`}
            hint="Each need with how often it was asked, by how many readers, and how many of those questions were not served. Open one to read the questions behind it."
          >
            {data.needs.length === 0 ? (
              <p className="text-sm text-slate-400">
                No need is on file yet: Reader Needs has not read any question.
              </p>
            ) : (
              <ul className="space-y-3">
                {data.needs.map((n) => (
                  <NeedRow
                    key={n.id}
                    need={n}
                    open={open.has(n.id)}
                    focused={focusNeed === n.id}
                    busy={busy === n.id}
                    error={errors[n.id]}
                    onToggle={() => toggle(n.id)}
                    onDecide={(action) => decide(n.id, action)}
                    onRead={onRead}
                  />
                ))}
              </ul>
            )}
          </Panel>
        </div>
      )}
    </div>
  );
}

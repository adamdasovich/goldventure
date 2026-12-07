"use client";

import React, { useId, useMemo, useState } from "react";
import Link from "next/link";
import { Button, buttonClasses } from "@/components/ui/Button";
import CompanyPicker, {
  type PickableCompany,
} from "@/components/ui/CompanyPicker";
import StatTile from "@/components/ui/StatTile";
import { companyHref } from "@/lib/companyUrl";
import { fmtDayToronto } from "@/lib/format";
import {
  OUTCOME_TAGS,
  TAG_TITLES,
  decideCompanyRequest,
  gapsPath,
  windowWords,
  type CompanyRequestRow,
  type Gaps,
  type ReaderRef,
  type RequestDecision,
} from "@/lib/readerQuestionsApi";
import { useCompanyList } from "@/lib/useCompanyList";
import { QuestionRow } from "./QuestionRow";
import { CopyButton, LoadError, Panel, Segmented, plural } from "./shared";
import { useAdminGet } from "./useAdminGet";

/** The window both blocks of the tab are read over. */
export const GAPS_DAYS = "90";

type Bucket = "new" | "settled" | "declined";

const bucketOf = (r: CompanyRequestRow): Bucket =>
  r.status === "new" ? "new" : r.status === "declined" ? "declined" : "settled";

const EMPTY: Record<Bucket, string> = {
  new: "No name is waiting for a decision.",
  settled: "No request has been settled yet.",
  declined: "Nothing has been marked as not for us.",
};

// 16px on a phone, where iOS zooms into anything smaller.
const FIELD =
  "mt-1 block min-h-11 w-full rounded-lg border border-slate-600 bg-slate-900 px-3 text-base text-slate-100 placeholder-slate-600 focus:border-gold-500 focus:outline-none sm:min-h-9 sm:text-sm";

/** "Same as…": which company on file the name is. The list is every
 *  company (lib/useCompanyList.ts, fetched once a page load), with the
 *  request's own hint chosen to begin with. */
function SameAsForm({
  request,
  busy,
  onConfirm,
  onCancel,
}: {
  request: CompanyRequestRow;
  busy: boolean;
  onConfirm: (companyId: number) => void;
  onCancel: () => void;
}) {
  const { companies, loading, error } = useCompanyList();
  const hint = request.hint;
  const [picked, setPicked] = useState<number | null>(hint ? hint.id : null);

  // The hint is shown as chosen even if the public list leaves it out.
  const list = useMemo<PickableCompany[]>(() => {
    if (!hint || companies.some((c) => c.id === hint.id)) return companies;
    return [
      {
        id: hint.id,
        name: hint.name,
        ticker: hint.ticker ?? undefined,
        exchange: hint.exchange ?? undefined,
      },
      ...companies,
    ];
  }, [companies, hint]);

  return (
    <div className="mt-3 rounded-lg border border-slate-700/60 bg-slate-900/50 p-3">
      <CompanyPicker
        companies={list}
        value={picked}
        onChange={(c) => setPicked(c ? c.id : null)}
        label={`The company on file that "${request.label}" is`}
        emptyHint={loading ? "Loading the company list…" : (error ?? undefined)}
      />
      <p className="mt-2 text-xs text-slate-500">
        Every spelling of this request then resolves to that company, and anyone
        waiting is emailed once.
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button
          size="sm"
          disabled={busy || picked === null}
          onClick={() => {
            if (picked !== null) onConfirm(picked);
          }}
        >
          {busy ? "Saving…" : "It is this company"}
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

const BUCKET_WORDS: Record<Bucket, string> = {
  new: "Waiting",
  settled: "Settled",
  declined: "Not for us",
};

/** How another request reads in the merge list: its name and where it is. */
function requestOption(r: CompanyRequestRow): string {
  if (r.status === "new") return `${r.label} (waiting)`;
  if (r.status === "declined") return `${r.label} (not for us)`;
  return `${r.label} (settled${r.company ? ` as ${r.company.name}` : ""})`;
}

/** "Same request as…": the same company asked under a spelling no rule
 *  joins ("Barrick Gold", "American Barrick"). This request's spellings,
 *  look-ups and anyone waiting move to the one picked, which keeps its own
 *  status; this one is gone. */
function MergeForm({
  request,
  others,
  busy,
  onConfirm,
  onCancel,
}: {
  request: CompanyRequestRow;
  others: CompanyRequestRow[];
  busy: boolean;
  onConfirm: (intoId: number) => void;
  onCancel: () => void;
}) {
  const selectId = useId();
  const [picked, setPicked] = useState<number | null>(null);
  const target = others.find((r) => r.id === picked) ?? null;
  return (
    <div className="mt-3 rounded-lg border border-slate-700/60 bg-slate-900/50 p-3">
      <label htmlFor={selectId} className="block text-xs text-slate-400">
        {`The request "${request.label}" is the same company as`}
        <select
          id={selectId}
          value={picked ?? ""}
          onChange={(e) =>
            setPicked(e.target.value ? Number(e.target.value) : null)
          }
          className={FIELD}
        >
          <option value="">Pick a request…</option>
          {others.map((r) => (
            <option key={r.id} value={r.id}>
              {requestOption(r)}
            </option>
          ))}
        </select>
      </label>
      <p className="mt-2 text-xs text-slate-500">
        {target && target.status !== "new"
          ? target.status === "declined"
            ? "Its spellings, look-ups and anyone waiting move there, and it stays not for us."
            : "Its spellings, look-ups and anyone waiting move there; its spellings then resolve to that company and anyone waiting is emailed once."
          : "Its spellings, look-ups and anyone waiting move there, and this card goes."}
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button
          size="sm"
          disabled={busy || picked === null}
          onClick={() => {
            if (picked !== null) onConfirm(picked);
          }}
        >
          {busy ? "Saving…" : "It is the same company"}
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

/** "Not for us", with an optional line saying why. */
function DeclineForm({
  busy,
  onConfirm,
  onCancel,
}: {
  busy: boolean;
  onConfirm: (note: string) => void;
  onCancel: () => void;
}) {
  const noteId = useId();
  const [note, setNote] = useState("");
  return (
    <div className="mt-3 rounded-lg border border-slate-700/60 bg-slate-900/50 p-3">
      <label htmlFor={noteId} className="block text-xs text-slate-400">
        A line on why (optional)
        <input
          id={noteId}
          type="text"
          maxLength={300}
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="a major, not a junior miner, a private company"
          className={FIELD}
        />
      </label>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button
          size="sm"
          disabled={busy}
          onClick={() => onConfirm(note.trim())}
        >
          {busy ? "Saving…" : "Not for us"}
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function RequestCard({
  request,
  otherRequests,
  busy,
  error,
  onDecide,
}: {
  request: CompanyRequestRow;
  /** Every other request, for "Same request as…". */
  otherRequests: CompanyRequestRow[];
  busy: boolean;
  error?: string;
  /** Resolves true when the decision was saved. */
  onDecide: (body: RequestDecision) => Promise<boolean>;
}) {
  const [form, setForm] = useState<"" | "same" | "merge" | "decline">("");
  const others = request.spellings.filter((s) => s !== request.label);
  const hint = request.hint;

  return (
    <li className="rounded-lg border border-slate-700/60 bg-slate-800/40 p-4">
      <h3 className="break-words text-[15px] font-medium text-slate-100">
        {request.label}
      </h3>
      {others.length > 0 && (
        <p className="mt-0.5 break-words text-xs text-slate-500">
          also asked as: {others.join("; ")}
        </p>
      )}
      <p className="mt-1 text-xs text-slate-400">
        {plural(request.readers, "reader")} ·{" "}
        {plural(request.misses, "look-up")} · last asked{" "}
        {fmtDayToronto(request.last_asked_at)}
        {request.by_staff > 0
          ? ` · ${plural(request.by_staff, "look-up")} by you or staff`
          : ""}
      </p>
      {request.question && (
        <p className="mt-2 break-words text-sm text-slate-300">
          &ldquo;{request.question}&rdquo;
        </p>
      )}
      {request.watchers > 0 && (
        <p className="mt-2 text-sm text-gold-300">
          {request.watchers} waiting to be told
        </p>
      )}

      {request.status === "new" && hint && (
        <p className="mt-2 break-words text-sm text-sky-200">
          {request.hint_kind === "ticker_suffix" ? (
            <>
              On file as {hint.name}
              {hint.ticker ? ` (${hint.ticker})` : ""}
            </>
          ) : request.hint_kind === "resolves_now" ? (
            <>
              To confirm with Same as…: Socrates now finds this as {hint.name}
              {hint.ticker ? ` (${hint.ticker})` : ""}
            </>
          ) : (
            <>A hint only, the closest name on file: {hint.name}</>
          )}
        </p>
      )}

      {request.status === "new" ? (
        <>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Link
              href="/admin/companies"
              target="_blank"
              rel="noopener noreferrer"
              className={buttonClasses("secondary", "sm")}
            >
              Onboard
            </Link>
            <CopyButton text={request.label} label="Copy name" />
            <Button
              size="sm"
              variant="ghost"
              aria-expanded={form === "same"}
              disabled={busy}
              onClick={() => setForm(form === "same" ? "" : "same")}
            >
              Same as…
            </Button>
            {otherRequests.length > 0 && (
              <Button
                size="sm"
                variant="ghost"
                aria-expanded={form === "merge"}
                disabled={busy}
                onClick={() => setForm(form === "merge" ? "" : "merge")}
              >
                Same request as…
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              aria-expanded={form === "decline"}
              disabled={busy}
              onClick={() => setForm(form === "decline" ? "" : "decline")}
            >
              Not for us
            </Button>
          </div>
          <p className="mt-2 text-xs text-slate-500">
            {request.decided_at
              ? `You reopened this on ${fmtDayToronto(request.decided_at)}: it waits for you, and nothing settles it by itself.`
              : "Once the company is on file under this name, this request settles by itself and anyone waiting is emailed."}
          </p>
          {form === "same" && (
            <SameAsForm
              request={request}
              busy={busy}
              onCancel={() => setForm("")}
              onConfirm={async (companyId) => {
                if (await onDecide({ action: "alias", company_id: companyId }))
                  setForm("");
              }}
            />
          )}
          {form === "merge" && (
            <MergeForm
              request={request}
              others={otherRequests}
              busy={busy}
              onCancel={() => setForm("")}
              onConfirm={async (intoId) => {
                if (await onDecide({ action: "merge", into_id: intoId }))
                  setForm("");
              }}
            />
          )}
          {form === "decline" && (
            <DeclineForm
              busy={busy}
              onCancel={() => setForm("")}
              onConfirm={async (note) => {
                if (await onDecide({ action: "decline", note })) setForm("");
              }}
            />
          )}
        </>
      ) : (
        <>
          <p className="mt-2 break-words text-sm text-slate-300">
            {request.status === "declined" ? (
              <>Not for us{request.note ? `: ${request.note}` : ""}</>
            ) : request.company ? (
              <>
                {request.status === "alias" ? "Same as " : "On file now as "}
                <Link
                  href={companyHref(request.company)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-gold-400 hover:text-gold-300"
                >
                  {request.company.name}
                  {request.company.ticker ? ` (${request.company.ticker})` : ""}
                </Link>
                {request.note ? ` · ${request.note}` : ""}
              </>
            ) : (
              <>Settled{request.note ? `: ${request.note}` : ""}</>
            )}
            {request.decided_at
              ? ` · decided ${fmtDayToronto(request.decided_at)}`
              : ""}
          </p>
          <div className="mt-3">
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={() => onDecide({ action: "reopen" })}
            >
              {busy ? "Saving…" : "Reopen"}
            </Button>
          </div>
        </>
      )}

      {error && (
        <p role="alert" className="mt-2 break-words text-sm text-red-400">
          {error}
        </p>
      )}
    </li>
  );
}

/** What a decision did, said at the head of the block the card just left. */
function decided(row: CompanyRequestRow): string {
  if (row.status === "new")
    return `${row.label}: reopened. It is under Waiting again.`;
  if (row.status === "declined")
    return `${row.label}: marked as not for us. It is under Not for us.`;
  const name = row.company ? row.company.name : "a company on file";
  return `${row.label}: settled as ${name}. It is under Settled, and anyone waiting is emailed.`;
}

/** What a merge did: the card that went, and where its look-ups are now. */
function merged(sourceLabel: string, row: CompanyRequestRow): string {
  return `${sourceLabel} is now part of ${row.label} (under ${BUCKET_WORDS[bucketOf(row)]}): its spellings, look-ups and anyone waiting moved there.`;
}

interface Props {
  /** The page's Reload button. */
  tick: number;
  onRead: (turnId: number) => void;
  /** The Questions tab, on this reader. */
  onReader: (reader: ReaderRef) => void;
}

/**
 * Tab 3: where readers were left empty-handed. First the company names no
 * tool could resolve, each waiting for the owner to onboard it, say which
 * company on file it is, or decline it; then the questions that ended in a
 * dead end.
 */
export function GapsTab({ tick, onRead, onReader }: Props) {
  const { data, error, loading, reload, update } = useAdminGet<Gaps>(
    gapsPath(GAPS_DAYS),
    tick,
  );
  const [bucket, setBucket] = useState<Bucket>("new");
  const [busy, setBusy] = useState<number | null>(null);
  const [rowErrors, setRowErrors] = useState<Record<number, string>>({});
  const [notice, setNotice] = useState<string | null>(null);

  const decide = async (
    id: number,
    body: RequestDecision,
  ): Promise<boolean> => {
    setBusy(id);
    setNotice(null);
    setRowErrors((errs) => {
      const next = { ...errs };
      delete next[id];
      return next;
    });
    const sourceLabel =
      data?.requests.find((r) => r.id === id)?.label ?? "That request";
    try {
      const row = await decideCompanyRequest(id, body);
      const gone = row.merged_from;
      update((prev) => {
        const requests = prev.requests
          .filter((r) => r.id !== gone)
          .map((r) => (r.id === row.id ? row : r));
        return {
          ...prev,
          requests,
          requests_open: requests.filter((r) => r.status === "new").length,
        };
      });
      setNotice(gone !== undefined ? merged(sourceLabel, row) : decided(row));
      return true;
    } catch (err) {
      setRowErrors((errs) => ({
        ...errs,
        [id]: err instanceof Error ? err.message : "That did not go through",
      }));
      return false;
    } finally {
      setBusy(null);
    }
  };

  const requests = data ? data.requests : [];
  const counts: Record<Bucket, number> = { new: 0, settled: 0, declined: 0 };
  for (const r of requests) counts[bucketOf(r)] += 1;
  const shown = requests.filter((r) => bucketOf(r) === bucket);
  const span = data ? windowWords(data.days) : windowWords(GAPS_DAYS);

  return (
    <div className="space-y-6">
      {error && <LoadError error={error} onReload={reload} />}
      {loading && <p className="text-sm text-slate-400">Loading…</p>}

      {data && (
        <div className="space-y-6" aria-busy={loading}>
          <Panel
            title={
              <>
                Asked for, not on file{" "}
                <span className="ml-1 rounded-full border border-gold-500/50 px-2 py-0.5 align-middle text-xs font-normal text-gold-300">
                  {data.requests_open}
                  <span className="sr-only"> waiting</span>
                </span>
              </>
            }
            hint="Company names a reader put to Socrates that no tool could find. A name and a ticker missed in the same answer are one request."
          >
            <Segmented<Bucket>
              label="Requests"
              value={bucket}
              onChange={setBucket}
              options={[
                { value: "new", label: `Waiting (${counts.new})` },
                { value: "settled", label: `Settled (${counts.settled})` },
                {
                  value: "declined",
                  label: `Not for us (${counts.declined})`,
                },
              ]}
            />
            {notice && (
              <p
                role="status"
                className="mt-3 break-words text-sm text-emerald-400"
              >
                {notice}
              </p>
            )}
            {shown.length === 0 ? (
              <p className="mt-3 text-sm text-slate-400">{EMPTY[bucket]}</p>
            ) : (
              <ul className="mt-3 space-y-3">
                {shown.map((r) => (
                  <RequestCard
                    key={r.id}
                    request={r}
                    otherRequests={requests.filter((o) => o.id !== r.id)}
                    busy={busy === r.id}
                    error={rowErrors[r.id]}
                    onDecide={(body) => decide(r.id, body)}
                  />
                ))}
              </ul>
            )}
          </Panel>

          <Panel
            title="Where readers were left empty-handed"
            hint={`Of ${plural(data.questions, "question")}, ${span}: how many ended each way. One question can count under several.`}
          >
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              {OUTCOME_TAGS.filter(
                (t) => t !== "not_saved" || (data.tags[t] ?? 0) > 0,
              ).map((t) => (
                <StatTile
                  key={t}
                  variant="compact"
                  label={TAG_TITLES[t]}
                  value={data.tags[t] ?? 0}
                />
              ))}
            </div>
            <p className="mt-3 text-sm text-slate-300">
              {data.one_question_dialogues} of{" "}
              {plural(data.dialogues, "dialogue")} were a single question
            </p>

            {data.dead_ends.length === 0 ? (
              <p className="mt-3 text-sm text-slate-400">
                No question in this window ended in a dead end.
              </p>
            ) : (
              <>
                <p className="mt-4 text-xs text-slate-500">
                  The questions that found nothing, were cut off, named a
                  company not on file or had to be asked twice, newest first
                  {data.dead_ends.length >= 100 ? " (the newest 100)" : ""}.
                </p>
                <ul className="mt-2 space-y-3">
                  {data.dead_ends.map((row, i) => (
                    <QuestionRow
                      key={
                        row.turn_id !== null
                          ? `t-${row.turn_id}`
                          : `u-${row.asked_at}-${i}`
                      }
                      row={row}
                      onRead={onRead}
                      onReader={onReader}
                    />
                  ))}
                </ul>
              </>
            )}
          </Panel>
        </div>
      )}
    </div>
  );
}

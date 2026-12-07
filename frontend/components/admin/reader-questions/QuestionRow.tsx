"use client";

import React from "react";
import Link from "next/link";
import { Button } from "@/components/ui/Button";
import { companyHref } from "@/lib/companyUrl";
import {
  ORIGIN_TAG,
  pageHref,
  reasonWords,
  tagIsAmber,
  tagWords,
  whenToronto,
  type QuestionRow as Row,
  type ReaderRef,
} from "@/lib/readerQuestionsApi";
import { AskMyself, Chip, ServedChip, TEXT_ACTION } from "./shared";

interface Props {
  row: Row;
  /** Opens the dialogue the question is in. */
  onRead: (turnId: number) => void;
  /** Lists only this reader's questions. */
  onReader: (reader: ReaderRef) => void;
}

/**
 * One reader question, as the Questions tab and the Gaps tab's dead ends
 * list it: when, who (by number), the words in full, the companies it
 * names, what happened to it, and what Reader Needs made of it.
 */
export function QuestionRow({ row, onRead, onReader }: Props) {
  const reading = row.case;
  const reason = reading ? reasonWords(reading.served, reading.reason) : "";
  // A stored question with no answer after it would otherwise carry no tag
  // at all and read as one that went well.
  const unanswered = row.turn_id !== null && !row.answered;

  return (
    <li className="rounded-lg border border-slate-700/60 bg-slate-800/40 p-4">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500">
        <span>{whenToronto(row.asked_at)}</span>
        <button
          type="button"
          onClick={() => onReader(row.reader)}
          title="Show only this reader's questions"
          className={`${TEXT_ACTION} cursor-pointer break-words text-slate-300 underline decoration-slate-600 underline-offset-2 hover:text-gold-300`}
        >
          {row.reader.label}
        </button>
        {row.origin !== "typed" && (
          <Chip>{ORIGIN_TAG[row.origin] ?? row.origin}</Chip>
        )}
        {row.first_question && <Chip tone="gold">first question</Chip>}
      </div>

      <p className="mt-1.5 whitespace-pre-wrap break-words text-[15px] font-medium text-slate-100">
        {row.question || "(no question stored)"}
      </p>

      {(row.companies.length > 0 || row.tags.length > 0 || unanswered) && (
        <ul className="mt-2 flex flex-wrap items-center gap-1.5">
          {row.companies.map((c) => (
            <li key={`c-${c.id}`} className="max-w-full">
              <Link
                href={companyHref(c)}
                target="_blank"
                rel="noopener noreferrer"
                className={`${TEXT_ACTION} max-w-full`}
              >
                <span className="max-w-full break-words rounded-xl border border-slate-600 px-2 py-0.5 text-[11px] text-slate-200 hover:border-gold-500/60 hover:text-gold-200">
                  {c.name}
                  {c.ticker ? ` (${c.ticker})` : ""}
                </span>
              </Link>
            </li>
          ))}
          {unanswered && (
            <li className="max-w-full">
              <Chip tone="amber">no answer stored</Chip>
            </li>
          )}
          {row.tags.map((tag) => (
            <li key={tag} className="max-w-full">
              <Chip tone={tagIsAmber(tag) ? "amber" : "neutral"}>
                {tagWords(tag, row)}
              </Chip>
            </li>
          ))}
        </ul>
      )}

      {reading && (
        <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-slate-300">
          <span className="min-w-0 break-words">Wanted: {reading.want}</span>
          <ServedChip served={reading.served} />
          {reason && <span className="text-xs text-slate-400">{reason}</span>}
          {reading.need && (
            <Link
              href={pageHref("ideas", reading.need.id)}
              replace
              scroll={false}
              className={`${TEXT_ACTION} min-w-0 break-words text-xs text-gold-400 hover:text-gold-300`}
            >
              need: {reading.need.phrase}
            </Link>
          )}
        </div>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {row.turn_id !== null && (
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              if (row.turn_id !== null) onRead(row.turn_id);
            }}
          >
            Read
          </Button>
        )}
        {row.question && <AskMyself question={row.question} />}
      </div>
    </li>
  );
}

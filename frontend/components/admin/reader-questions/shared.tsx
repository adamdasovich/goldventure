"use client";

/**
 * The small pieces every tab of /admin/socrates-questions draws with:
 * chips, the "Ask it myself" link, a segmented toggle, the per-tab error
 * with its Reload, a copy button, and the block of questions more than one
 * reader asked.
 */

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Button, buttonClasses } from "@/components/ui/Button";
import {
  ASK_TITLE,
  ORIGIN_TAG,
  SERVED_WORDS,
  askHref,
  type QuestionGroup,
  type Served,
} from "@/lib/readerQuestionsApi";

export const plural = (n: number, word: string, many = `${word}s`) =>
  `${n} ${n === 1 ? word : many}`;

/** A link or bare button in a line of text: 44px tall below 640px. */
export const TEXT_ACTION =
  "inline-flex min-h-11 items-center text-left sm:min-h-0";

export type ChipTone = "neutral" | "amber" | "red" | "green" | "gold" | "sky";

const CHIP_TONES: Record<ChipTone, string> = {
  neutral: "border-slate-600 text-slate-400",
  amber: "border-amber-500/40 bg-amber-500/10 text-amber-200",
  red: "border-red-500/50 bg-red-500/10 text-red-300",
  green: "border-emerald-500/40 bg-emerald-500/10 text-emerald-200",
  gold: "border-gold-500/50 text-gold-300",
  sky: "border-sky-500/40 bg-sky-500/10 text-sky-200",
};

export function Chip({
  tone = "neutral",
  children,
}: {
  tone?: ChipTone;
  children: React.ReactNode;
}) {
  return (
    <span
      className={`inline-block max-w-full break-words rounded-xl border px-2 py-0.5 text-[11px] ${CHIP_TONES[tone]}`}
    >
      {children}
    </span>
  );
}

const SERVED_TONES: Record<Served, ChipTone> = {
  yes: "green",
  partly: "amber",
  no: "red",
};

/** Whether the reader got what they wanted, by Reader Needs' reading. */
export function ServedChip({ served }: { served: Served }) {
  return (
    <Chip tone={SERVED_TONES[served] ?? "neutral"}>
      {SERVED_WORDS[served] ?? served}
    </Chip>
  );
}

/**
 * Ask Socrates in a new tab with the question typed in. That page never
 * sends a question from its address, so the link costs nothing by itself.
 */
export function AskMyself({
  question,
  look = "button",
}: {
  question: string;
  look?: "button" | "text";
}) {
  return (
    <Link
      href={askHref(question)}
      target="_blank"
      rel="noopener noreferrer"
      title={ASK_TITLE}
      className={
        look === "button"
          ? buttonClasses("ghost", "sm", "whitespace-nowrap")
          : `${TEXT_ACTION} whitespace-nowrap text-sm text-gold-400 hover:text-gold-300`
      }
    >
      Ask it myself
    </Link>
  );
}

/** One choice of a few, as a row of buttons. */
export function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (next: T) => void;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className="inline-flex max-w-full flex-wrap gap-1 rounded-lg border border-slate-700/60 bg-slate-900/40 p-1"
    >
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={`min-h-11 cursor-pointer rounded-md px-3 text-sm transition-colors sm:min-h-8 ${
            value === o.value
              ? "bg-gold-500/15 text-gold-200"
              : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** A tab's own failure, with its own Reload: the other tabs are untouched. */
export function LoadError({
  error,
  onReload,
}: {
  error: string;
  onReload: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <p role="alert" className="min-w-0 break-words text-sm text-red-400">
        Could not load this: {error}
      </p>
      <Button size="sm" variant="secondary" onClick={onReload}>
        Reload
      </Button>
    </div>
  );
}

/** A titled card, as /admin/socrates-quality draws its sections. */
export function Panel({
  title,
  aside,
  hint,
  children,
}: {
  title: React.ReactNode;
  aside?: React.ReactNode;
  hint?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="min-w-0 rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">{title}</h2>
        {aside}
      </div>
      {hint && <p className="mb-3 text-xs text-slate-400">{hint}</p>}
      {children}
    </section>
  );
}

/**
 * Copies `text` and says so for two seconds. Where the browser refuses the
 * clipboard, it says that instead: the text is on screen to select.
 */
export function CopyButton({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  const copy = async () => {
    let next: "copied" | "failed" = "copied";
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      next = "failed";
    }
    setState(next);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), 2000);
  };

  return (
    <Button size="sm" variant="ghost" onClick={copy}>
      <span aria-live="polite">
        {state === "copied"
          ? "Copied"
          : state === "failed"
            ? "Could not copy: select the text"
            : label}
      </span>
    </Button>
  );
}

/** "Asked by more than one reader": the same words from two readers or more. */
export function SameQuestions({ groups }: { groups: QuestionGroup[] }) {
  if (groups.length === 0) return null;
  return (
    <Panel title="Asked by more than one reader">
      <ul className="divide-y divide-slate-700/60">
        {groups.map((g) => (
          <li
            key={`${g.question}-${g.last_asked_at}`}
            className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-2"
          >
            <div className="min-w-0 flex-1 basis-56">
              <p className="break-words text-sm text-slate-100">{g.question}</p>
              <p className="text-xs text-slate-500">
                {plural(g.readers, "reader")} · {plural(g.times, "time")}
                {g.origin !== "typed"
                  ? ` · ${ORIGIN_TAG[g.origin] ?? g.origin}`
                  : ""}
              </p>
            </div>
            <AskMyself question={g.question} look="text" />
          </li>
        ))}
      </ul>
    </Panel>
  );
}

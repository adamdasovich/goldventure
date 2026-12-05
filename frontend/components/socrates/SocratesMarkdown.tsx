import React from "react";
import Link from "next/link";
import type { SocratesGlossaryRow } from "@/lib/api";
import { isInternalHref } from "@/lib/internalHref";
import {
  hasMarkers,
  splitMarkers,
  stripMarkers,
  withMarkers,
  type SocratesReceipt,
} from "@/lib/receipts";

/**
 * Markdown for Socrates' answers, rendered without a dependency.
 *
 * The answers used to render as `whitespace-pre-wrap` text, so a table
 * arrived as pipes and a guide link as a bare URL. This covers what the
 * persona is told it may use (bold, italics, inline code, links, bullet and
 * numbered lists, tables, the odd heading or quote) and nothing else: no raw
 * HTML, no images, no scripts. Links are rendered through next/link when
 * internal and as new-tab anchors otherwise.
 *
 * Glossary pass: when `glossary` is given, the first occurrence of each
 * known term in the text gets a dotted underline with the definition as its
 * title and a link to the glossary. Capped so a long answer is not a rash
 * of underlines.
 *
 * Receipts: when `receipts` and `onReceipt` are given, each receipt's
 * numbered marker is set into the text at its offset (lib/receipts.ts) and
 * drawn as a small button that opens it. Without a handler (the public
 * page, which is rendered on the server) no marker is drawn.
 */

interface Props {
  text: string;
  glossary?: SocratesGlossaryRow[];
  className?: string;
  /** Links to the glossary when a term matches; off for the public page. */
  glossaryLinks?: boolean;
  /** The answer's receipts, and what a tap on a marker does. */
  receipts?: SocratesReceipt[];
  onReceipt?: (n: number) => void;
}

const MAX_GLOSSARY_HITS = 10;

interface GlossaryIndex {
  regex: RegExp;
  byKey: Map<string, SocratesGlossaryRow>;
}

const glossaryIndexCache = new WeakMap<SocratesGlossaryRow[], GlossaryIndex>();

function glossaryIndex(rows: SocratesGlossaryRow[]): GlossaryIndex | null {
  const cached = glossaryIndexCache.get(rows);
  if (cached) return cached;
  const usable = rows
    // Three letters in, so NPV, PEA and IRR (the acronyms the persona is
    // told to explain) get their definitions; the server ships from 3 too.
    .filter((r) => r.term.length >= 3 && r.term.length <= 40)
    .sort((a, b) => b.term.length - a.term.length)
    .slice(0, 600);
  if (!usable.length) return null;
  const byKey = new Map<string, SocratesGlossaryRow>();
  for (const r of usable) byKey.set(r.term.toLowerCase(), r);
  const escaped = usable.map((r) =>
    r.term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"),
  );
  // No lookbehind: Safari before 16.4 cannot parse it and the whole chunk
  // would fail to load. The preceding character is captured instead and
  // written back out as text.
  const regex = new RegExp(`(^|[^\\w-])(${escaped.join("|")})(?![\\w-])`, "gi");
  const index = { regex, byKey };
  glossaryIndexCache.set(rows, index);
  return index;
}

/* ---------- inline ---------- */

type InlineCtx = {
  glossary: GlossaryIndex | null;
  seen: Set<string>;
  hits: { n: number };
  glossaryLinks: boolean;
  keyBase: string;
  onReceipt?: (n: number) => void;
};

/** A receipt's marker: its number, raised, the size of a line of text. */
function ReceiptMark({
  n,
  onOpen,
}: {
  n: number;
  onOpen: (n: number) => void;
}) {
  return (
    <button
      type="button"
      data-testid="receipt-mark"
      onClick={() => onOpen(n)}
      aria-label={`Receipt ${n}: where this comes from`}
      title="Show me the receipts"
      className="relative -top-0.5 mx-0.5 inline-flex h-6 min-w-6 items-center justify-center rounded-full border border-gold-500/40 bg-gold-500/10 px-1 align-baseline font-mono text-[11px] font-semibold leading-none text-gold-300 transition-colors hover:bg-gold-500/25 focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-500/60"
    >
      {n}
    </button>
  );
}

/* No lookbehind (Safari < 16.4). Underscore italics capture the character
   before them (group 2) and the span itself (group 3); the prefix is
   written back as text. */
const INLINE_RE =
  /(\*\*[^*\n]+\*\*|`[^`]+`|\[[^\]]+\]\((?:https?:\/\/|\/(?!\/))[^)\s]+\)|\*(?!\*)[^*\n]+\*|(^|[\s(\[])(_[^_\n]+_)(?=[\s).,;:!?\]]|$))/g;

function renderText(text: string, ctx: InlineCtx): React.ReactNode[] {
  if (!hasMarkers(text)) return renderGloss(text, ctx);
  const out: React.ReactNode[] = [];
  splitMarkers(text).forEach((part, i) => {
    if (typeof part === "string") {
      out.push(...renderGloss(part, ctx));
    } else if (ctx.onReceipt) {
      out.push(
        <ReceiptMark
          key={`${ctx.keyBase}r${part}-${i}`}
          n={part}
          onOpen={ctx.onReceipt}
        />,
      );
    }
  });
  return out;
}

function renderGloss(text: string, ctx: InlineCtx): React.ReactNode[] {
  if (!ctx.glossary || ctx.hits.n >= MAX_GLOSSARY_HITS) return [text];
  const out: React.ReactNode[] = [];
  let last = 0;
  let k = 0;
  // The compiled regex is shared (glossaryIndex caches it); calls never
  // nest, so resetting lastIndex is enough.
  const re = ctx.glossary.regex;
  re.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    const term = m[2];
    const key = term.toLowerCase();
    const row = ctx.glossary.byKey.get(key);
    if (!row || ctx.seen.has(key)) continue;
    if (ctx.hits.n >= MAX_GLOSSARY_HITS) break;
    ctx.seen.add(key);
    ctx.hits.n += 1;
    out.push(text.slice(last, m.index) + m[1]);
    const cls =
      "underline decoration-dotted decoration-gold-500/70 underline-offset-4 cursor-help";
    out.push(
      ctx.glossaryLinks ? (
        <Link
          key={`${ctx.keyBase}g${k++}`}
          href={row.url || "/glossary"}
          title={row.definition}
          className={`${cls} hover:text-gold-300`}
        >
          {term}
        </Link>
      ) : (
        <abbr
          key={`${ctx.keyBase}g${k++}`}
          title={row.definition}
          className={`${cls} no-underline`}
          style={{ textDecoration: "underline dotted" }}
        >
          {term}
        </abbr>
      ),
    );
    last = m.index + m[0].length;
  }
  out.push(text.slice(last));
  return out;
}

function renderInline(text: string, ctx: InlineCtx): React.ReactNode[] {
  const parts: React.ReactNode[] = [];
  let last = 0;
  let k = 0;
  let m: RegExpExecArray | null;
  const re = new RegExp(INLINE_RE.source, "g");
  while ((m = re.exec(text)) !== null) {
    if (m.index > last)
      parts.push(...renderText(text.slice(last, m.index), ctx));
    let tok = m[0];
    if (m[3] !== undefined) {
      // Underscore italics: the captured prefix is plain text.
      if (m[2]) parts.push(...renderText(m[2], ctx));
      tok = m[3];
    }
    const key = `${ctx.keyBase}i${k++}`;
    if (tok.startsWith("**")) {
      parts.push(
        <strong key={key} className="font-semibold text-slate-100">
          {renderText(tok.slice(2, -2), ctx)}
        </strong>,
      );
    } else if (tok.startsWith("`")) {
      parts.push(
        <code
          key={key}
          className="rounded bg-slate-800 px-1 py-0.5 font-mono text-[0.85em] text-gold-200"
        >
          {stripMarkers(tok.slice(1, -1))}
        </code>,
      );
    } else if (tok.startsWith("[")) {
      const close = tok.indexOf("](");
      const label = stripMarkers(tok.slice(1, close));
      const href = stripMarkers(tok.slice(close + 2, -1));
      const internal = isInternalHref(href);
      parts.push(
        internal ? (
          <Link
            key={key}
            href={href}
            className="text-gold-400 underline underline-offset-2 hover:text-gold-300"
          >
            {label}
          </Link>
        ) : (
          <a
            key={key}
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-gold-400 underline underline-offset-2 hover:text-gold-300"
          >
            {label}
          </a>
        ),
      );
    } else {
      parts.push(
        <em key={key} className="italic">
          {renderText(tok.slice(1, -1), ctx)}
        </em>,
      );
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push(...renderText(text.slice(last), ctx));
  return parts;
}

/* ---------- blocks ---------- */

type Block =
  | { t: "p"; lines: string[] }
  | { t: "h"; level: number; text: string }
  | { t: "ul"; items: string[] }
  | { t: "ol"; items: string[]; start: number }
  | { t: "quote"; lines: string[] }
  | { t: "code"; lines: string[] }
  | { t: "table"; head: string[]; rows: string[][] }
  | { t: "hr" };

const isTableRow = (l: string) => /^\s*\|.*\|\s*$/.test(l);
const isTableSep = (l: string) =>
  /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
const splitRow = (l: string) =>
  l
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());

function parseBlocks(src: string): Block[] {
  const lines = src.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }
    if (line.trim().startsWith("```")) {
      const buf: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```"))
        buf.push(lines[i++]);
      i++;
      blocks.push({ t: "code", lines: buf });
      continue;
    }
    const h = /^\s{0,3}(#{1,4})\s+(.+?)\s*#*\s*$/.exec(line);
    if (h) {
      blocks.push({ t: "h", level: h[1].length, text: h[2] });
      i++;
      continue;
    }
    if (
      /^\s{0,3}(?:-\s*-\s*-[-\s]*|\*\s*\*\s*\*[*\s]*|_\s*_\s*_[_\s]*)$/.test(
        line,
      )
    ) {
      blocks.push({ t: "hr" });
      i++;
      continue;
    }
    if (isTableRow(line) && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const head = splitRow(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && isTableRow(lines[i]))
        rows.push(splitRow(lines[i++]));
      blocks.push({ t: "table", head, rows });
      continue;
    }
    if (/^\s*[-*•]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
        let item = lines[i].replace(/^\s*[-*•]\s+/, "");
        i++;
        // Continuation lines (indented, not a new bullet) join the item.
        while (
          i < lines.length &&
          /^\s{2,}\S/.test(lines[i]) &&
          !/^\s*[-*•]\s+/.test(lines[i])
        ) {
          item += " " + lines[i].trim();
          i++;
        }
        items.push(item);
      }
      blocks.push({ t: "ul", items });
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      // The number the list opens with: an answer that puts a blank line
      // between its items is one list per item, and each read "1." until
      // 2026-12-05 (a thesis answer's three facts showed 1, 1, 1).
      const start = parseInt(/^\s*(\d+)/.exec(line)?.[1] ?? "1", 10);
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        let item = lines[i].replace(/^\s*\d+[.)]\s+/, "");
        i++;
        while (
          i < lines.length &&
          /^\s{2,}\S/.test(lines[i]) &&
          !/^\s*\d+[.)]\s+/.test(lines[i])
        ) {
          item += " " + lines[i].trim();
          i++;
        }
        items.push(item);
      }
      blocks.push({ t: "ol", items, start });
      continue;
    }
    if (/^\s*>\s?/.test(line)) {
      const buf: string[] = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i]))
        buf.push(lines[i++].replace(/^\s*>\s?/, ""));
      blocks.push({ t: "quote", lines: buf });
      continue;
    }
    const buf: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^\s*[-*•]\s+/.test(lines[i]) &&
      !/^\s*\d+[.)]\s+/.test(lines[i]) &&
      !/^\s{0,3}#{1,4}\s/.test(lines[i]) &&
      !lines[i].trim().startsWith("```") &&
      !(
        isTableRow(lines[i]) &&
        i + 1 < lines.length &&
        isTableSep(lines[i + 1])
      )
    ) {
      buf.push(lines[i++]);
    }
    blocks.push({ t: "p", lines: buf });
  }
  return blocks;
}

export default function SocratesMarkdown({
  text,
  glossary,
  className = "",
  glossaryLinks = true,
  receipts,
  onReceipt,
}: Props) {
  const ctx: InlineCtx = {
    glossary: glossary && glossary.length ? glossaryIndex(glossary) : null,
    seen: new Set(),
    hits: { n: 0 },
    glossaryLinks,
    keyBase: "",
    onReceipt,
  };
  const blocks = parseBlocks(
    onReceipt ? withMarkers(text || "", receipts) : text || "",
  );
  return (
    <div
      className={`space-y-3 text-[15px] leading-relaxed text-slate-200 ${className}`}
    >
      {blocks.map((b, idx) => {
        ctx.keyBase = `b${idx}`;
        switch (b.t) {
          case "h": {
            const Tag = (b.level <= 2 ? "h3" : "h4") as "h3" | "h4";
            return (
              <Tag
                key={idx}
                className={
                  b.level <= 2
                    ? "font-display text-base font-semibold text-gold-400"
                    : "text-sm font-semibold uppercase tracking-wide text-slate-400"
                }
              >
                {renderInline(b.text, ctx)}
              </Tag>
            );
          }
          case "ul":
            return (
              <ul
                key={idx}
                className="list-disc space-y-1 pl-5 marker:text-gold-500/70"
              >
                {b.items.map((it, j) => (
                  <li key={j}>
                    {renderInline(it, { ...ctx, keyBase: `b${idx}l${j}` })}
                  </li>
                ))}
              </ul>
            );
          case "ol":
            return (
              <ol
                key={idx}
                start={b.start !== 1 ? b.start : undefined}
                className="list-decimal space-y-1 pl-5 marker:text-gold-500/70"
              >
                {b.items.map((it, j) => (
                  <li key={j}>
                    {renderInline(it, { ...ctx, keyBase: `b${idx}l${j}` })}
                  </li>
                ))}
              </ol>
            );
          case "quote":
            return (
              <blockquote
                key={idx}
                className="border-l-2 border-gold-500/40 pl-3 text-slate-300 italic"
              >
                {renderInline(b.lines.join(" "), ctx)}
              </blockquote>
            );
          case "code":
            return (
              <pre
                key={idx}
                className="overflow-x-auto rounded-lg bg-slate-800/80 p-3 font-mono text-[13px] text-slate-200"
              >
                {stripMarkers(b.lines.join("\n"))}
              </pre>
            );
          case "hr":
            return <hr key={idx} className="border-slate-700/60" />;
          case "table":
            return (
              <div key={idx} className="-mx-1 overflow-x-auto">
                <table className="min-w-full text-left text-sm">
                  <thead>
                    <tr className="border-b border-slate-700">
                      {b.head.map((h, j) => (
                        <th
                          key={j}
                          className="whitespace-nowrap px-2 py-1.5 text-xs font-semibold uppercase tracking-wide text-slate-400"
                        >
                          {renderInline(h, { ...ctx, keyBase: `b${idx}h${j}` })}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {b.rows.map((r, ri) => (
                      <tr
                        key={ri}
                        className="border-b border-slate-800/80 last:border-0"
                      >
                        {r.map((c, ci) => (
                          <td key={ci} className="px-2 py-1.5 align-top">
                            {renderInline(c, {
                              ...ctx,
                              keyBase: `b${idx}r${ri}c${ci}`,
                            })}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          default:
            return (
              <p key={idx}>
                {b.lines.map((l, j) => (
                  <React.Fragment key={j}>
                    {j > 0 && <br />}
                    {renderInline(l, { ...ctx, keyBase: `b${idx}p${j}` })}
                  </React.Fragment>
                ))}
              </p>
            );
        }
      })}
    </div>
  );
}

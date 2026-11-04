import type { ReactNode } from "react";

/**
 * One figure on an admin board: a small label, the figure, and an optional
 * line under it. Each look is the classes one family of boards had in its
 * own copy before 2026-11-04 (docs/DATA_EXPORTS.md §5.2 F1), so moving a
 * board here changed nothing it renders:
 *
 *   default  /admin/data-exports: sentence-case label, tabular figures
 *   caps     /admin/insiders, /admin/insider-coverage: upper-case label
 *   compact  /admin/news-bodies, /admin/socrates-quality: lighter border,
 *            tighter padding, the figure in the page's own text colour
 *
 * `tone` colours the figure (default and caps default to slate-100).
 * `size` is its type size: "lg" (text-2xl), or "md" (text-xl), which is
 * compact's default and suits a board whose figures are words.
 */

export type StatTileVariant = "default" | "caps" | "compact";
export type StatTileSize = "lg" | "md";

const SIZES: Record<StatTileSize, string> = { lg: "text-2xl", md: "text-xl" };

const LOOKS: Record<
  StatTileVariant,
  {
    box: string;
    label: string;
    figure: (size: string) => string;
    sub: string;
    tone?: string;
    size: StatTileSize;
  }
> = {
  default: {
    box: "rounded-lg border border-slate-700 bg-slate-800/50 p-4",
    label: "text-xs text-slate-400",
    figure: (size) => `mt-1 ${size} font-semibold tabular-nums`,
    sub: "mt-1 text-xs text-slate-500",
    tone: "text-slate-100",
    size: "lg",
  },
  caps: {
    box: "bg-slate-800/50 border border-slate-700 rounded-lg p-4",
    label: "text-xs uppercase tracking-wide text-slate-500",
    figure: (size) => `${size} font-semibold`,
    sub: "text-xs text-slate-500",
    tone: "text-slate-100",
    size: "lg",
  },
  compact: {
    box: "rounded-lg border border-slate-700/60 bg-slate-800/60 p-3",
    label: "text-xs uppercase tracking-wide text-slate-400",
    figure: (size) => `${size} font-semibold`,
    sub: "text-xs text-slate-500",
    size: "md",
  },
};

export interface StatTileProps {
  label: string;
  value: ReactNode;
  /** The line under the figure; nothing is rendered when it is empty. */
  sub?: string;
  /** A text colour class for the figure. */
  tone?: string;
  variant?: StatTileVariant;
  size?: StatTileSize;
}

export default function StatTile({
  label,
  value,
  sub,
  tone,
  variant = "default",
  size,
}: StatTileProps) {
  const look = LOOKS[variant];
  const toneClass = tone ?? look.tone;
  const figure = look.figure(SIZES[size ?? look.size]);
  return (
    <div className={look.box}>
      <div className={look.label}>{label}</div>
      <div className={toneClass ? `${figure} ${toneClass}` : figure}>
        {value}
      </div>
      {sub && <div className={look.sub}>{sub}</div>}
    </div>
  );
}

"use client";

import { useEffect, useRef, useState } from "react";

/**
 * Stacked columns for the exports dashboard: one column per day (or hour),
 * one segment per series. Hand-drawn SVG like components/indexes/IndexChart.
 *
 * Marks follow the house chart rules: columns at most 24px, a 4px rounded
 * data end and a square baseline, a 2px surface gap between stacked
 * segments, hairline grid, compact ticks. Every column is its own hover and
 * focus target with one tooltip listing every series; a legend is drawn for
 * two or more series, and the same numbers are in the table view. Series
 * colors were checked with the dataviz palette validator against the
 * slate-900 surface (lightness band, CVD separation, contrast all pass).
 */

export interface ChartSeries {
  key: string;
  label: string;
  color: string;
}

export interface ChartPoint {
  /** Full label for the tooltip and the table ("Tue Nov 4"). */
  label: string;
  /** Short axis label, or undefined for no tick under this column. */
  tick?: string;
  values: Record<string, number>;
  /** Extra tooltip / table lines ("3 users", "1.2 MB"). */
  extra?: string[];
}

const SURFACE = "#0f172a";
const GRID = "#1e293b";
const MUTED = "#64748b";
const PAD = { top: 10, right: 8, bottom: 24, left: 34 };
const GAP = 2;
const MAX_BAR = 24;

function niceMax(v: number): number {
  if (v <= 4) return 4;
  const pow = 10 ** Math.floor(Math.log10(v));
  for (const step of [1, 2, 2.5, 5, 10]) {
    if (step * pow >= v) return step * pow;
  }
  return 10 * pow;
}

function compact(n: number): string {
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}K`;
  return String(Math.round(n));
}

/** A column segment with rounded top corners and a square bottom. */
function roundedTop(x: number, y: number, w: number, h: number): string {
  const r = Math.min(4, h, w / 2);
  return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
}

export default function ActivityChart({
  points,
  series,
  height = 180,
  title,
}: {
  points: ChartPoint[];
  series: ChartSeries[];
  height?: number;
  title: string;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) =>
      setWidth(Math.max(240, Math.floor(entry.contentRect.width))),
    );
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const n = Math.max(points.length, 1);
  const innerW = width - PAD.left - PAD.right;
  const innerH = height - PAD.top - PAD.bottom;
  const slot = innerW / n;
  const barW = Math.max(2, Math.min(MAX_BAR, slot * 0.62));
  const totals = points.map((p) =>
    series.reduce((s, ser) => s + (p.values[ser.key] || 0), 0),
  );
  const top = niceMax(Math.max(0, ...totals));
  const y = (v: number) => (v / top) * innerH;
  const base = PAD.top + innerH;
  const ticks = [0, top / 2, top];

  const tipPoint = hover !== null ? points[hover] : null;
  const tipX =
    hover !== null
      ? Math.min(Math.max(PAD.left + hover * slot + slot / 2, 90), width - 90)
      : 0;

  return (
    <figure className="m-0">
      <figcaption className="sr-only">{title}</figcaption>
      {series.length >= 2 && (
        <div className="mb-2 flex flex-wrap gap-4 text-xs text-slate-400">
          {series.map((s) => (
            <span key={s.key} className="inline-flex items-center gap-1.5">
              <span
                className="inline-block h-2.5 w-2.5 rounded-sm"
                style={{ background: s.color }}
                aria-hidden
              />
              {s.label}
            </span>
          ))}
        </div>
      )}
      <div ref={wrap} className="relative w-full">
        <svg
          width={width}
          height={height}
          role="img"
          aria-label={title}
          className="block"
          onMouseLeave={() => setHover(null)}
        >
          {ticks.map((t) => (
            <g key={t}>
              <line
                x1={PAD.left}
                x2={width - PAD.right}
                y1={base - y(t)}
                y2={base - y(t)}
                stroke={GRID}
                strokeWidth={1}
              />
              <text
                x={PAD.left - 6}
                y={base - y(t) + 3}
                textAnchor="end"
                fontSize={10}
                fill={MUTED}
              >
                {compact(t)}
              </text>
            </g>
          ))}
          {points.map((p, i) => {
            const x = PAD.left + i * slot + (slot - barW) / 2;
            const segments = series
              .map((s) => ({ s, v: p.values[s.key] || 0 }))
              .filter((seg) => seg.v > 0);
            let cum = 0;
            return (
              <g key={i}>
                {segments.map((seg, j) => {
                  const h = y(seg.v);
                  const gap = j > 0 && h > GAP ? GAP : 0;
                  const yTop = base - cum - h;
                  cum += h;
                  const isTop = j === segments.length - 1;
                  return isTop ? (
                    <path
                      key={seg.s.key}
                      d={roundedTop(x, yTop, barW, h - gap)}
                      fill={seg.s.color}
                    />
                  ) : (
                    <rect
                      key={seg.s.key}
                      x={x}
                      y={yTop}
                      width={barW}
                      height={Math.max(0, h - gap)}
                      fill={seg.s.color}
                    />
                  );
                })}
                {p.tick && (
                  <text
                    x={PAD.left + i * slot + slot / 2}
                    y={height - 8}
                    textAnchor="middle"
                    fontSize={10}
                    fill={MUTED}
                  >
                    {p.tick}
                  </text>
                )}
                <rect
                  x={PAD.left + i * slot}
                  y={PAD.top}
                  width={slot}
                  height={innerH}
                  fill="transparent"
                  tabIndex={0}
                  aria-label={`${p.label}: ${series
                    .map((s) => `${s.label} ${p.values[s.key] || 0}`)
                    .join(", ")}`}
                  onMouseEnter={() => setHover(i)}
                  onFocus={() => setHover(i)}
                  onBlur={() => setHover(null)}
                  style={{ outline: "none" }}
                />
              </g>
            );
          })}
          {hover !== null && (
            <rect
              x={PAD.left + hover * slot}
              y={PAD.top}
              width={slot}
              height={innerH}
              fill="#ffffff"
              fillOpacity={0.04}
              pointerEvents="none"
            />
          )}
          <line
            x1={PAD.left}
            x2={width - PAD.right}
            y1={base}
            y2={base}
            stroke="#334155"
            strokeWidth={1}
          />
        </svg>
        {tipPoint && (
          <div
            className="pointer-events-none absolute top-0 z-10 w-44 -translate-x-1/2 rounded-md border border-slate-700 px-3 py-2 text-xs shadow-lg"
            style={{ left: tipX, background: SURFACE }}
          >
            <div className="mb-1 text-slate-400">{tipPoint.label}</div>
            {series.map((s) => (
              <div key={s.key} className="flex items-center gap-2">
                <span
                  className="inline-block h-2 w-2 rounded-sm"
                  style={{ background: s.color }}
                  aria-hidden
                />
                <span className="font-semibold tabular-nums text-slate-100">
                  {(tipPoint.values[s.key] || 0).toLocaleString()}
                </span>
                <span className="text-slate-400">{s.label}</span>
              </div>
            ))}
            {tipPoint.extra?.map((line) => (
              <div key={line} className="mt-0.5 text-slate-400">
                {line}
              </div>
            ))}
          </div>
        )}
      </div>
      <details className="mt-2 text-xs text-slate-400">
        <summary className="cursor-pointer">Table view</summary>
        <div className="mt-2 max-h-64 overflow-auto">
          <table className="w-full text-left">
            <thead className="text-slate-500">
              <tr>
                <th className="py-1 pr-3 font-medium">When</th>
                {series.map((s) => (
                  <th key={s.key} className="py-1 pr-3 text-right font-medium">
                    {s.label}
                  </th>
                ))}
                <th className="py-1 font-medium">Notes</th>
              </tr>
            </thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.label} className="border-t border-slate-800">
                  <td className="py-1 pr-3">{p.label}</td>
                  {series.map((s) => (
                    <td
                      key={s.key}
                      className="py-1 pr-3 text-right tabular-nums"
                    >
                      {p.values[s.key] || 0}
                    </td>
                  ))}
                  <td className="py-1">{p.extra?.join(" · ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}

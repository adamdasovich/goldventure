"use client";

/**
 * Price overlay: a year of closes with insider open-market buys and sells
 * placed on the line, the average insider purchase price as a dashed
 * reference, and "insiders paid X, stock is at Y" underneath. Inline SVG,
 * no chart library — the site has none and this is one line and some dots.
 * Below Prospector the dots keep their date and direction only.
 */

import { useMemo, useState } from "react";
import {
  formatDate,
  formatMoney,
  formatPrice,
  type InsiderPriceSeries,
} from "@/lib/insiders";

const W = 720;
const H = 220;
const PAD = { top: 12, right: 16, bottom: 26, left: 48 };

export default function InsiderPriceChart({
  series,
}: {
  series: InsiderPriceSeries;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const model = useMemo(() => build(series), [series]);
  if (!model) {
    return (
      <div className="rounded-lg border border-slate-700 bg-slate-800/30 p-6 text-center text-sm text-slate-400">
        No price history on file for the last year, so the trades cannot be
        placed on a chart.
      </div>
    );
  }
  const { path, dots, yTicks, xTicks, avgBuyY, minP, maxP } = model;
  const cur = series.current_price;
  const avg = series.avg_buy_price;
  const vsAvg = cur != null && avg ? ((cur - avg) / avg) * 100 : null;

  return (
    <div className="rounded-lg border border-slate-700 bg-slate-800/30 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2 mb-2">
        <div className="text-sm text-slate-300">
          <span className="font-medium text-slate-100">
            Insider trades on the price
          </span>
          <span className="text-slate-500"> · last 12 months</span>
        </div>
        <div className="text-xs text-slate-400 flex flex-wrap gap-3">
          <span>
            <span className="inline-block w-2.5 h-2.5 rounded-full bg-emerald-400 align-middle mr-1" />
            buy
          </span>
          <span>
            <span className="inline-block w-2.5 h-2.5 rounded-full bg-rose-400 align-middle mr-1" />
            sell
          </span>
          {avg != null && (
            <span>
              <span className="inline-block w-4 border-t-2 border-dashed border-gold-400 align-middle mr-1" />
              avg insider buy {formatPrice(avg)}
            </span>
          )}
        </div>
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="w-full h-auto"
        role="img"
        aria-label="Share price with insider trades marked"
      >
        {yTicks.map((t) => (
          <g key={t.y}>
            <line
              x1={PAD.left}
              x2={W - PAD.right}
              y1={t.y}
              y2={t.y}
              stroke="rgb(51 65 85)"
              strokeWidth="1"
            />
            <text
              x={PAD.left - 6}
              y={t.y + 4}
              textAnchor="end"
              fontSize="10"
              fill="rgb(148 163 184)"
            >
              {t.label}
            </text>
          </g>
        ))}
        {xTicks.map((t) => (
          <text
            key={t.x}
            x={t.x}
            y={H - 8}
            textAnchor="middle"
            fontSize="10"
            fill="rgb(148 163 184)"
          >
            {t.label}
          </text>
        ))}
        <path
          d={path}
          fill="none"
          stroke="rgb(203 213 225)"
          strokeWidth="1.5"
        />
        {avgBuyY != null && (
          <line
            x1={PAD.left}
            x2={W - PAD.right}
            y1={avgBuyY}
            y2={avgBuyY}
            stroke="rgb(250 204 21)"
            strokeWidth="1.5"
            strokeDasharray="5 4"
          />
        )}
        {dots.map((d, i) => (
          <circle
            key={i}
            cx={d.x}
            cy={d.y}
            r={hover === i ? 6 : 4.5}
            fill={d.isBuy ? "rgb(52 211 153)" : "rgb(251 113 133)"}
            stroke="rgb(15 23 42)"
            strokeWidth="1"
            onMouseEnter={() => setHover(i)}
            onMouseLeave={() => setHover(null)}
          >
            <title>{d.title}</title>
          </circle>
        ))}
      </svg>
      <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-400">
        {cur != null && (
          <span>
            Now <span className="text-slate-200">{formatPrice(cur)}</span>
          </span>
        )}
        {avg != null && vsAvg != null && (
          <span>
            Insiders paid{" "}
            <span className="text-slate-200">{formatPrice(avg)}</span> on
            average,{" "}
            <span className={vsAvg >= 0 ? "text-emerald-300" : "text-rose-300"}>
              {vsAvg >= 0 ? "+" : ""}
              {vsAvg.toFixed(0)}%
            </span>{" "}
            {vsAvg >= 0 ? "above" : "below"} their price today
          </span>
        )}
        {avg == null && series.trades.some((t) => t.is_buy) && (
          <span>Average insider purchase price is part of Prospector.</span>
        )}
        <span>
          52-week range {formatPrice(minP)} – {formatPrice(maxP)}
        </span>
        {hover != null && dots[hover] && (
          <span className="text-slate-300">{dots[hover].title}</span>
        )}
      </div>
    </div>
  );
}

function build(series: InsiderPriceSeries) {
  const pts = series.prices.filter((p) => p[1] != null) as [string, number][];
  if (pts.length < 2) return null;
  const dates = pts.map((p) => new Date(`${p[0]}T00:00:00`).getTime());
  const values = pts.map((p) => p[1]);
  const t0 = dates[0];
  const t1 = dates[dates.length - 1];
  let minP = Math.min(...values);
  let maxP = Math.max(...values);
  for (const t of series.trades)
    if (t.price != null) {
      minP = Math.min(minP, t.price);
      maxP = Math.max(maxP, t.price);
    }
  if (series.avg_buy_price != null) {
    minP = Math.min(minP, series.avg_buy_price);
    maxP = Math.max(maxP, series.avg_buy_price);
  }
  const span = maxP - minP || maxP || 1;
  const lo = minP - span * 0.08;
  const hi = maxP + span * 0.08;
  const x = (t: number) =>
    PAD.left + ((t - t0) / Math.max(1, t1 - t0)) * (W - PAD.left - PAD.right);
  const y = (v: number) =>
    PAD.top + (1 - (v - lo) / (hi - lo)) * (H - PAD.top - PAD.bottom);

  const path = pts
    .map(
      (p, i) =>
        `${i === 0 ? "M" : "L"}${x(dates[i]).toFixed(1)},${y(p[1]).toFixed(1)}`,
    )
    .join(" ");

  const closeOn = (t: number) => {
    let best = 0;
    for (let i = 0; i < dates.length; i++)
      if (Math.abs(dates[i] - t) < Math.abs(dates[best] - t)) best = i;
    return values[best];
  };
  const dots = series.trades
    .map((t) => {
      const tt = new Date(`${t.date}T00:00:00`).getTime();
      if (tt < t0 - 86400000 * 3 || tt > t1 + 86400000 * 3) return null;
      const price = t.price ?? closeOn(tt);
      const who = t.insider ? ` · ${t.insider}` : "";
      const size =
        t.units != null ? ` · ${Math.round(t.units).toLocaleString()} sh` : "";
      const val = t.value != null ? ` · ${formatMoney(t.value)}` : "";
      return {
        x: x(tt),
        y: y(price),
        isBuy: t.is_buy,
        title: `${formatDate(t.date)} · insider ${t.is_buy ? "buy" : "sell"}${t.price != null ? ` @ ${formatPrice(t.price)}` : ""}${size}${val}${who}`,
      };
    })
    .filter((d): d is NonNullable<typeof d> => d !== null);

  const yTicks = [0, 0.5, 1].map((f) => {
    const v = lo + (hi - lo) * f;
    return { y: y(v), label: formatPrice(v).replace("C$", "") };
  });
  const xTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
    const t = t0 + (t1 - t0) * f;
    return {
      x: x(t),
      label: new Date(t).toLocaleDateString("en-CA", {
        month: "short",
        year: "2-digit",
      }),
    };
  });
  return {
    path,
    dots,
    yTicks,
    xTicks,
    avgBuyY: series.avg_buy_price != null ? y(series.avg_buy_price) : null,
    minP: series.low_52w ?? minP,
    maxP: series.high_52w ?? maxP,
  };
}

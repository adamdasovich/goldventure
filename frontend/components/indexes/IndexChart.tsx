"use client";

import { useMemo } from "react";
import { fmtLevel, type IndexHistory } from "@/lib/indexes";

/**
 * The index line, hand-drawn SVG like MetalChart. One series in gold; the
 * metal overlay, when present, is rebased to the index's first level so the
 * two can share one axis. The base value is a dashed line, reconstructed
 * days sit on a shaded band, days that were carried or held get a hollow
 * marker, and each reconstitution is a tick on the axis.
 */
export default function IndexChart({
  history,
  showMetal = true,
  height = 320,
  width = 800,
  svgClassName = "h-72 w-full sm:h-80",
  showPeriodChange = true,
}: {
  history: IndexHistory;
  showMetal?: boolean;
  height?: number;
  /** The drawing's own width, in the units its words are sized in (11). A
   *  narrow column passes a smaller one, so the words are not shrunk with
   *  the drawing: at 800 on a 316px card the axis read at 4px. */
  width?: number;
  /** The drawing's box. The index pages keep a fixed height; a card passes
   *  "h-auto w-full" so the drawing is as tall as its width makes it. */
  svgClassName?: string;
  /** The legend's change over the whole series. The year in review leaves
   *  it out: from the base it runs through the reconstructed stretch, and
   *  a 2026 return is given there only as live since `live_from`. */
  showPeriodChange?: boolean;
}) {
  const W = width;
  const H = height;
  const left = 56;
  const right = 16;
  const top = 16;
  const bottom = 36;

  const model = useMemo(() => {
    const values = history.values;
    if (values.length < 2) return null;
    const n = values.length;
    const xOf = (i: number) => left + (i / (n - 1)) * (W - left - right);
    const dateIndex = new Map(values.map((v, i) => [v.date, i]));

    const metal: { x: number; y: number; date: string }[] = [];
    let metalRebased: number[] = [];
    if (showMetal && history.metal && history.metal.values.length > 1) {
      // Rebase to the index level on the first date both series share.
      const first = history.metal.values.find(
        (m) => dateIndex.has(m.date) && m.price > 0,
      );
      if (first) {
        const level0 = values[dateIndex.get(first.date)!].level;
        metalRebased = history.metal.values
          .filter((m) => dateIndex.has(m.date) && m.price > 0)
          .map((m) => (m.price / first.price) * level0);
      }
    }

    const levels = values.map((v) => v.level);
    const all = [...levels, ...metalRebased];
    if (
      all.some(
        (v) => v >= history.base_value * 0.85 && v <= history.base_value * 1.15,
      )
    ) {
      all.push(history.base_value);
    }
    const lo = Math.min(...all);
    const hi = Math.max(...all);
    const range = Math.max(hi - lo, lo * 0.01 || 1);
    const pad = range * 0.08;
    const yOf = (v: number) =>
      top + (1 - (v - lo + pad) / (range + 2 * pad)) * (H - top - bottom);

    const points = values.map((v, i) => ({ x: xOf(i), y: yOf(v.level), v }));
    if (metalRebased.length) {
      let k = 0;
      for (const m of history.metal!.values) {
        const i = dateIndex.get(m.date);
        if (i === undefined || m.price <= 0) continue;
        metal.push({ x: xOf(i), y: yOf(metalRebased[k]), date: m.date });
        k += 1;
      }
    }

    const path = `M ${points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" L ")}`;
    const metalPath = metal.length
      ? `M ${metal.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" L ")}`
      : null;

    const ticks = 4;
    const grid = Array.from({ length: ticks + 1 }, (_, i) => {
      const v = lo - pad + ((range + 2 * pad) * i) / ticks;
      return { y: yOf(v), v };
    });

    const live = history.live_from;
    let reconstructedTo: number | null = null;
    if (!live) reconstructedTo = xOf(n - 1);
    else {
      const idx = values.findIndex((v) => v.date >= live);
      if (idx > 0) reconstructedTo = xOf(idx);
      else if (idx === -1) reconstructedTo = xOf(n - 1);
    }

    const events = history.events
      .filter((e) => e.kind === "reconstitution" && dateIndex.has(e.date))
      .map((e) => ({ x: xOf(dateIndex.get(e.date)!), date: e.date }));

    const labels = Array.from(new Set([0, Math.floor((n - 1) / 2), n - 1])).map(
      (i) => ({
        x: xOf(i),
        text: values[i].date,
        anchor: i === 0 ? "start" : i === n - 1 ? "end" : "middle",
      }),
    );

    const baseY =
      history.base_value >= lo - pad && history.base_value <= hi + pad
        ? yOf(history.base_value)
        : null;

    return {
      points,
      path,
      metalPath,
      grid,
      reconstructedTo,
      events,
      labels,
      baseY,
    };
  }, [history, showMetal, H, W]);

  if (!model) {
    return (
      <div className="flex h-64 items-center justify-center text-slate-400">
        Not enough history to chart yet.
      </div>
    );
  }

  const first = history.values[0];
  const last = history.values[history.values.length - 1];
  const change = last.level / first.level - 1;

  return (
    <div className="w-full">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className={svgClassName}
        role="img"
        aria-label={`${history.name}: ${fmtLevel(first.level)} on ${first.date} to ${fmtLevel(last.level)} on ${last.date}`}
      >
        {model.reconstructedTo !== null && (
          <rect
            x={left}
            y={top}
            width={Math.max(model.reconstructedTo - left, 0)}
            height={H - top - bottom}
            className="fill-slate-700/25"
          />
        )}
        {model.grid.map((g, i) => (
          <g key={i}>
            <line
              x1={left}
              x2={W - right}
              y1={g.y}
              y2={g.y}
              stroke="#334155"
              strokeDasharray="3 4"
            />
            <text
              x={left - 8}
              y={g.y + 4}
              textAnchor="end"
              className="fill-slate-500"
              fontSize="11"
            >
              {Math.round(g.v).toLocaleString("en-US")}
            </text>
          </g>
        ))}
        {model.baseY !== null && (
          <g>
            <line
              x1={left}
              x2={W - right}
              y1={model.baseY}
              y2={model.baseY}
              stroke="#94a3b8"
              strokeDasharray="6 4"
            />
            <text
              x={W - right}
              y={model.baseY - 5}
              textAnchor="end"
              className="fill-slate-400"
              fontSize="11"
            >
              base {Math.round(history.base_value).toLocaleString("en-US")}
            </text>
          </g>
        )}
        {model.metalPath && (
          <path
            d={model.metalPath}
            fill="none"
            stroke="#94a3b8"
            strokeWidth="1.5"
            strokeLinejoin="round"
            opacity="0.9"
          />
        )}
        <path
          d={model.path}
          fill="none"
          stroke="currentColor"
          className="text-gold-400"
          strokeWidth="2"
          strokeLinejoin="round"
          strokeLinecap="round"
        />
        {model.points
          .filter((p) => p.v.status !== "published")
          .map((p) => (
            <circle
              key={p.v.date}
              cx={p.x}
              cy={p.y}
              r="3.5"
              fill="#0f172a"
              stroke="currentColor"
              className="text-gold-400"
              strokeWidth="1.5"
            >
              {/* One string child: React 19 renders a <title> with several
                  children differently on the server and the client, which
                  was the hydration mismatch (#418) on every /indexes load. */}
              <title>{`${p.v.date}: ${p.v.status}`}</title>
            </circle>
          ))}
        {model.events.map((e) => (
          <g key={e.date}>
            <line
              x1={e.x}
              x2={e.x}
              y1={H - bottom}
              y2={H - bottom + 8}
              stroke="#94a3b8"
              strokeWidth="1.5"
            />
            <title>{`Reconstitution ${e.date}`}</title>
          </g>
        ))}
        <line
          x1={left}
          x2={W - right}
          y1={H - bottom}
          y2={H - bottom}
          stroke="#475569"
        />
        {model.labels.map((l) => (
          <text
            key={l.text}
            x={l.x}
            y={H - bottom + 22}
            textAnchor={l.anchor as "start" | "middle" | "end"}
            className="fill-slate-500"
            fontSize="11"
          >
            {l.text}
          </text>
        ))}
      </svg>
      <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-slate-400">
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-0.5 w-5 bg-gold-400" />
          {history.name}{" "}
          {showPeriodChange && (
            <span className={change >= 0 ? "text-green-400" : "text-red-400"}>
              {change >= 0 ? "+" : ""}
              {(change * 100).toFixed(1)}% over the period
            </span>
          )}
        </span>
        {model.metalPath && history.metal && (
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-5 bg-slate-400" />
            {history.metal.name} price, rebased
          </span>
        )}
        {model.reconstructedTo !== null && (
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-3 w-3 rounded-sm bg-slate-700/60" />
            reconstructed from stored closes
          </span>
        )}
        {model.points.some((p) => p.v.status !== "published") && (
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-full border border-gold-400" />
            carried or held day
          </span>
        )}
      </div>
    </div>
  );
}

"use client";

/**
 * The company profile's section tabs. Sticky below the global nav, and a
 * single horizontally scrolling row on every width: nine tabs fit a desktop
 * but not a phone, so the row shows which way more tabs lie (an edge fade,
 * plus a chevron button on desktop widths) and scrolls the active tab into view —
 * a deep link to ?tab=forum lands on the last tab, off-screen at 375px.
 */

import { useCallback, useEffect, useRef, useState } from "react";

export interface CompanyTab<T extends string> {
  id: T;
  label: string;
  /** Live-activity dot (the forum). */
  dot?: boolean;
}

interface Props<T extends string> {
  tabs: CompanyTab<T>[];
  active: T;
  onSelect: (id: T) => void;
}

export default function CompanyTabBar<T extends string>({
  tabs,
  active,
  onSelect,
}: Props<T>) {
  const rowRef = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState({ left: false, right: false });

  const measure = useCallback(() => {
    const row = rowRef.current;
    if (!row) return;
    setEdges({
      left: row.scrollLeft > 4,
      right: row.scrollLeft + row.clientWidth < row.scrollWidth - 4,
    });
  }, []);

  useEffect(() => {
    const row = rowRef.current;
    if (!row) return;
    measure();
    row.addEventListener("scroll", measure, { passive: true });
    const observer = new ResizeObserver(measure);
    observer.observe(row);
    return () => {
      row.removeEventListener("scroll", measure);
      observer.disconnect();
    };
  }, [measure, tabs.length]);

  // Horizontal only: scrollIntoView would also scroll the page to the bar.
  const reveal = useCallback((button: HTMLElement) => {
    const row = rowRef.current;
    if (!row) return;
    const start = button.offsetLeft;
    const end = start + button.offsetWidth;
    if (start >= row.scrollLeft && end <= row.scrollLeft + row.clientWidth)
      return;
    const reduce = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    row.scrollTo({
      left: start - (row.clientWidth - button.offsetWidth) / 2,
      behavior: reduce ? "auto" : "smooth",
    });
  }, []);

  useEffect(() => {
    const button = rowRef.current?.querySelector<HTMLElement>(`#tab-${active}`);
    if (button) reveal(button);
  }, [active, tabs.length, reveal]);

  // The WAI-ARIA tabs pattern the roles announce: one Tab stop (the active
  // tab), arrows and Home/End move between tabs. Activation is manual (Enter
  // or Space, the button's own): arrowing past a tab does not load its panel.
  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    // Alt/Cmd+Arrow is the browser's back and forward.
    if (e.altKey || e.metaKey || e.ctrlKey || e.shiftKey) return;
    const buttons = Array.from(
      rowRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]') ?? [],
    );
    const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (at < 0) return;
    const last = buttons.length - 1;
    const next =
      e.key === "ArrowRight"
        ? at === last
          ? 0
          : at + 1
        : e.key === "ArrowLeft"
          ? at === 0
            ? last
            : at - 1
          : e.key === "Home"
            ? 0
            : e.key === "End"
              ? last
              : -1;
    if (next < 0) return;
    e.preventDefault();
    buttons[next].focus({ preventScroll: true });
    reveal(buttons[next]);
  };

  const nudge = (direction: 1 | -1) => {
    const row = rowRef.current;
    if (!row) return;
    row.scrollBy({
      left: direction * row.clientWidth * 0.6,
      behavior: "smooth",
    });
  };

  return (
    <div className="sticky top-14 sm:top-16 lg:top-24 z-30 -mx-4 sm:mx-0 mb-8 bg-slate-900/85 backdrop-blur supports-[backdrop-filter]:bg-slate-900/70 border-b border-slate-800 sm:rounded-xl sm:border sm:border-slate-800 sm:bg-slate-900/60">
      <div
        ref={rowRef}
        role="tablist"
        aria-label="Company sections"
        onKeyDown={onKeyDown}
        className="relative flex gap-1 overflow-x-auto px-4 sm:p-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        {tabs.map((tab) => {
          const isActive = active === tab.id;
          return (
            <button
              key={tab.id}
              role="tab"
              type="button"
              {...{ "aria-selected": isActive }}
              aria-controls={`tab-panel-${tab.id}`}
              id={`tab-${tab.id}`}
              tabIndex={isActive ? 0 : -1}
              onClick={() => onSelect(tab.id)}
              className={`shrink-0 whitespace-nowrap min-h-11 lg:min-h-0 px-3 xl:px-4 py-2.5 text-sm font-medium rounded-lg transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-400 focus-visible:ring-inset ${
                isActive
                  ? "bg-gold-500/15 text-gold-300 border border-gold-500/40"
                  : "text-slate-400 hover:text-slate-200 hover:bg-slate-800/60 border border-transparent"
              }`}
            >
              {tab.label}
              {tab.dot && (
                <span
                  className="inline-block ml-2 w-2 h-2 rounded-full bg-green-400 motion-safe:animate-pulse align-middle"
                  aria-hidden="true"
                />
              )}
            </button>
          );
        })}
      </div>

      {edges.left && (
        <div className="pointer-events-none absolute inset-y-0 left-0 flex items-center w-10 bg-gradient-to-r from-slate-900 via-slate-900/80 to-transparent sm:rounded-l-xl">
          <button
            type="button"
            tabIndex={-1}
            aria-hidden="true"
            onClick={() => nudge(-1)}
            className="pointer-events-auto hidden lg:flex h-8 w-8 items-center justify-center text-slate-400 hover:text-white"
          >
            <Chevron direction="left" />
          </button>
        </div>
      )}
      {edges.right && (
        <div className="pointer-events-none absolute inset-y-0 right-0 flex items-center justify-end w-10 bg-gradient-to-l from-slate-900 via-slate-900/80 to-transparent sm:rounded-r-xl">
          <button
            type="button"
            tabIndex={-1}
            aria-hidden="true"
            onClick={() => nudge(1)}
            className="pointer-events-auto hidden lg:flex h-8 w-8 items-center justify-center text-slate-400 hover:text-white"
          >
            <Chevron direction="right" />
          </button>
        </div>
      )}
    </div>
  );
}

function Chevron({ direction }: { direction: "left" | "right" }) {
  return (
    <svg
      viewBox="0 0 20 20"
      className="w-4 h-4 fill-current"
      aria-hidden="true"
    >
      {direction === "left" ? (
        <path d="M12.7 4.3a1 1 0 0 1 0 1.4L8.4 10l4.3 4.3a1 1 0 0 1-1.4 1.4l-5-5a1 1 0 0 1 0-1.4l5-5a1 1 0 0 1 1.4 0z" />
      ) : (
        <path d="M7.3 15.7a1 1 0 0 1 0-1.4l4.3-4.3-4.3-4.3a1 1 0 0 1 1.4-1.4l5 5a1 1 0 0 1 0 1.4l-5 5a1 1 0 0 1-1.4 0z" />
      )}
    </svg>
  );
}

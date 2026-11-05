"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";

/**
 * A small (i) button with its note in a popover. It opens on tap, focus or
 * hover and closes on Escape, a tap outside, or focus moving away. The note
 * is always in the page (visually hidden while closed) and tied to the
 * button with aria-describedby, so a screen reader reads it with the button.
 * The touch target is 44px under md, like every chip; a `title` attribute
 * never reaches a phone. Data Exports Guide, part 9.
 *
 * `align="right"` opens the popover leftwards, for an icon near the right
 * edge of a narrow screen.
 */
export default function InfoTip({
  label,
  children,
  align = "left",
}: {
  /** What the button is about, read before the note: "About these counts". */
  label: string;
  children: ReactNode;
  align?: "left" | "right";
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const box = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    const outside = (e: Event) => {
      if (box.current && !box.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", outside);
    document.addEventListener("touchstart", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("touchstart", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <span
      ref={box}
      className="relative inline-flex align-middle"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        type="button"
        aria-label={label}
        aria-expanded={open}
        aria-describedby={id}
        // Open, never toggle: a tap focuses the button first, and a toggle
        // would close what the focus just opened.
        onClick={() => setOpen(true)}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        className="inline-flex min-h-11 min-w-11 items-center justify-center text-slate-400 hover:text-slate-200 md:min-h-6 md:min-w-6"
      >
        <span
          aria-hidden="true"
          className="flex h-4 w-4 items-center justify-center rounded-full border border-current text-[10px] font-semibold leading-none"
        >
          i
        </span>
      </button>
      <span
        id={id}
        role="tooltip"
        className={
          open
            ? `absolute top-full z-30 mt-1 w-64 max-w-[calc(100vw-2rem)] rounded-md border border-slate-600 bg-slate-900 p-3 text-left text-xs font-normal leading-relaxed text-slate-200 shadow-lg ${
                align === "right" ? "right-0" : "left-0"
              }`
            : "sr-only"
        }
      >
        {children}
      </span>
    </span>
  );
}

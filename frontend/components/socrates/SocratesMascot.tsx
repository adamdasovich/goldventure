"use client";

import { useCallback, useRef, useState } from "react";
import Image from "next/image";
import Link from "next/link";
import { ASK_SOCRATES_PATH, MASCOT_TOOLTIP } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";

interface SocratesMascotProps {
  /** Rendered width classes; the image is 280x280. */
  className?: string;
  /** Left click goes to /ask-socrates (default) or runs this instead. */
  onAsk?: () => void;
  priority?: boolean;
  /** Where the click came from, for analytics. */
  surface?: string;
  /** A cartoon speech bubble over his upper right, tail toward his beard. */
  bubble?: string;
}

/**
 * Socrates, the mascot. Left click asks him a question (the /ask-socrates
 * page); right click keeps the easter egg: he vibrates and, regrettably,
 * farts. A long press on a phone, where there is no right button, does the
 * same, so nobody is denied it.
 *
 * Without `onAsk` he is a link, so a middle click or Ctrl/Cmd-click opens
 * /ask-socrates in a new tab and the page is reachable without JS. The
 * browser's right-click link menu stays closed: right click is the easter
 * egg. With `onAsk` (the /ask-socrates header, where he focuses the
 * composer) he stays a button.
 */
export default function SocratesMascot({
  className = "w-32 sm:w-40 lg:w-48",
  onAsk,
  priority = false,
  surface = "home",
  bubble,
}: SocratesMascotProps) {
  const [isVibrating, setIsVibrating] = useState(false);
  const longPress = useRef<ReturnType<typeof setTimeout> | null>(null);
  const suppressClick = useRef(false);
  /* Android fires contextmenu on a long press as well, in the same tick as
     the timer; a ref, not the state closure, is what stops the double. */
  const lastFart = useRef(0);

  const fart = useCallback(() => {
    const now = Date.now();
    if (now - lastFart.current < 1500) return;
    lastFart.current = now;
    setIsVibrating(true);
    trackSocrates("fart", { surface });
    try {
      const audio = new Audio("/sounds/fart.mp3");
      // play() returns a promise that rejects when autoplay is blocked; the
      // old try/catch never saw it and the console filled with an unhandled
      // rejection on every first click.
      audio.play().catch(() => {});
    } catch {
      // Audio not supported
    }
    setTimeout(() => setIsVibrating(false), 1200);
  }, [surface]);

  const ask = useCallback(
    (e: React.MouseEvent) => {
      if (suppressClick.current) {
        suppressClick.current = false;
        e.preventDefault();
        return;
      }
      trackSocrates("open", { surface, via: "mascot" });
      onAsk?.();
    },
    [onAsk, surface],
  );

  const onContextMenu = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      fart();
    },
    [fart],
  );

  // Touch: a press held 500ms is the right click. Mobile browsers mostly do
  // not fire click after a long press, so the suppression clears itself
  // rather than eating the next ordinary tap.
  const onTouchStart = useCallback(() => {
    longPress.current = setTimeout(() => {
      suppressClick.current = true;
      setTimeout(() => {
        suppressClick.current = false;
      }, 700);
      fart();
    }, 500);
  }, [fart]);
  const onTouchEnd = useCallback(() => {
    if (longPress.current) clearTimeout(longPress.current);
    longPress.current = null;
  }, []);

  const shared = {
    onClick: ask,
    onContextMenu,
    onTouchStart,
    onTouchEnd,
    onTouchMove: onTouchEnd,
    onTouchCancel: onTouchEnd,
    title: MASCOT_TOOLTIP,
    className:
      "relative inline-block shrink-0 cursor-pointer bg-transparent border-0 p-0 select-none focus:outline-none focus-visible:outline-2 focus-visible:outline-gold-500 focus-visible:outline-offset-4! rounded-full",
    "aria-label": "Ask Socrates",
    style: { WebkitTouchCallout: "none" } as React.CSSProperties,
  };

  const figure = (
    <>
      <div className="absolute inset-0 rounded-full bg-gold-500/10 blur-3xl scale-110"></div>
      <Image
        src="/images/socrates-miner.png"
        alt="Socrates, the Junior Mining Intelligence mascot"
        width={280}
        height={280}
        className={`relative h-auto opacity-90 hover:opacity-100 transition-opacity duration-300 drop-shadow-2xl ${className} ${isVibrating ? "animate-vibrate" : ""}`}
        priority={priority}
        draggable={false}
      />
      {bubble && (
        /* Inside the link, so a click on the bubble asks him too. The
           aria-label above already names the link; the bubble is decoration
           to a screen reader. The tail's fill overlaps the bubble's left
           border by its 2px so the join shows no line. */
        <span
          aria-hidden="true"
          className="absolute left-[60%] sm:left-[56%] lg:left-[60%] top-[8%] z-10 block w-28 rounded-[1.1rem] border-2 border-slate-900 bg-white px-2.5 py-1.5 text-left text-[11px] font-bold leading-tight text-slate-900 shadow-[3px_3px_0_0_rgba(0,0,0,0.45)] lg:w-32 lg:text-xs"
        >
          {bubble}
          <svg
            className="absolute -left-[18px] bottom-2 h-4 w-[18px] overflow-visible"
            viewBox="0 0 18 16"
          >
            <polygon points="18,1 1,14 18,10" className="fill-white" />
            <polyline
              points="18,1 1,14 18,10"
              className="fill-none stroke-slate-900"
              strokeWidth="2"
              strokeLinejoin="round"
            />
            <rect x="16" y="2" width="2" height="7" className="fill-white" />
          </svg>
        </span>
      )}
    </>
  );

  return onAsk ? (
    <button type="button" {...shared}>
      {figure}
    </button>
  ) : (
    <Link href={ASK_SOCRATES_PATH} draggable={false} {...shared}>
      {figure}
    </Link>
  );
}

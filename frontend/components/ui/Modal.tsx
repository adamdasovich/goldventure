"use client";

import React, {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { lockPageScroll, unlockPageScroll } from "@/lib/scrollLock";

const SIZE_CLASSES = {
  sm: "max-w-sm",
  md: "max-w-md",
  lg: "max-w-lg",
  xl: "max-w-2xl",
  "2xl": "max-w-4xl",
} as const;

const FOCUSABLE = [
  "a[href]",
  "button:not([disabled])",
  'input:not([disabled]):not([type="hidden"])',
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

/* The open dialogs, innermost last. A key pressed with the focus outside
   every panel belongs to the innermost one: a control that held the focus
   can be disabled or removed under it (the Socrates composer once a
   question is sent), the focus falls to <body>, and the overlay's own
   onKeyDown never hears Esc again (2026-11-26, fixed 2026-11-28). */
const openDialogs: object[] = [];

/* Who wants to know when the first dialog opens or the last one closes. */
const dialogListeners = new Set<() => void>();
function notifyDialogs() {
  for (const listener of dialogListeners) listener();
}

/**
 * True while any dialog built on useDialog / Modal is open (2026-12-02).
 * The first-Watch email offer (components/WatchEmailPrompt.tsx) waits for
 * it: drawn while the Socrates pop-up or the watchlist picker was open, it
 * sat blurred under their overlay until they closed.
 */
export function useAnyDialogOpen(): boolean {
  return useSyncExternalStore(
    (listener) => {
      dialogListeners.add(listener);
      return () => {
        dialogListeners.delete(listener);
      };
    },
    () => openDialogs.length > 0,
    () => false,
  );
}

export interface UseDialogOptions {
  /** Called on Esc (when dismissible). */
  onClose: () => void;
  /** false for flows that must not be dismissed by Esc. */
  dismissible?: boolean;
  /** false while the dialog is not rendered (a component that returns null
   *  when closed can still call the hook unconditionally). */
  active?: boolean;
}

/**
 * The dialog behaviour behind `Modal`, for panels that keep their own
 * overlay markup: the page scroll lock (lib/scrollLock.ts, counted), focus
 * moved into the panel on open and restored on close, Tab/Shift+Tab trapped
 * inside the panel, Esc closes.
 *
 * Put `ref={panelRef}` and `tabIndex={-1}` on the panel, `role="dialog"`
 * `aria-modal="true"` on it too, and `onKeyDown={onKeyDown}` on the overlay
 * root (or the panel).
 */
export function useDialog({
  onClose,
  dismissible = true,
  active = true,
}: UseDialogOptions) {
  const panelRef = useRef<HTMLDivElement>(null);
  const restoreFocusRef = useRef<HTMLElement | null>(null);
  const [token] = useState(() => ({}));

  useEffect(() => {
    if (!active) return;
    openDialogs.push(token);
    notifyDialogs();
    return () => {
      const at = openDialogs.lastIndexOf(token);
      if (at !== -1) openDialogs.splice(at, 1);
      notifyDialogs();
    };
  }, [active, token]);

  // Esc with the focus outside every panel (see openDialogs). A key inside
  // a panel is left to that panel's own onKeyDown.
  useEffect(() => {
    if (!active || !dismissible) return;
    const onDocumentKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      const focused = document.activeElement;
      if (
        focused &&
        focused !== document.body &&
        focused.closest('[aria-modal="true"]')
      )
        return;
      if (openDialogs[openDialogs.length - 1] !== token) return;
      onClose();
    };
    document.addEventListener("keydown", onDocumentKey);
    return () => document.removeEventListener("keydown", onDocumentKey);
  }, [active, dismissible, onClose, token]);

  useEffect(() => {
    if (!active) return;
    restoreFocusRef.current = document.activeElement as HTMLElement | null;
    lockPageScroll();

    // Move focus into the panel so the dialog reads correctly and Esc lands
    // here.
    const panel = panelRef.current;
    if (panel) {
      const first = panel.querySelector<HTMLElement>(FOCUSABLE);
      (first ?? panel).focus();
    }

    return () => {
      unlockPageScroll();
      restoreFocusRef.current?.focus?.();
    };
  }, [active]);

  const onKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === "Escape" && dismissible) {
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key !== "Tab") return;

      const panel = panelRef.current;
      if (!panel) return;

      const items = Array.from(
        panel.querySelectorAll<HTMLElement>(FOCUSABLE),
      ).filter((el) => el.offsetParent !== null);
      if (items.length === 0) return;

      const first = items[0];
      const last = items[items.length - 1];

      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    },
    [dismissible, onClose],
  );

  return { panelRef, onKeyDown };
}

export interface ModalProps {
  onClose: () => void;
  children: React.ReactNode;
  /** id of the heading inside the panel, for the accessible name. */
  labelledBy?: string;
  size?: keyof typeof SIZE_CLASSES;
  /** false for flows that must not be dismissed by backdrop click or Esc. */
  dismissible?: boolean;
  className?: string;
}

/**
 * Overlay primitive for every dialog in the app.
 *
 * The height cap is the point of it: an overlay that only centres its child
 * pushes the overflow of a tall panel *above* the scroll origin, where it
 * cannot be reached by any means. Capping the panel to the viewport and
 * scrolling inside it keeps the whole dialog reachable on short screens and
 * with the software keyboard open. `dvh` (not `vh`) so the cap tracks the
 * iOS URL bar as it collapses.
 */
export function Modal({
  onClose,
  children,
  labelledBy,
  size = "md",
  dismissible = true,
  className = "",
}: ModalProps) {
  const { panelRef, onKeyDown } = useDialog({ onClose, dismissible });

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-sm p-4"
      /* mousedown, not click: otherwise selecting text inside the panel and
         releasing over the backdrop closes the dialog. */
      onMouseDown={(e) => {
        if (dismissible && e.target === e.currentTarget) onClose();
      }}
      onKeyDown={onKeyDown}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy}
        tabIndex={-1}
        className={`w-full ${SIZE_CLASSES[size]} max-h-[calc(100dvh-2rem)] overflow-y-auto overscroll-contain outline-none ${className}`}
      >
        {children}
      </div>
    </div>
  );
}

Modal.displayName = "Modal";

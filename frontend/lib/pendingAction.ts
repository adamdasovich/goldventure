/**
 * What a signed-out visitor was doing when the account wall stopped them,
 * kept across the full page reload that sign-in and registration end with
 * (contexts/AuthContext.tsx), so the action is carried out afterwards
 * instead of being lost.
 *
 * Two kinds:
 * - "socrates": a question they pressed Ask on. The surface that held it
 *   (the page, the modal, a company's dock) sends it once the visitor is
 *   signed in; it counts against the daily cap like any question.
 * - "watch": a company they pressed Watch on. components/PendingActions.tsx
 *   adds it to the watchlist after the reload, wherever the page is.
 * - "forum_join": a company forum they pressed Join on (/forums). The same
 *   component joins it after the reload.
 *
 * sessionStorage, so it belongs to the tab and dies with it; an action
 * older than MAX_AGE_MS is ignored (someone who wandered off and signed in
 * an hour later did not mean to ask that question now). Storage can be
 * absent or throw (private windows, blocked site data): everything here
 * then quietly does nothing, which is the behaviour before this existed.
 */

const KEY = "jmi_pending_action";
const MAX_AGE_MS = 30 * 60 * 1000;

/** useSocrates' surfaces: the full page, the site-wide modal, a company's
 *  dock, and the NI 43-101 analyzer's embedded chat. */
export type SocratesSurface = "page" | "modal" | "dock" | "embed";

export type PendingAction =
  | {
      kind: "socrates";
      question: string;
      surface: SocratesSurface;
      /** The page it was asked on; the modal only replays on the same one. */
      path: string;
      companyId?: number;
      companyName?: string;
      savedAt: number;
    }
  | {
      kind: "watch";
      companyId: number;
      companyName?: string;
      path: string;
      savedAt: number;
    }
  | {
      kind: "forum_join";
      companyId: number;
      companyName?: string;
      path: string;
      savedAt: number;
    }
  | {
      /* A tool page to keep, as set up (components/SaveViewButton.tsx,
         2026-12-02). `view` is its path and query; `path` is where the
         visitor was, as for every kind. */
      kind: "save_view";
      view: string;
      title: string;
      tool?: string;
      path: string;
      savedAt: number;
    };

type NewAction =
  | Omit<Extract<PendingAction, { kind: "socrates" }>, "savedAt" | "path">
  | Omit<Extract<PendingAction, { kind: "watch" }>, "savedAt" | "path">
  | Omit<Extract<PendingAction, { kind: "forum_join" }>, "savedAt" | "path">
  | Omit<Extract<PendingAction, { kind: "save_view" }>, "savedAt" | "path">;

export function savePendingAction(action: NewAction): void {
  try {
    const full = {
      ...action,
      path: window.location.pathname,
      savedAt: Date.now(),
    } as PendingAction;
    sessionStorage.setItem(KEY, JSON.stringify(full));
  } catch {
    /* not kept */
  }
}

/** The stored action, if any and still fresh. Does not remove it. */
export function peekPendingAction(): PendingAction | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return null;
    const action = JSON.parse(raw) as PendingAction;
    if (!action?.savedAt || Date.now() - action.savedAt > MAX_AGE_MS) {
      sessionStorage.removeItem(KEY);
      return null;
    }
    return action;
  } catch {
    return null;
  }
}

/**
 * Remove and return the stored action when `accept` says it belongs to the
 * caller. Each surface checks its own kind and place, so the right one
 * takes it and the others leave it alone.
 */
export function takePendingAction(
  accept: (action: PendingAction) => boolean,
): PendingAction | null {
  const action = peekPendingAction();
  if (!action || !accept(action)) return null;
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    /* removed or not, it is handled once: the caller acts now */
  }
  return action;
}

export function hasPendingAction(): boolean {
  return peekPendingAction() !== null;
}

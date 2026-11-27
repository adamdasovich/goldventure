/**
 * What a click on a question chip does: fill the box, or ask.
 *
 * A member's click only ever fills the box, because a question that is sent
 * spends one of the day's three. A visitor with no session has none to
 * spend: what "asking" gets them is their question on screen with the
 * account card under it, kept for after sign-up (lib/pendingAction.ts).
 * Until 2026-11-26 their click filled the box too, on /ask-socrates and on
 * every "Ask Socrates" chip across the site, so the card was two clicks and
 * a page away and nothing in between said an account was needed.
 *
 * Imports nothing: tests/unit/chipAsk.test.mjs loads it by itself.
 */

/**
 * True when a chip should ask at once: the session has been looked for and
 * there is none. While it is still being restored from storage (the first
 * moments after a page load) the answer is false, so a member who clicks
 * early gets the filled box, never the account card.
 */
export function chipAsksAtOnce(authLoading: boolean, signedIn: boolean) {
  return !authLoading && !signedIn;
}

/**
 * Where a visitor's chip is asked. On a company's profile the page has its
 * own Socrates panel for that company, the dock, and the box at the top of
 * the Overview tab already asks there: a row's chip about the same company
 * does too, so the page has one conversation, and the row that was clicked
 * stays in view beside it. Everywhere else, and for a chip about another
 * company, it is the site-wide pop-up. `pageCompanyId` is the company the
 * dock has published (lib/pageCompany.ts), null where there is no dock.
 */
export function chipAsksInDock(
  pageCompanyId: number | null | undefined,
  chipCompanyId: number | null | undefined,
) {
  return Boolean(pageCompanyId) && pageCompanyId === chipCompanyId;
}

/** The parts of a click this reads; a React or DOM MouseEvent fits. */
export interface ChipClick {
  button?: number;
  metaKey?: boolean;
  ctrlKey?: boolean;
  shiftKey?: boolean;
  altKey?: boolean;
  defaultPrevented?: boolean;
}

/**
 * A click the page may take over from a chip that is a link: the main
 * button, no modifier key, not already handled. Anything else is the
 * browser's (a new tab or window), and what opens there is the chip's plain
 * `?q=` address, which fills the box and never sends.
 */
export function isPlainClick(e: ChipClick) {
  return (
    !e.defaultPrevented &&
    (e.button ?? 0) === 0 &&
    !e.metaKey &&
    !e.ctrlKey &&
    !e.shiftKey &&
    !e.altKey
  );
}

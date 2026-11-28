/*
 * The page's scroll lock, shared by every overlay: the dialogs (Modal and
 * useDialog), the phone menu (SiteHeader) and the property filters sheet.
 *
 * It is on the root element, never on <body>. <html> has overflow-x: hidden
 * (globals.css), so body's overflow does not pass to the viewport: a body
 * with overflow: hidden becomes a scroll container of its own, the sticky
 * header sticks to it (the top of the document) and leaves the screen, and
 * the page behind still scrolls. The phone menu had it so from 2026-08-24 to
 * 2026-11-26, the dialogs and the filters sheet until 2026-11-28.
 *
 * Counted, so nested overlays (the upgrade dialog over the cart, a sign-in
 * dialog opened from the phone menu) release the page only when the last
 * one goes, and the styles in place before the first are what come back.
 * A classic scrollbar (a narrow desktop window) takes width the page gets
 * back when it goes: the root is padded by it, so nothing moves sideways.
 */

let count = 0;
let saved = { overflow: "", paddingRight: "" };

export function lockPageScroll(): void {
  const root = document.documentElement;
  if (count === 0) {
    saved = {
      overflow: root.style.overflow,
      paddingRight: root.style.paddingRight,
    };
    const scrollbar = window.innerWidth - root.clientWidth;
    root.style.overflow = "hidden";
    if (scrollbar > 0) root.style.paddingRight = `${scrollbar}px`;
  }
  count += 1;
}

export function unlockPageScroll(): void {
  if (count === 0) return;
  count -= 1;
  if (count === 0) {
    const root = document.documentElement;
    root.style.overflow = saved.overflow;
    root.style.paddingRight = saved.paddingRight;
  }
}

/**
 * The box a client-side navigation scrolls to. Render it first in a route
 * whose page component wraps SiteHeader in a `display: contents` element.
 *
 * On a navigation Next measures the first boxes of the route's top-level
 * elements and scrolls only when the topmost is off screen. A `contents`
 * wrapper has no box (it is there so the sticky header stays on screen past
 * the server content the route renders after it, 8fe518b4), so the topmost
 * box was that server content further down: /companies landed on its A-Z
 * index, a profile on its facts, /open-financings on its explanation, a
 * glossary term page partway down (2026-12-11). This empty block sits where
 * the header starts.
 */
export default function RouteScrollTarget() {
  return <div aria-hidden="true" />;
}

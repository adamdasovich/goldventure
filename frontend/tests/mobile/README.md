# Mobile regression suite

Guards the class of bug that made the site unusable on a phone in August 2026:
navigation that ran off the side of the viewport, modals that clipped their own
content into unreachable space, and touch targets under the 44px floor.

## Running it

```bash
# against a local production build (next build && next start on :3000)
npm run test:mobile

# against production
BASE_URL=https://juniorminingintelligence.com npm run test:mobile

# one width only
npm run test:mobile -- --project=375px

# one file
npm run test:mobile -- tests/mobile/modals.spec.ts

# after a failure
npm run test:mobile:report
```

Uses the locally installed Chrome by default, so there is no 300MB browser
download. For a pinned browser in CI:

```bash
PW_CHANNEL= npx playwright install chromium
PW_CHANNEL= npm run test:mobile
```

Widths covered: **320** (narrowest phone still in use), **375** (iPhone SE/8
baseline), **390** (current handset), **667x375 landscape** — landscape is
not decorative here, it is where a tall modal fails first — and **820x1180**
(portrait tablet, touch on). 820 is the only project past the `md`
breakpoint and still under `lg`, where `SiteHeader` keeps the mobile trigger
and `ui/Button` keeps its 44px floor; without it no tablet-width layout was
ever measured. Two checks in `touch-targets.spec.ts` are phone rules by design
and skip there: the 44px goal (components that bypass `ui/Button` step down
with `md:min-h-0` / `md:h-9`) and the 16px form-control floor (`globals.css`
applies it under `max-width: 767px` only). The 24px floor and the overlap
check run at every width.

## What each file guards

| File                      | Guards                                                                                                                                                                                                                                                                                                                                                                      |
| ------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `overflow.spec.ts`        | No element escapes the viewport on 27 public routes. Also re-checks five routes with the `overflow-x: clip` guard lifted.                                                                                                                                                                                                                                                   |
| `navigation.spec.ts`      | The mobile trigger exists, is 44px, opens the full destination list, locks the page behind it, and closes cleanly. Covers `SiteHeader` on the app pages and on the server-rendered guide and report routes.                                                                                                                                                                 |
| `modals.spec.ts`          | Login and register fit the viewport, cap to it, scroll internally, and can be reached top and bottom. Read-only — never submits.                                                                                                                                                                                                                                            |
| `touch-targets.spec.ts`   | 44px floor for controls that bypass `ui/Button`, a 16px floor on form controls so iOS Safari does not auto-zoom, and no two targets overlapping (see below).                                                                                                                                                                                                                |
| `editor-launcher.spec.ts` | The Message the Editor launcher (`AskEditorWidget`): scrolled through `/` and `/platform` in 40px steps it is shown and inside the window at every step (always on since 2026-12-11), covers no control at the end of the page, and stays shown through a rotation; what it covers at first paint is an annotation; keyboard focus moves into the panel and back out again. |

`route-landing.spec.ts` (2026-12-11) clicks a link to each route whose page
wraps `SiteHeader` in a `display: contents` element (/companies, a profile,
/properties, /open-financings, /closed-financings, /glossary, a term page and
a category page, the last from three places) from at least 300px down the
page the link is on, and expects the new page at scroll 0. Without
`<RouteScrollTarget />` first in the route, Next scrolled such a page to the
server content below its header: /companies opened on its A-Z index. A flag
on `window` proves the click was a client-side navigation, and the page is
read once an `<h1>` that was not there before the click is in (a slow
profile shows its skeleton, which has none, first). It
runs in the `375px` and `820px` projects only and shows as skipped in the
others. A new route of that kind goes into its `CASES`.

`first-question.spec.ts` guards the first-question offer a new account gets
after sign-up (the Ask Socrates pop-up opening by itself): its button is on
screen without scrolling at every width, on /companies and on the profile
with the site's longest company name, and a reload does not show it again.
It runs as a stand-in member: `/auth/me/` is answered in the spec, public
GETs go out with no Authorization header, anything else is aborted, and the
button is never tapped.

`dashboard.spec.ts` (2026-11-28) loads /dashboard signed in, the same way,
with the daily briefing answered from a fixed payload (the site's longest
company name, a card with no close for the session, five JMI indexes, movers
both ways): nothing escapes the viewport, every index chip stays inside its
strip (at 320px two had run 8px past it before they wrapped, 2026-11-24), and
the "No close" card says so. Until then the suite saw /dashboard signed out
only.

`home-hero.spec.ts` and `capabilities.spec.ts` (2026-12-01, from that day's
hand checks). The first holds the phone hero's Socrates pair centred below
640px: the space left of Socrates and right of the longest line beside him
(the beta pill, its line, the headline, measured from their line boxes)
within 4px of each other off centre, the headline on two lines at most, and
nothing in the hero past the screen; it skips at 640px and wider. The second
holds the phone header's "See what Socrates can do": a 44px target clear of
the logo and the menu trigger, a tap that opens the pop-up on his
capabilities with no chat request (aborted and counted) and the box not
focused, Ctrl+K afterwards opening the plain pop-up, and no button on
/ask-socrates. The desktop row between 1024 and 1279px is past the suite's
widest project and is not covered.

**Overlap.** `touch-targets.spec.ts` also fails when two of the targets it
measures (`button`, `a[href]`, not inline) overlap by more than 1px in both
directions. On 2026-11-03 the homepage hero's "Ask Socrates →" label ran 6px
under the first question chip with both at full height, so the size checks
passed. A target nested inside another is not a pair; boxes are clipped to
any ancestor that clips its overflow (a collapsed panel, a scroller);
anything hidden, transparent or `pointer-events: none` is skipped; and a
`position: fixed` layer is compared only with targets in the same layer,
because what a floating control passes over depends on the scroll position.
The launcher spec covers the one floating control that matters.

**The launcher spec and projects.** The scroll sweep runs at each project's
viewport. The other sizes from the 2026-11-04 checks (360x740, 375x812,
430x932, 844x390, 1024x768, 1280x800, 1280x900), the rotation and the focus
checks set their own viewport, so they run in the `375px` project only and
show as skipped in the others; `--project=320px` alone does not run them.

## Two traps worth knowing

**`scrollWidth` does not detect overflow on this site.** `globals.css` sets
`body { overflow-x: clip }` as a backstop, which suppresses `scrollWidth`
growth — the document reports a tidy 375px while an element sits hundreds of
pixels off-screen. That is how the `/metals` metal selector (660px, ten buttons
in a non-wrapping row) survived a full static review and three deploys.
`findEscapees()` in `helpers.ts` measures per-element geometry instead, and
skips anything inside a container that scrolls or clips on purpose.

**`networkidle` never fires on `/properties`.** It holds a WebSocket open.
`visit()` waits on DOM readiness plus a short settle instead. Do not "fix" it
back to `networkidle`.

## Timeouts that are bandwidth, not the deploy

Scattered 30s timeouts on different pages from one run to the next are the
local link, not the site. On 2026-11-02 a run over a 665 KB/s connection
failed 8 to 28 tests depending on the attempt; the same suite with
`--workers 1` passed 236/236. Re-run with `--workers 1` before reading
anything into them.

How to tell them from a real failure:

- **Bandwidth:** a timeout on page load or navigation (`page.goto`,
  `waitForLoadState`, "Test timeout of 30000ms exceeded" inside `visit()`),
  on a different page each run, and gone at `--workers 1`.
- **Defect:** an `expect` that fails with a measured value (a width, a box, a
  list of elements), on the same element every run, at any worker count.

## Adding an exception

`touch-targets.spec.ts` has an `ALLOWED` list. Every entry carries a reason.
Keep it short and argued — an entry there is a decision, not a snooze button.

## Analytics are blocked

`helpers.visit()` calls `blockAnalytics()` before every navigation, aborting
requests to googletagmanager, google-analytics, doubleclick and googleadservices.

This matters because the suite is meant to be pointed at production. A run on
2026-08-24 added ~1,000 sessions to GA4 from a single IP — mobile Safari, ~4
second sessions, 0% engagement, walking `PUBLIC_ROUTES` in order. That was 94%
of the week's traffic and it landed mid paid-ads test, so both conversion rate
and channel mix were unreadable until it was traced.

If you add a spec, navigate through `visit()`. A bare `page.goto()` bypasses
the block and starts polluting again silently.

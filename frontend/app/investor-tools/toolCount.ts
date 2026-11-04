/**
 * The number of available investor tools, for components that print the
 * count and nothing else from the registry (FreeAccountCTA, PlatformMap).
 * Importing `tools.ts` for it put ~22 KB of descriptions, icons and Socrates
 * prompts into those bundles.
 *
 * A literal, so it cannot follow the registry by itself: `tools.ts` throws
 * on the server when the two disagree, and the build prerenders
 * /investor-tools, so a tool added or retired without this number fails
 * `next build` (the browser only logs it).
 */
export const AVAILABLE_TOOL_COUNT = 21;

/**
 * Is `href` a same-origin path? Used wherever a link from data (a Socrates
 * answer, an Evidence source, a Core Shack dossier row) decides between
 * `next/link` and a new-tab anchor.
 *
 * `startsWith("/")` alone passed `//evil.example/...`, which browsers read as
 * a protocol-relative URL to ANOTHER host — rendered through `next/link`
 * without `rel="noopener noreferrer"`.
 */
export function isInternalHref(href: string): boolean {
  if (!href.startsWith("/") || href.startsWith("//")) return false;
  // A backslash is a slash to the URL parser ("/\\evil.example").
  if (href.startsWith("/\\")) return false;
  if (typeof window !== "undefined") {
    try {
      return (
        new URL(href, window.location.origin).origin === window.location.origin
      );
    } catch {
      return false;
    }
  }
  return true;
}

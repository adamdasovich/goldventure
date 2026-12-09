/**
 * Meta descriptions of 120 to 160 characters (2026-12-08).
 *
 * Bing Webmaster Tools reported "Meta descriptions on many pages are too
 * short" and publishes no threshold; third-party guidance is 120 to 160,
 * and both engines cut a snippet near 160. A sample of the sitemap that day
 * (about ten pages a template) had glossary terms at a median of 106
 * characters, service firms at 57 to 138, insider pages at 110 to 132 and a
 * company profile without projects at 108; reports, guides, indexes and the
 * commodity pages were all 150 or more.
 *
 * `fitDescription` takes a lead and further sentences, every one of them
 * true of the page, and adds them in order while the text is short of
 * DESCRIPTION_MIN and the next one still fits under DESCRIPTION_MAX. An
 * entry that is a list is a set of alternatives, longest-preferred: the
 * first that fits is taken. Nothing is cut mid-word and nothing is padded
 * with filler: a page with nothing more to say stays short.
 *
 * No imports, so tests/unit/metaDescription.test.mjs can load it as is.
 */

export const DESCRIPTION_MIN = 120;
export const DESCRIPTION_MAX = 160;
/** A title past about 70 characters is cut on the results page. 28 of 308
 *  titles checked on 2026-12-08 were longer, 23 of them published Socrates
 *  answers, whose " · Ask Socrates" was the part that fell off. */
export const TITLE_MAX = 70;

type Piece = string | null | undefined | false;

const squash = (s: string) => s.replace(/\s+/g, " ").trim();

/** The text with a full stop added when it ends on none (a tagline). */
export function endSentence(text: string | null | undefined): string {
  const s = squash(text || "");
  if (!s) return "";
  return /[.!?…)"”]$/.test(s) ? s : `${s}.`;
}

/** The first sentence of a paragraph, or "" when it has none under the
 *  maximum (a sentence ends at . ! or ? followed by a space and a capital
 *  or a digit, so "U.S." and "0.5 g/t" do not end one). */
export function firstSentence(text: string | null | undefined): string {
  const s = squash(text || "");
  if (!s) return "";
  const m = s.match(/^.+?[.!?](?=\s+["“(]?[A-Z0-9])/);
  const first = m ? m[0] : s;
  return first.length <= DESCRIPTION_MAX ? endSentence(first) : "";
}

export function fitDescription(
  lead: string,
  more: (Piece | Piece[])[],
): string {
  let out = squash(lead);
  for (const entry of more) {
    if (out.length >= DESCRIPTION_MIN) break;
    const options = (Array.isArray(entry) ? entry : [entry])
      .map((o) => (o ? squash(o) : ""))
      .filter(Boolean);
    for (const add of options) {
      const next = `${out} ${add}`;
      if (next.length <= DESCRIPTION_MAX) {
        out = next;
        break;
      }
    }
  }
  return out;
}

/** The text whole when it fits `max`, else cut at the last word that fits
 *  with "…" (the "…" counted in `max`), a trailing comma, colon, dash or
 *  connective's punctuation taken off first. */
export function cutAtWord(text: string, max: number): string {
  const s = squash(text);
  if (s.length <= max) return s;
  const room = s.slice(0, max - 1);
  const space = room.lastIndexOf(" ");
  const cut = space > max / 3 ? room.slice(0, space) : room;
  return `${cut.replace(/[\s,;:—–-]+$/, "")}…`;
}

/** A project page's title within TITLE_MAX (2026-12-08). `named` is the
 *  project as the page names it ("Rowan Property Gold Project"), `ticker`
 *  the listing line or "", `place` the verified province or "". With a
 *  place, "<project>, <place> – <company> (<ticker>)" and the same without
 *  the ticker come first, then both with the company's legal form left out
 *  (2026-12-09). Then "<project> – <company> (<ticker>)", then
 *  without the ticker; then both again with the name's bracketed part left
 *  out ("Caber Complex (Matagami Mining Camp) Zinc Project"); then the name
 *  alone; last, the name without brackets cut at a word. Of 658 project
 *  pages read on 2026-12-08 two ran past 70 (93 and 76: the name alone had
 *  no limit) and six had dropped the company for a bracket. */
export function projectTitle(
  named: string,
  company: string,
  ticker: string,
  place = "",
): string {
  const full = squash(named);
  const bare = squash(full.replace(/\s*\([^)]*\)/g, ""));
  const firm = squash(company);
  const listed = ticker ? ` (${squash(ticker)})` : "";
  // The verified province after the name (SEO plan, 2026-12-09: searchers
  // type the place, "plata yukon"), kept before the ticker is.
  const at = place ? `, ${squash(place)}` : "";
  const options: string[] = [];
  if (at) {
    options.push(`${full}${at} – ${firm}${listed}`, `${full}${at} – ${firm}`);
    if (bare && bare !== full)
      options.push(`${bare}${at} – ${firm}${listed}`, `${bare}${at} – ${firm}`);
    // The company without its legal form before the place is given up
    // (2026-12-09: of 691 verified projects 55 lost the province to the
    // 70 characters, 23 of them in British Columbia; 30 keep it this way).
    const short = withoutLegalForm(firm);
    if (short && short !== firm) {
      options.push(
        `${full}${at} – ${short}${listed}`,
        `${full}${at} – ${short}`,
      );
      if (bare && bare !== full)
        options.push(
          `${bare}${at} – ${short}${listed}`,
          `${bare}${at} – ${short}`,
        );
    }
  }
  options.push(`${full} – ${firm}${listed}`, `${full} – ${firm}`);
  if (bare && bare !== full) {
    options.push(`${bare} – ${firm}${listed}`, `${bare} – ${firm}`);
  }
  if (at) options.push(`${full}${at}`);
  options.push(full);
  return (
    options.find((t) => t.length <= TITLE_MAX) ??
    cutAtWord(bare || full, TITLE_MAX)
  );
}

/** "Prospect Ridge Resources Corp." as "Prospect Ridge Resources": a legal
 *  form at the end of a company's name, for a title that has no room. */
export function withoutLegalForm(name: string): string {
  return squash(name).replace(
    /[,\s]+(inc\.?|corp\.?|corporation|ltd\.?|limited|plc|pty\.? ltd\.?|pty limited|llc)$/i,
    "",
  );
}

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

/** "2024-03-05" (or a timestamp starting so) as "March 2024"; "" otherwise.
 *  Read from the string, so no time zone moves the month. */
export function monthYear(iso: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})/.exec(iso || "");
  if (!m) return "";
  const month = Number(m[2]);
  return month >= 1 && month <= 12 ? `${MONTHS[month - 1]} ${m[1]}` : "";
}

/** "Filings from March 2024 to November 2026." / "Filings from November
 *  2026." for one month; "" without dates. `noun` names what is dated. */
export function dateSpan(
  noun: string,
  first: string | null | undefined,
  last: string | null | undefined,
): string {
  const a = monthYear(first);
  const b = monthYear(last);
  if (!a && !b) return "";
  if (!a || !b || a === b) return `${noun} from ${b || a}.`;
  return `${noun} from ${a} to ${b}.`;
}

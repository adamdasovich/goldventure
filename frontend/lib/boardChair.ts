/**
 * Whether a person's title makes them the chair of the board, for ordering the
 * Board of Directors section on the Management tab.
 *
 * Not a vice-chair, and not the chair of a committee, which a title says by
 * linking the chair to it: "Chair of the Audit & Risk Committee", "Audit
 * Committee Chair", "Director (Chair, Audit Committee)", "Chair - Audit
 * Committee", "Chair Audit Committee". A committee further on is a seat the
 * chair also holds ("Chairman and Audit Committee Member", "Chair, Director
 * and Member of the Audit Committee"), so the chair is the board's.
 *
 * tests/unit/boardChair.test.mjs holds the titles; run `npm run test:unit`.
 */

const CHAIR = /\b(?:chair(?:man|woman|person)?|pr[ée]sidente? du conseil)\b/gi;
// A word of a phrase: one that ends in a separator ends the phrase.
const WORD = String.raw`[^\s,;:|]+`;
// One word may sit between ("Vice Executive Chairman", "Audit Committee
// Executive Chairman"), but not a phrase end ("Vice President, Chairman") nor
// a conjunction ("Audit Committee and Chairman").
const VICE_BEFORE = new RegExp(String.raw`\bvice[\s-]+(?:${WORD}\s+)?$`, "i");
const COMMITTEE_BEFORE = new RegExp(
  String.raw`\b(?:commit|comit)[^\s,;:|]*\s+(?:(?!(?:and|et)\b)${WORD}\s+)?$`,
  "i",
);
const OF_THE_BOARD_AFTER = /^\s+of\s+(?:the\s+)?board(?!['’]s)\b/i;
// How a chair is linked to the committee that follows: "of", a separator, or
// the committee's own words right after ("Chair Audit Committee").
const LINKED_AFTER = new RegExp(
  String.raw`^(?:\s+(?:of|du|de)\b|\s*[,:(–—|/•-]|\s+(?:(?!(?:and|et|&)\b)${WORD}\s+){0,3}?(?:commit|comit))`,
  "i",
);
// Where the chair's own phrase ends: a semicolon, or the next role ("…,
// Director", "… and Member of …", "… et membre du …"). A comma or "and" inside
// a committee's name ("Compensation, Nominating and Governance Committee")
// does not end it.
const PHRASE_END =
  /;|(?:,|\s(?:and|&|et))\s+(?=(?:member|membre|chief|ceo|cfo|coo|president|officer|founder|interim|secretary|treasurer|lead\s+director|independent\s+director|director|directeur|directrice|administrat\w*|pr[ée]sident\w*|chef)\b)/i;
const COMMITTEE = /commit|comit/i;
const MEMBER = /\b(?:members?|membre)\b/i;

export function chairsTheBoard(title: string): boolean {
  for (const m of title.matchAll(CHAIR)) {
    const at = m.index ?? 0;
    const before = title.slice(0, at);
    const after = title.slice(at + m[0].length);
    if (VICE_BEFORE.test(before) || COMMITTEE_BEFORE.test(before)) continue;
    if (OF_THE_BOARD_AFTER.test(after) || !LINKED_AFTER.test(after))
      return true;
    const end = after.search(PHRASE_END);
    const phrase = end < 0 ? after : after.slice(0, end);
    // "(Audit Committee Member)" sits on the committee; it does not chair it.
    if (COMMITTEE.test(phrase) && !MEMBER.test(phrase)) continue;
    return true;
  }
  return false;
}

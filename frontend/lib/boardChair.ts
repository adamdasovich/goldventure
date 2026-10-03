/**
 * Whether a person's title makes them the chair of the board, for ordering the
 * Board of Directors section on the Management tab.
 *
 * Not a vice-chair (nor a deputy, honorary or emeritus one), and not the chair
 * of a committee, which a title says by linking the chair to it: "Chair of the
 * Audit & Risk Committee", "Audit Committee Chair", "Audit Chair", "Director
 * (Chair, Audit Committee)", "Chair - Audit Committee", "Chair Audit
 * Committee". A committee further on is a seat the chair also holds ("Chairman
 * and Audit Committee Member", "Chair, Director and Member of the Audit
 * Committee"), so the chair is the board's. Roles are joined by "and", "&",
 * "|", "/", a bullet or a comma.
 *
 * tests/unit/boardChair.test.mjs holds the titles; run `npm run test:unit`.
 */

const CHAIR = /\b(?:chair(?:man|woman|person)?|pr[ée]sidente? du conseil)\b/gi;
// A word of a phrase: one that ends in a separator ends the phrase. A
// conjunction ("and", "et", "&") is not a word of the committee's name.
const WORD = String.raw`[^\s,;:|]+`;
const NOT_A_JOIN = String.raw`(?!(?:and|et|&|/|•)\s)`;
// One word may sit between ("Vice Executive Chairman", "Audit Committee
// Executive Chairman"), but not a phrase end ("Vice President, Chairman") nor
// a join ("Audit Committee and Chairman", "Audit Committee & Chairman").
const NOT_THE_CHAIR = String.raw`(?:vice|deputy|honorary|emeritus|associate|assistant)`;
const VICE_BEFORE = new RegExp(
  String.raw`\b${NOT_THE_CHAIR}[\s-]+(?:${WORD}\s+)?$`,
  "i",
);
const COMMITTEE_BEFORE = new RegExp(
  String.raw`\b(?:commit|comit)[^\s,;:|]*\s+(?:${NOT_A_JOIN}${WORD}\s+)?$`,
  "i",
);
// "Audit Chair", "Compensation Chair": the committee is the first word.
const NAMED_COMMITTEE_BEFORE =
  /\b(?:audit|compensation|nominating|governance|technical|sustainability|esg|hse|safety|risk|remuneration|finance|disclosure)\s+$/i;
const OF_THE_BOARD_AFTER = /^\s+of\s+(?:the\s+)?board(?!['’]s)\b/i;
// How a chair is linked to the committee that follows: "of", a separator, or
// the committee's own words right after ("Chair Audit Committee").
const LINKED_AFTER = new RegExp(
  String.raw`^(?:\s+(?:of|du|de)\b|\s*[,:(–—|/•-]|\s+(?:${NOT_A_JOIN}${WORD}\s+){0,3}?(?:commit|comit))`,
  "i",
);
// Where the chair's own phrase ends: a semicolon, a spaced "|", "/" or bullet,
// or the next role ("…, Director", "… and Member of …", "… et membre du …",
// "… & Chair of …"). A comma or "and" inside a committee's name
// ("Compensation, Nominating and Governance Committee") does not end it.
const PHRASE_END =
  /;|\s[|/•]\s|(?:,|\s(?:and|&|et))\s+(?=(?:member|membre|chair|chief|ceo|cfo|coo|president|officer|founder|interim|secretary|treasurer|lead\s+director|independent\s+director|director|directeur|directrice|administrat\w*|pr[ée]sident\w*|chef)\b)/i;
const LEADING_LINK = /^\s*[,:(–—|/•-]\s*/;
const CHAIR_START = /^(?:chair|pr[ée]sidente? du conseil)/i;
const COMMITTEE = /commit|comit/i;
const MEMBER = /\b(?:members?|membre)\b/i;

export function chairsTheBoard(title: string): boolean {
  for (const m of title.matchAll(CHAIR)) {
    const at = m.index ?? 0;
    const before = title.slice(0, at);
    const after = title.slice(at + m[0].length);
    if (
      VICE_BEFORE.test(before) ||
      COMMITTEE_BEFORE.test(before) ||
      NAMED_COMMITTEE_BEFORE.test(before) ||
      /^\s+emeritus\b/i.test(after)
    )
      continue;
    if (OF_THE_BOARD_AFTER.test(after) || !LINKED_AFTER.test(after))
      return true;
    // The link itself ("|", ",", "(") is not the end of the phrase; a second
    // chair after it ("Chairman | Chair of the Audit Committee") leaves this
    // one chairing nothing but the board.
    const rest = after.replace(LEADING_LINK, "");
    if (CHAIR_START.test(rest)) return true;
    const end = rest.search(PHRASE_END);
    const phrase = end < 0 ? rest : rest.slice(0, end);
    // "(Audit Committee Member)" sits on the committee; it does not chair it.
    if (COMMITTEE.test(phrase) && !MEMBER.test(phrase)) continue;
    return true;
  }
  return false;
}

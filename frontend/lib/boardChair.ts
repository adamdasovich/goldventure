/**
 * Whether a person's title makes them the chair of the board, for ordering the
 * Board of Directors section on the Management tab.
 *
 * Not a vice-chair (nor a deputy, honorary or emeritus one), and not the chair
 * of a committee or of an advisory board, which a title says by linking the
 * chair to it: "Chair of the Audit & Risk Committee", "Audit Committee Chair",
 * "Audit Chair", "Director (Chair, Audit Committee)", "Chair - Audit
 * Committee", "Chair Audit Committee", "Chair of the Advisory Board". A
 * committee further on in the title is another seat the same person holds
 * ("Chairman and Audit Committee Member", "Chairman, Audit Committee Chair",
 * "Chair, Director and Member of the Audit Committee"), so the chair is the
 * board's. Roles are joined by "and", "&", "|", "/", a bullet, a comma or a
 * semicolon.
 *
 * tests/unit/boardChair.test.mjs holds the titles; run `npm run test:unit`.
 */

// "Président du conseil consultatif" chairs the advisory board, not the board.
const CHAIR_WORD = String.raw`(?:chair(?:man|woman|person)?|pr[ée]sidente? du conseil(?!\s+consultatif))`;
const CHAIR = new RegExp(String.raw`\b${CHAIR_WORD}\b`, "gi");
// A word of a phrase: one that ends in a separator ends the phrase. A
// conjunction ("and", "et", "&", "/", a bullet) is not a word of the name.
const WORD = String.raw`[^\s,;:|]+`;
const NOT_A_JOIN = String.raw`(?!(?:and|et|&|/|•)\s)`;
// A body whose chair is not the board's: a committee, or an advisory board.
const BODY = String.raw`(?:commit|comit|advisory\s+(?:board|committee|council)|conseil\s+consultatif)`;
// One word may sit between ("Vice Executive Chairman", "Audit Committee
// Executive Chairman"), but not a phrase end ("Vice President, Chairman") nor
// a join ("Audit Committee and Chairman", "Audit Committee & Chairman").
// "Vice-Chairman" is hyphenated, so it is not a word before the chair (below).
const VICE_BEFORE = new RegExp(String.raw`\bvice[\s-]+(?:${WORD}\s+)?$`, "i");
const BODY_BEFORE = new RegExp(
  String.raw`\b${BODY}[^\s,;:|]*:?\s+(?:${NOT_A_JOIN}${WORD}\s+)?$`,
  "i",
);
// "Audit Chair", "Compensation Chair", "Reserves Chair": the committee is the
// one word before, when that word is not a way of being the board's chair
// ("Executive Chairman", "Co-Chair"); nor is "Deputy", "Honorary" or
// "Emeritus" one.
const CHAIR_MODIFIER =
  /^(?:executive|non-executive|non|independent|interim|acting|board|co|lead|founding|group|company|corporate|former|current|incoming|outgoing|new|elected|appointed|first|the|as|and|et|&|or|to|a|an|its|our|of|du|de|la|le)$/i;
const WORD_BEFORE = /(?:^|[\s,;:|(/•–—-])([^\s,;:|(/•–—-]+)\s+$/;
// How a chair is linked to the body that follows: "of", a separator, or the
// body's own words right after ("Chair Audit Committee").
const LINKED_AFTER = new RegExp(
  String.raw`^(?:\s+(?:of|du|de)\b|\s*[,:(–—|/•-]|\s+(?:${NOT_A_JOIN}${WORD}\s+){0,3}?${BODY})`,
  "i",
);
// Where the chair's own phrase ends: a semicolon, a spaced "|", "/" or bullet,
// or the next role ("…, Director", "… and Member of …", "… et membre du …",
// "… & Chair of …"). A comma or "and" inside a committee's name
// ("Compensation, Nominating and Governance Committee") does not end it.
const PHRASE_END =
  /;|\s[|/•]\s|(?:,|\s(?:and|&|et))\s+(?=(?:member|membre|chair|chief|ceo|cfo|coo|president|officer|founder|interim|secretary|treasurer|lead\s+director|independent\s+director|director|directeur|directrice|administrat\w*|pr[ée]sident\w*|chef)\b)/i;
const LEADING_LINK = /^\s*[,:(–—|/•-]\s*/;
const CHAIR_START = new RegExp(String.raw`^${CHAIR_WORD}`, "i");
const IN_PHRASE = new RegExp(String.raw`\b${BODY}`, "i");
// The body in the phrase is chaired by the NEXT role ("Chairman, Audit
// Committee Chair"), or only sat on ("(Audit Committee Member)"): this chair
// is the board's.
const ANOTHER_SEAT = new RegExp(
  String.raw`\b${BODY}\S*\s+(?:\S+\s+)?(?:${CHAIR_WORD}|members?|membre)\b`,
  "i",
);

export function chairsTheBoard(title: string): boolean {
  for (const m of title.matchAll(CHAIR)) {
    const at = m.index ?? 0;
    const before = title.slice(0, at);
    const after = title.slice(at + m[0].length);
    const word = WORD_BEFORE.exec(before)?.[1];
    if (
      VICE_BEFORE.test(before) ||
      BODY_BEFORE.test(before) ||
      (word !== undefined && !CHAIR_MODIFIER.test(word)) ||
      /^\s+emerit[au]s?\b/i.test(after)
    )
      continue;
    if (!LINKED_AFTER.test(after)) return true;
    // The link itself ("|", ",", "(") is not the end of the phrase; a second
    // chair right after it leaves this one chairing nothing but the board.
    const rest = after.replace(LEADING_LINK, "");
    if (CHAIR_START.test(rest)) return true;
    const end = rest.search(PHRASE_END);
    const phrase = end < 0 ? rest : rest.slice(0, end);
    if (IN_PHRASE.test(phrase) && !ANOTHER_SEAT.test(phrase)) continue;
    return true;
  }
  return false;
}

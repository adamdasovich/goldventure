/**
 * Serialise structured data for an `application/ld+json` script block.
 *
 * `JSON.stringify` alone is not safe inside `<script>`: a literal `</script>`
 * in any string value (a company description, a user-typed question, a
 * scraped headline) ends the block and the rest of the value is parsed as
 * HTML. Escaping `<` as the six characters `<` keeps the JSON identical
 * once parsed and removes the only sequence that can close the element.
 * U+2028/U+2029 are line terminators in older JavaScript parsers but valid
 * in JSON, so they are escaped the same way.
 *
 * Two traps, both hit on 2026-10-31. The replacement strings carry a doubled
 * backslash on purpose: `"<"` in TypeScript source IS the `<`
 * character, and the first version of this helper replaced `<` with itself.
 * And the two separators are built with `fromCharCode` because Prettier
 * rewrites a ` ` escape inside a regex literal into the raw character,
 * which is a line terminator and therefore a syntax error in a regex.
 */
const LINE_SEPARATOR = String.fromCharCode(0x2028);
const PARAGRAPH_SEPARATOR = String.fromCharCode(0x2029);

export function jsonLd(data: unknown): string {
  return JSON.stringify(data)
    .replace(/</g, "\\u003c")
    .split(LINE_SEPARATOR)
    .join("\\u2028")
    .split(PARAGRAPH_SEPARATOR)
    .join("\\u2029");
}

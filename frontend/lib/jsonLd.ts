/**
 * Serialise structured data for an `application/ld+json` script block.
 *
 * `JSON.stringify` alone is not safe inside `<script>`: a literal `</script>`
 * in any string value (a company description, a user-typed question, a
 * scraped headline) ends the block and the rest of the value is parsed as
 * HTML. Escaping `<` as `\u003c` keeps the JSON identical once parsed and
 * removes the only sequence that can close the element. U+2028/U+2029 are
 * line terminators in older JavaScript parsers but valid in JSON.
 */
export function jsonLd(data: unknown): string {
  return JSON.stringify(data)
    .replace(/</g, "\u003c")
    .replace(/\u2028/g, "\u2028")
    .replace(/\u2029/g, "\u2029");
}

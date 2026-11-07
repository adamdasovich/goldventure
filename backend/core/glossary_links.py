"""
Links into the glossary, and the anchor the frontend gives each term.

The glossary's category pages are addressed by slug, not by the database key
(frontend/lib/glossaryCategories.ts maps `apiCategory` -> `slug`; keep the two
in step). A link built from the key 404'd for every category but geology
(found 2026-11-07). A term with expanded text has a page of its own at
/glossary/<anchor>; every term sits on its category page under #<anchor>.

No Django imports: the chat prompt module and the importer both use this.
"""

import re
from typing import Optional

GLOSSARY_CATEGORY_SLUGS = {
    "reporting": "resource-reporting",
    "geology": "geology",
    "operations": "mining-operations",
    "finance": "mining-finance",
    "general": "metals-and-materials",
    "regulatory": "regulation-and-standards",
}

_NON_ANCHOR = re.compile(r"[^a-z0-9]+")


def term_anchor(term: str) -> str:
    """termAnchor() in glossaryCategories.ts: "Grade (g/t)" -> "grade-g-t"."""
    return _NON_ANCHOR.sub("-", (term or "").lower()).strip("-")


def glossary_term_href(term: str, category: Optional[str], has_page: bool = False) -> str:
    """The term's own page when it has one, else the term on its category
    page. An unknown category links the glossary."""
    anchor = term_anchor(term)
    if has_page and anchor:
        return f"/glossary/{anchor}"
    slug = GLOSSARY_CATEGORY_SLUGS.get((category or "").strip().lower())
    if not slug:
        return "/glossary"
    return f"/glossary/category/{slug}#{anchor}" if anchor else f"/glossary/category/{slug}"

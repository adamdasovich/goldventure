"""
Import the site's written pages into the Guide table and the guide_chunks
ChromaDB collection, so the AI assistant can search, quote and link to them,
and copy the glossary's expanded term text onto GlossaryTerm.

The pages are authored in Next.js and the frontend stays authoritative. This
command fetches each *rendered* page from the live site, keeps the <article>
body (falling back to <main>, then <body>), strips nav, footer, scripts and
the related-resources blocks, and upserts the plain text.

Which pages (Guide.kind says which a row is):

    guide        every /guides/<slug> in sitemap.xml, plus EXTRA_GUIDE_PATHS
    tool         the /investor-tools catalogue and every /investor-tools/<slug>
                 in sitemap.xml (each tool's help text, not the tool itself)
    methodology  /indexes/methodology
    product      pricing, the platform tour, about, feature explainers
    faq          the explainers and FAQs on the boards (insiders, financings)
    policy       /privacy

Until 2026-11-07 only the guides came in, and Socrates could not answer how
the index is built, what a tool does or what a plan includes. Pages that mix
live data with their explanation (a board, a tool) are read only where the
markup carries `data-socrates-content`, and are skipped when no element does:
a removed marker must never import today's rows as if they were prose.

Glossary: after the pages, the expanded text of each term (summary, why it
matters, in practice, pitfall, see also; frontend/lib/glossaryTermExtras.ts,
published by the build as /glossary-extras.json) is copied onto the matching
GlossaryTerm by anchor. A term the file no longer lists has its copy cleared.

Embedding only runs for a page whose text hash changed, so re-running after
every deploy is cheap.

Usage
-----
    python manage.py import_guides                 # every page, then the glossary
    python manage.py import_guides --slug gold-grade-explained
    python manage.py import_guides --dry-run       # fetch + parse, write nothing
    python manage.py import_guides --force         # re-embed even if unchanged
    python manage.py import_guides --no-glossary   # pages only
    python manage.py import_guides --base-url http://127.0.0.1:3000   # local frontend

A page that drops out of the lists is left in place with is_active=False so
its rows stay auditable; if the sitemap itself cannot be fetched, the pages
already in the table are re-imported and nothing is deactivated.

This runs automatically: frontend/deploy.sh calls it after every successful
frontend deploy, and Celery beat runs it nightly (import-guides-daily) as a
safety net for deploys that bypass the script.
"""

import hashlib
import re
from typing import Dict, NamedTuple, Optional
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import Guide

DEFAULT_BASE_URL = "https://juniorminingintelligence.com"

# Sitemap paths that are guides: /guides/<one segment>, nothing deeper and
# not the /guides index itself.
_GUIDE_PATH = re.compile(r"^/guides/([a-z0-9][a-z0-9\-]*)/?$")

# Sitemap paths that are investor tools: each page's help text, read from its
# marked sections only (the interactive tool is left out).
_TOOL_PATH = re.compile(r"^/investor-tools/([a-z0-9][a-z0-9\-]*)/?$")

# Guides that live outside /guides/. Path -> slug.
EXTRA_GUIDE_PATHS = {
    "/financial-hub/subscription-agreements-guide": "subscription-agreements-guide",
}

# The site's other written pages, listed whether or not the sitemap carries
# them (/pricing is out of it during the beta). Path -> (slug, kind, marked).
# `marked`: only the elements carrying data-socrates-content are read.
SITE_PAGES = {
    "/indexes/methodology": ("jmi-index-methodology", "methodology", False),
    "/investor-tools": ("investor-tools", "tool", False),
    "/pricing": ("pricing", "product", False),
    "/platform": ("platform-tour", "product", False),
    "/about": ("about", "product", False),
    "/daily-briefing": ("daily-briefing", "product", False),
    # Not /data-exports: its body renders on the client (0 characters in the
    # served HTML on 2026-11-07), and /guides/data-exports covers it.
    "/insiders": ("insiders-how-to-read", "faq", True),
    "/open-financings": ("open-financings-explained", "faq", True),
    "/closed-financings": ("closed-financings-explained", "faq", True),
    "/privacy": ("privacy-policy", "policy", False),
    # The paid placement and the media kit. Without them Socrates told a
    # reader the Core Shack "isn't a feature of Junior Mining Intelligence"
    # (dialogue 124, read 2026-11-23).
    "/core-shack": ("core-shack", "product", False),
    "/advertise": ("advertise", "product", False),
}

MARKER = "data-socrates-content"

# Less text than this means the page layout changed and the extractor found
# the wrong root. A listed site page may be short by design: during the beta
# /pricing is a 77-word notice that everything is free, which is the answer.
MIN_BODY_CHARS = 500
MIN_SITE_PAGE_CHARS = 200

# The glossary's expanded term text, as the frontend build publishes it.
GLOSSARY_EXTRAS_PATH = "/glossary-extras.json"
GLOSSARY_EXTRA_FIELDS = {
    # JSON key -> GlossaryTerm field
    "summary": "summary",
    "whyItMatters": "why_it_matters",
    "inPractice": "in_practice",
    "pitfall": "pitfall",
    "dryLine": "dry_line",
}


class PageSpec(NamedTuple):
    slug: str
    kind: str
    marked: bool


def page_spec(path: str, slug: str, kind: str = "guide") -> PageSpec:
    """The spec for a path, whichever list it came from."""
    if path in SITE_PAGES:
        return PageSpec(*SITE_PAGES[path])
    if _TOOL_PATH.match(path):
        return PageSpec(slug, "tool", True)
    return PageSpec(slug, kind, False)


def discover_guide_paths(session: requests.Session, base_url: str, stderr=None) -> Optional[Dict[str, PageSpec]]:
    """
    Path -> PageSpec for every guide and tool page the sitemap lists, plus
    EXTRA_GUIDE_PATHS and SITE_PAGES.

    Returns None when the sitemap cannot be fetched or parsed, so the caller
    can fall back to the pages already in the table rather than treating an
    outage as "every page was removed".
    """
    from core.sitemap_read import SITEMAP_PATH, SitemapError, expand

    def get(path: str) -> str:
        resp = session.get(base_url.rstrip("/") + path, timeout=30)
        resp.raise_for_status()
        return resp.text

    # /sitemap.xml is an index of one sitemap per template since 2026-12-11.
    try:
        xml = expand(get(SITEMAP_PATH), get)
    except (requests.RequestException, SitemapError) as exc:
        if stderr:
            stderr.write(f"  sitemap fetch failed ({exc}); using the pages already imported")
        return None

    paths: Dict[str, PageSpec] = {}
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
        path = "/" + urlparse(loc).path.strip("/")
        guide = _GUIDE_PATH.match(path)
        if guide:
            paths[path] = PageSpec(guide.group(1), "guide", False)
            continue
        tool = _TOOL_PATH.match(path)
        if tool:
            paths[path] = PageSpec(f"tool-{tool.group(1)}", "tool", True)
    if not any(spec.kind == "guide" for spec in paths.values()):
        if stderr:
            stderr.write("  sitemap had no /guides/* entries; using the pages already imported")
        return None
    for path, slug in EXTRA_GUIDE_PATHS.items():
        paths[path] = PageSpec(slug, "guide", False)
    for path, spec in SITE_PAGES.items():
        paths[path] = PageSpec(*spec)
    return paths

# Section headings that are site furniture rather than guide content. Their
# whole section is dropped so "Keep going" cross-link lists and CTA blocks do
# not get embedded as if they were explanatory text.
_FURNITURE_HEADINGS = {
    "keep going", "related", "related resources", "related guides", "related tools",
    "put this to work", "next steps", "start exploring", "explore the platform",
    "on this page", "in this guide", "table of contents",
}

_WS = re.compile(r"[ \t\u00a0]+")  # u00a0: the non-breaking spaces in the pages
_BLANKS = re.compile(r"\n{3,}")
_NON_WORD = re.compile(r"[^a-z0-9 ]+")

# A section shorter than this is a call-to-action card ("See the raises that
# are open", "From reading to doing"), not explanatory text.
MIN_SECTION_WORDS = 25


def _is_furniture(heading: str) -> bool:
    # "📑 Table of Contents" must match "table of contents".
    return _NON_WORD.sub("", heading.lower()).strip() in _FURNITURE_HEADINGS


def _clean(text: str) -> str:
    text = _WS.sub(" ", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    return _BLANKS.sub("\n\n", text).strip()


def extract_guide(html: str, page_url: str, marked: bool = False) -> dict:
    """
    Pull title, description, ordered sections and body text out of one page.

    Sections are split on h2 within the article; text before the first h2 is
    kept as an untitled lead section, so the "30-second answer" style openers
    survive. With `marked`, only the elements carrying data-socrates-content
    are read, in page order; a page with none comes back empty.
    Returns {'title', 'description', 'sections', 'body_text'}.
    """
    soup = BeautifulSoup(html, "html.parser")

    title_tag = soup.find("h1")
    # An h1 in two parts is a renamed tool's (2026-12-04): its name, then the
    # literal name on a second line. The title carries both, as the site
    # writes them in a sentence: "Skin in the Round (Insider Placement
    # Tracker)". Run together they read as one name.
    # Only the layout's own second line counts (a span set as a block): any
    # other heading in two pieces is one name and is joined as before.
    parts = list(title_tag.stripped_strings) if title_tag else []
    second_line = title_tag.find("span", class_="block") if title_tag else None
    if second_line is not None and len(parts) == 2:
        title = f"{parts[0]} ({parts[1]})"
    else:
        title = " ".join(parts)
    if not title and soup.title:
        title = soup.title.get_text(strip=True).split("|")[0].strip()

    description = ""
    meta = soup.find("meta", attrs={"name": "description"})
    if meta and meta.get("content"):
        description = meta["content"].strip()

    if marked:
        parts = [el for el in soup.find_all(attrs={MARKER: True})
                 if el.find_parent(attrs={MARKER: True}) is None]
        root = soup.new_tag("div")
        for el in parts:
            root.append(el.extract())
    else:
        # The guides put their best passage — the "30-second answer" callout —
        # and a table-of-contents card as siblings of <article>, inside the
        # same max-width container. Walk that container, not the article alone.
        article = soup.find("article")
        if article is not None and article.parent is not None:
            root = article.parent
        else:
            root = soup.find("main") or soup.body or soup
    for tag in root.find_all(["script", "style", "noscript", "nav", "footer",
                              "header", "form", "button", "svg", "iframe"]):
        tag.decompose()
    # The h1 sits outside <article> on most guides; where it is inside, keep
    # it out of the lead section text since it is already the title.
    for h1 in root.find_all("h1"):
        h1.decompose()
    # Table-of-contents cards and "Keep going" cross-link blocks: drop the
    # whole card/section around a furniture heading so its link list is not
    # embedded as if it were explanatory text.
    for heading in root.find_all(["h2", "h3", "h4"]):
        if _is_furniture(heading.get_text(" ", strip=True)):
            container = heading.find_parent(["section", "div"])
            if container is not None and container is not root:
                container.decompose()
            else:
                heading.decompose()

    sections = []
    current = {"heading": "", "text_parts": []}

    def _flush():
        text = _clean("\n".join(current["text_parts"]))
        heading = current["heading"]
        if _is_furniture(heading):
            return
        if len(text.split()) < MIN_SECTION_WORDS:
            return
        sections.append({"heading": heading, "text": text})

    blocks = ("p", "li", "h2", "h3", "h4", "th", "td", "blockquote", "dt", "dd")
    for el in root.descendants:
        name = getattr(el, "name", None)
        if name is None:
            # Bare text in a div/span card with no block wrapper — the
            # subscription-agreements guide lays out "Key Components" that
            # way, and without this the section came back empty.
            if el.find_parent(blocks) is None and el.find_parent(["h1", "a"]) is None:
                text = str(el).strip()
                if len(text) > 1:
                    current["text_parts"].append(text)
            continue
        if name == "h2":
            _flush()
            current = {"heading": el.get_text(" ", strip=True), "text_parts": []}
        elif name in ("p", "li", "h3", "h4", "th", "td", "blockquote", "dt", "dd"):
            # get_text on a block includes its nested blocks, so a <p> or
            # <li> sitting inside another block we already emitted would be
            # duplicated. Emit only the outermost block of each nest.
            if el.find_parent(["p", "li", "td", "th", "dd", "blockquote"]) is not None:
                continue
            text = el.get_text(" ", strip=True)
            if not text:
                continue
            if el.name in ("h3", "h4"):
                current["text_parts"].append(f"\n{text}\n")
            elif el.name == "li":
                current["text_parts"].append(f"- {text}")
            elif el.name in ("th", "td"):
                current["text_parts"].append(text)
            else:
                current["text_parts"].append(text)
    _flush()

    body_parts = []
    for section in sections:
        if section["heading"]:
            body_parts.append(f"## {section['heading']}")
        if section["text"]:
            body_parts.append(section["text"])
    body_text = _clean("\n\n".join(body_parts))

    return {
        "title": title[:300],
        "description": description,
        "sections": sections,
        "body_text": body_text,
    }


def import_glossary_extras(session: requests.Session, base_url: str, dry_run: bool = False) -> dict:
    """
    Copy the frontend's expanded term text onto GlossaryTerm, matched by
    anchor. Returns counts; raises nothing (a missing file is reported and
    changes nothing, so an outage never clears the copy).
    """
    from core.glossary_links import term_anchor
    from core.models import GlossaryTerm

    url = base_url.rstrip("/") + GLOSSARY_EXTRAS_PATH
    try:
        resp = session.get(url, timeout=30)
        resp.raise_for_status()
        terms = resp.json().get("terms")
    except (requests.RequestException, ValueError, AttributeError) as exc:
        return {"error": f"{url}: {exc}"}
    if not isinstance(terms, dict) or not terms:
        return {"error": f"{url}: no terms in the file"}

    stats = {"listed": len(terms), "updated": 0, "unchanged": 0, "cleared": 0, "unmatched": []}
    matched = set()
    for row in GlossaryTerm.objects.all():
        anchor = term_anchor(row.term)
        extra = terms.get(anchor)
        if isinstance(extra, dict):
            matched.add(anchor)
            values = {field: (extra.get(key) or "").strip() for key, field in GLOSSARY_EXTRA_FIELDS.items()}
            values["see_also"] = [a for a in (extra.get("seeAlso") or []) if isinstance(a, str)]
            values["has_page"] = bool(extra.get("hasPage"))
        elif (row.has_page or row.summary or row.why_it_matters or row.in_practice or row.pitfall
              or row.dry_line or row.see_also):
            values = {field: "" for field in GLOSSARY_EXTRA_FIELDS.values()}
            values.update(see_also=[], has_page=False)
        else:
            continue
        if all(getattr(row, k) == v for k, v in values.items()):
            stats["unchanged"] += 1
            continue
        if not isinstance(extra, dict):
            stats["cleared"] += 1
        else:
            stats["updated"] += 1
        if not dry_run:
            GlossaryTerm.objects.filter(pk=row.pk).update(**values)
    stats["unmatched"] = sorted(set(terms) - matched)
    if not dry_run and (stats["updated"] or stats["cleared"]):
        # The answers' glossary underlines link from this cached list
        # (core/views/socrates.py socrates_glossary_terms).
        from django.core.cache import cache
        cache.delete("socrates:glossary_terms:v2")
    return stats


class Command(BaseCommand):
    help = ("Fetch the site's rendered guides and written pages, store their text in Guide and "
            "embed it into guide_chunks; copy the glossary's expanded term text onto GlossaryTerm")

    def add_arguments(self, parser):
        parser.add_argument("--slug", action="append", default=None,
                            help="Only import this slug (repeatable); skips the glossary")
        parser.add_argument("--base-url", default=DEFAULT_BASE_URL,
                            help="Origin to fetch pages from (default: live site)")
        parser.add_argument("--dry-run", action="store_true",
                            help="Fetch and parse, print what would change, write nothing")
        parser.add_argument("--force", action="store_true",
                            help="Re-embed every page even when its text is unchanged")
        parser.add_argument("--no-embed", action="store_true",
                            help="Update Postgres only; skip the ChromaDB pass")
        parser.add_argument("--no-glossary", action="store_true",
                            help="Pages only; leave the glossary's expanded text as it is")

    def handle(self, *args, **opts):
        base_url = opts["base_url"].rstrip("/")
        wanted = set(opts["slug"] or [])
        dry_run = opts["dry_run"]

        rag = None
        if not dry_run and not opts["no_embed"]:
            from mcp_servers.rag_utils import get_rag_manager
            rag = get_rag_manager()

        session = requests.Session()
        session.headers["User-Agent"] = "GoldVenture-GuideImporter/1.0 (+internal)"

        guide_paths = discover_guide_paths(session, base_url, stderr=self.stderr)
        sitemap_ok = guide_paths is not None
        if not sitemap_ok:
            guide_paths = {
                urlparse(g.url).path: page_spec(urlparse(g.url).path, g.slug, g.kind)
                for g in Guide.objects.filter(is_active=True)
            }
            if not guide_paths:
                self.stderr.write(self.style.ERROR(
                    "No sitemap and no pages in the table — nothing to import"))
                return
        self.stdout.write(f"{len(guide_paths)} pages listed"
                          f"{'' if sitemap_ok else ' (from the table, sitemap unavailable)'}")

        seen_slugs = set()
        imported = unchanged = embedded = failed = unmarked = 0

        for path, spec in guide_paths.items():
            slug = spec.slug
            if wanted and slug not in wanted:
                continue
            seen_slugs.add(slug)
            page_url = urljoin(base_url + "/", path.lstrip("/"))
            canonical_url = urljoin(DEFAULT_BASE_URL + "/", path.lstrip("/"))

            try:
                resp = session.get(page_url, timeout=30)
                resp.raise_for_status()
            except requests.RequestException as exc:
                failed += 1
                self.stderr.write(self.style.ERROR(f"  {slug}: fetch failed — {exc}"))
                continue

            data = extract_guide(resp.text, page_url, marked=spec.marked)
            if spec.marked and not data["body_text"]:
                # No marked content: not a page for the assistant (a tool page
                # off the shared layout, or a marker removed). Deactivated
                # below like a page that left the sitemap.
                unmarked += 1
                seen_slugs.discard(slug)
                self.stdout.write(f"  {slug}: no {MARKER} content — skipped")
                continue
            if len(data["body_text"]) < (MIN_SITE_PAGE_CHARS if path in SITE_PAGES else MIN_BODY_CHARS):
                failed += 1
                self.stderr.write(self.style.ERROR(
                    f"  {slug}: extracted only {len(data['body_text'])} chars — page layout changed? skipped"))
                continue

            content_hash = hashlib.sha256(data["body_text"].encode("utf-8")).hexdigest()
            word_count = len(data["body_text"].split())

            existing = Guide.objects.filter(slug=slug).first()
            changed = existing is None or existing.content_hash != content_hash
            # A kind change alone re-embeds too, so the vectors carry it.
            rekinded = existing is not None and existing.kind != spec.kind
            # So does a new title: each chunk carries the page's title, which
            # is what a search result shows. The tool pages renamed on
            # 2026-12-04 kept their text, and their chunks the old names.
            new_title = data["title"] or slug.replace("-", " ").title()
            retitled = existing is not None and existing.title != new_title

            status = "new" if existing is None else ("changed" if changed else "unchanged")
            self.stdout.write(
                f"  {slug} [{spec.kind}]: {status}, {word_count} words, {len(data['sections'])} sections"
                f"{'' if data['title'] else ' (NO TITLE FOUND)'}")

            if dry_run:
                continue

            guide, _ = Guide.objects.update_or_create(
                slug=slug,
                defaults={
                    "kind": spec.kind,
                    "title": new_title,
                    "url": canonical_url,
                    "description": data["description"],
                    "sections": data["sections"],
                    "body_text": data["body_text"],
                    "word_count": word_count,
                    "content_hash": content_hash,
                    "is_active": True,
                    "last_imported_at": timezone.now(),
                },
            )
            imported += 1 if changed else 0
            unchanged += 0 if changed else 1

            needs_embed = rag is not None and (changed or rekinded or retitled or opts["force"]
                                               or guide.chunk_count == 0)
            if needs_embed:
                try:
                    n = rag.store_guide_chunks(guide, data["body_text"])
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    self.stderr.write(self.style.ERROR(f"  {slug}: embedding failed — {exc}"))
                    continue
                Guide.objects.filter(pk=guide.pk).update(chunk_count=n)
                embedded += 1
                self.stdout.write(f"      embedded {n} chunks")

        # Pages no longer listed stay in the table but drop out of search.
        # Only when the sitemap was actually read: a fetch failure must not
        # look like every page being unpublished at once.
        if sitemap_ok and not wanted and not dry_run:
            retired = Guide.objects.filter(is_active=True).exclude(slug__in=seen_slugs)
            for guide in retired:
                if rag is not None:
                    try:
                        rag.guide_collection.delete(where={"guide_id": guide.id})
                    except Exception:
                        pass
                self.stdout.write(self.style.WARNING(f"  {guide.slug}: no longer listed — deactivated"))
            retired.update(is_active=False, chunk_count=0)

        summary = (f"\n{'DRY RUN — ' if dry_run else ''}"
                   f"{imported} written, {unchanged} unchanged, {embedded} embedded, {failed} failed"
                   f"{f', {unmarked} without marked content' if unmarked else ''}")
        self.stdout.write(self.style.SUCCESS(summary) if not failed else self.style.WARNING(summary))

        if wanted or opts["no_glossary"]:
            return
        stats = import_glossary_extras(session, base_url, dry_run=dry_run)
        if stats.get("error"):
            self.stderr.write(self.style.WARNING(f"Glossary extras not imported: {stats['error']}"))
            return
        self.stdout.write(
            f"Glossary extras: {stats['listed']} listed, {stats['updated']} updated, "
            f"{stats['unchanged']} unchanged, {stats['cleared']} cleared"
            f"{'' if not dry_run else ' (dry run)'}")
        if stats["unmatched"]:
            self.stdout.write(self.style.WARNING(
                f"  no glossary term for: {', '.join(stats['unmatched'])}"))

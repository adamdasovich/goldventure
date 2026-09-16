"""
Import the educational guide pages into the Guide table and the guide_chunks
ChromaDB collection, so the AI assistant can search, quote and link to them.

The guides are authored as Next.js pages under frontend/app/guides/ (plus the
subscription-agreements guide under /financial-hub) and the frontend stays
authoritative. This command fetches each *rendered* page from the live site,
keeps the <article> body (falling back to <main>, then <body>), strips nav,
footer, scripts and the related-resources blocks, and upserts the plain text.

Embedding only runs for a guide whose text hash changed, so re-running after
every deploy is cheap. Voyage cost is roughly 14 guides x 3-6k tokens on a
first run and nothing thereafter.

Usage
-----
    python manage.py import_guides                 # all known guides
    python manage.py import_guides --slug gold-grade-explained
    python manage.py import_guides --dry-run       # fetch + parse, write nothing
    python manage.py import_guides --force         # re-embed even if unchanged
    python manage.py import_guides --base-url http://127.0.0.1:3000   # local frontend

Which pages count as guides comes from the site's own sitemap.xml: every
/guides/<slug> entry, plus the paths in EXTRA_GUIDE_PATHS for guides that
live elsewhere. A guide added to frontend/app/guides/ and to sitemap.ts is
picked up on the next run with no change here. A guide that drops out of the
sitemap is left in place with is_active=False so its rows stay auditable; if
the sitemap itself cannot be fetched, the currently active guides are
re-imported and nothing is deactivated.

This runs automatically: frontend/deploy.sh calls it after every successful
frontend deploy, and Celery beat runs it nightly (import-guides-daily) as a
safety net for deploys that bypass the script.
"""

import hashlib
import re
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

# Guides that live outside /guides/. Path -> slug.
EXTRA_GUIDE_PATHS = {
    "/financial-hub/subscription-agreements-guide": "subscription-agreements-guide",
}


def discover_guide_paths(session: requests.Session, base_url: str, stderr=None) -> dict:
    """
    Path -> slug for every guide the sitemap lists, plus EXTRA_GUIDE_PATHS.

    Returns None when the sitemap cannot be fetched or parsed, so the caller
    can fall back to the guides already in the table rather than treating an
    outage as "every guide was removed".
    """
    sitemap_url = base_url.rstrip("/") + "/sitemap.xml"
    try:
        resp = session.get(sitemap_url, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as exc:
        if stderr:
            stderr.write(f"  sitemap fetch failed ({exc}); using the guides already imported")
        return None

    paths = {}
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", resp.text):
        path = urlparse(loc).path
        match = _GUIDE_PATH.match(path)
        if match:
            paths["/" + path.strip("/")] = match.group(1)
    if not paths:
        if stderr:
            stderr.write("  sitemap had no /guides/* entries; using the guides already imported")
        return None
    paths.update(EXTRA_GUIDE_PATHS)
    return paths

# Section headings that are site furniture rather than guide content. Their
# whole section is dropped so "Keep going" cross-link lists and CTA blocks do
# not get embedded as if they were explanatory text.
_FURNITURE_HEADINGS = {
    "keep going", "related", "related resources", "related guides",
    "put this to work", "next steps", "start exploring", "explore the platform",
    "on this page", "in this guide", "table of contents",
}

_WS = re.compile(r"[ \t ]+")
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


def extract_guide(html: str, page_url: str) -> dict:
    """
    Pull title, description, ordered sections and body text out of one page.

    Sections are split on h2 within the article; text before the first h2 is
    kept as an untitled lead section, so the "30-second answer" style openers
    survive. Returns {'title', 'description', 'sections', 'body_text'}.
    """
    soup = BeautifulSoup(html, "html.parser")

    title_tag = soup.find("h1")
    title = title_tag.get_text(" ", strip=True) if title_tag else ""
    if not title and soup.title:
        title = soup.title.get_text(strip=True).split("|")[0].strip()

    description = ""
    meta = soup.find("meta", attrs={"name": "description"})
    if meta and meta.get("content"):
        description = meta["content"].strip()

    # The guides put their best passage — the "30-second answer" callout —
    # and a table-of-contents card as siblings of <article>, inside the same
    # max-width container. Walk that container, not the article alone.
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


class Command(BaseCommand):
    help = "Fetch the rendered guide pages, store their text in Guide, and embed them into guide_chunks"

    def add_arguments(self, parser):
        parser.add_argument("--slug", action="append", default=None,
                            help="Only import this slug (repeatable)")
        parser.add_argument("--base-url", default=DEFAULT_BASE_URL,
                            help="Origin to fetch pages from (default: live site)")
        parser.add_argument("--dry-run", action="store_true",
                            help="Fetch and parse, print what would change, write nothing")
        parser.add_argument("--force", action="store_true",
                            help="Re-embed every guide even when its text is unchanged")
        parser.add_argument("--no-embed", action="store_true",
                            help="Update Postgres only; skip the ChromaDB pass")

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
                urlparse(g.url).path: g.slug
                for g in Guide.objects.filter(is_active=True)
            }
            if not guide_paths:
                self.stderr.write(self.style.ERROR(
                    "No sitemap and no guides in the table — nothing to import"))
                return
        self.stdout.write(f"{len(guide_paths)} guides listed"
                          f"{'' if sitemap_ok else ' (from the table, sitemap unavailable)'}")

        seen_slugs = set()
        imported = unchanged = embedded = failed = 0

        for path, slug in guide_paths.items():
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

            data = extract_guide(resp.text, page_url)
            if len(data["body_text"]) < 500:
                failed += 1
                self.stderr.write(self.style.ERROR(
                    f"  {slug}: extracted only {len(data['body_text'])} chars — page layout changed? skipped"))
                continue

            content_hash = hashlib.sha256(data["body_text"].encode("utf-8")).hexdigest()
            word_count = len(data["body_text"].split())

            existing = Guide.objects.filter(slug=slug).first()
            changed = existing is None or existing.content_hash != content_hash

            status = "new" if existing is None else ("changed" if changed else "unchanged")
            self.stdout.write(
                f"  {slug}: {status}, {word_count} words, {len(data['sections'])} sections"
                f"{'' if data['title'] else ' (NO TITLE FOUND)'}")

            if dry_run:
                continue

            guide, _ = Guide.objects.update_or_create(
                slug=slug,
                defaults={
                    "title": data["title"] or slug.replace("-", " ").title(),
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

            needs_embed = rag is not None and (changed or opts["force"] or guide.chunk_count == 0)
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

        # Guides no longer in the sitemap stay in the table but drop out of
        # search. Only when the sitemap was actually read: a fetch failure
        # must not look like every guide being unpublished at once.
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
                   f"{imported} written, {unchanged} unchanged, {embedded} embedded, {failed} failed")
        self.stdout.write(self.style.SUCCESS(summary) if not failed else self.style.WARNING(summary))

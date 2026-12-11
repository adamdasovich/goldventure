import html
import logging
import re
from datetime import date, timedelta
from functools import lru_cache
from urllib.parse import urlparse

from django.db import models
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
from decimal import Decimal
from .users import User, Company
from .mining import Project, Financing

logger = logging.getLogger(__name__)

# Filenames and path segments that name the template or the section, not the
# release. A URL whose identity comes down to one of these identifies nothing,
# so it must never be used to match two rows together.
#
# website_crawler.py keeps its own copies (GENERIC_PAGE_FILENAMES,
# LISTING_PATH_SEGMENTS) for a different job — deciding whether a URL is an
# article at all. These are deliberately separate: importing the crawler here
# would pull crawl4ai into every model import.
GENERIC_URL_FILENAMES = frozenset({
    'default.aspx', 'default.asp', 'default.htm', 'default.html',
    'index.aspx', 'index.php', 'index.htm', 'index.html',
    'news.aspx', 'news.php', 'news.htm', 'news.html',
})

GENERIC_URL_SEGMENTS = frozenset({
    'news', 'news-releases', 'newsreleases', 'press-releases', 'press-release',
    'press', 'media', 'releases', 'announcements', 'updates', 'latest-news',
    'company-news', 'investors', 'investor-relations', 'en', 'fr', 'index',
    'default', 'home',
})

# `v` is here for YouTube: /watch?v=<id>. Without it every embedded video
# collapses to the identity "watch" — 30 of them across the live tables — and
# two videos posted by one company on one day would match each other.
_URL_ID_PARAM = re.compile(
    r'\b(?:id|content_id|news_id|article|post|release|p|v)=([\w-]+)', re.I
)


def news_url_identity(url):
    """
    The part of a news URL that identifies the release rather than the host
    serving it: the last meaningful path segment, plus any identifying query
    parameter.

    Returns '' when the URL comes down to nothing but a section or template
    name — never a value that could match two unrelated releases. Callers must
    treat '' as "cannot match on this".
    """
    if not url:
        return ''

    parsed = urlparse(url.strip().lower())
    segments = [s for s in parsed.path.split('/') if s]

    # Q4-style platforms end real article URLs with default.aspx.
    while segments and segments[-1] in GENERIC_URL_FILENAMES:
        segments.pop()

    id_match = _URL_ID_PARAM.search(parsed.query or '')
    id_part = id_match.group(1) if id_match else ''

    if not segments:
        # Nothing but a template name; only a query id can identify it.
        return f'?{id_part}' if id_part else ''

    last = segments[-1]
    # A section name, or a bare year archive index, identifies nothing.
    if last in GENERIC_URL_SEGMENTS or re.fullmatch(r'(19|20)\d{2}', last):
        return f'?{id_part}' if id_part else ''

    # A purely numeric last segment is too weak on its own — /news/page/2 and
    # /2026/02/19126 both appear in the live data — so it carries its parent
    # for context: "page/2", "02/19126", "english/2903". Strictly more
    # specific, which can only ever cost a merge, never cause a wrong one.
    if last.isdigit() and len(segments) >= 2:
        last = f'{segments[-2]}/{last}'

    return f'{last}?{id_part}' if id_part else last


# An entity written out in a headline ("Anz&aacute;", "d&rsquo;exploration",
# "Radius Gold&#039;s"): a listing that escapes twice, or a feed's title read
# raw. Only a whole entity with its semicolon: "R&D" and "Q&A" are words.
_HEADLINE_ENTITY = re.compile(r'&(?:#\d{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,9});')


# A tag left in a headline ("<strong>DLP Resources Announces ...</strong>",
# "<br><br>Sranan Gold Reports ..."): 8 stored on 2026-12-02. A tag starts
# with a letter or "/", so "grades <0.5 g/t" is not one.
_HEADLINE_TAG = re.compile(r'</?[A-Za-z][^<>]*>')


def unescape_headline(title):
    """`title` without HTML tags and with any written-out HTML entity turned
    into its character (16 stored headlines at 7 companies carried an entity
    on 2026-12-02, 8 a tag)."""
    if not title or ('&' not in title and '<' not in title):
        return title
    if '<' in title:
        title = ' '.join(_HEADLINE_TAG.sub(' ', title).split())
    return _HEADLINE_ENTITY.sub(lambda m: html.unescape(m.group(0)), title)


def news_title_key(title, listing_date=None):
    """
    A headline with furniture, case, punctuation and spacing folded out, for
    spotting the same release stored under two URLs. '' when too short to
    trust: a short key ("AGM Results") is shared by releases that are not the
    same one. `listing_date` is the row's own date, which decides whether a
    trailing ", Sep 9, 2025" is furniture (see strip_title_furniture).

    Furniture comes off because rows stored before the crawler stripped it
    still carry it ("...Private PlacementRead More →"), while the copy a crawl
    emits today does not. merge_duplicate_releases groups on this key, so a
    copy it merged away is recognised when a crawl emits that URL again.
    """
    return _fold_title(_without_furniture(title, listing_date))


def _without_furniture(title, listing_date=None):
    # Imported here, not at the top: the crawler pulls in crawl4ai, which
    # every model import would then pay for. Any process that scrapes has
    # already loaded it (core.tasks imports it at module level). Where it
    # cannot be imported (no crawl4ai, or a test that stubs the module) the
    # key is folded without stripping, which only ever costs a match.
    try:
        from mcp_servers.website_crawler import strip_title_furniture
    except ImportError:
        strip_title_furniture = None
    title = title or ''
    if strip_title_furniture is not None:
        title = strip_title_furniture(title, listing_date)[0]
    return title


def _fold_title(text):
    key = re.sub(r'[^a-z0-9]+', ' ', (text or '').lower()).strip()
    return key if len(key) >= 20 else ''


# Legal forms that may close a company's name where a headline opens with it
# ("Orosur Mining Inc. - Full Year 2026 Results").
_PREFIX_LEGAL_FORMS = (
    'inc', 'incorporated', 'corp', 'corporation', 'ltd', 'limited', 'ltée', 'ltee',
    'plc', 'llc', 'lp', 'co', 'company', 'sa', 'ag', 'nl', 'pty',
)
# What sets the name off from the headline: a colon or a bar, or a dash with
# a space on at least one side ("Gold X-Ray" is not "Gold X" and a headline).
_PREFIX_SEPARATOR = r'\s*(?:[:|]|(?<=\s)[-–—]|[-–—](?=\s))\s*'


@lru_cache(maxsize=512)
def _company_prefix_re(names):
    """A pattern matching one of `names` at the start of a headline, with any
    legal forms after it, then a separator; None when no name has a word
    left once its own legal forms are taken off the end."""
    cores = []
    for name in names:
        words = re.findall(r'\w+', (name or '').casefold())
        while words and words[-1] in _PREFIX_LEGAL_FORMS:
            words.pop()
        if words:
            core = r"[\s.,&'’\-]+".join(map(re.escape, words))
            if core not in cores:
                cores.append(core)
    if not cores:
        return None
    # Longest first, so "Orosur Mining" is tried before a former "Orosur".
    cores.sort(key=len, reverse=True)
    forms = '|'.join(map(re.escape, _PREFIX_LEGAL_FORMS))
    return re.compile(
        r'^\s*(?:' + '|'.join(cores) + r')'
        r'(?:[\s,]+(?:' + forms + r')\b\.?)*' + _PREFIX_SEPARATOR,
        re.IGNORECASE,
    )


def strip_company_prefix(title, company_names):
    """
    `title` without the company's own name in front of it, or the title as
    it was. Only one of `company_names` (the company's name, legal name and
    former names) at the very start counts, with any legal form after it
    (Inc, Corp., Ltd ...) and then a separator (" - ", " – ", ":", "|"); a
    name that runs into the headline without one is left in place. Taken
    off at most three times: BrighterIR wrote "Orosur Mining Inc - Orosur
    Mining Inc. - Directors purchase of shares".

    An RNS service names the issuer before every headline ("Orosur Mining
    Inc - Pepas West Expanding" on BrighterIR) and another does not (irtools,
    from 2026-05): Orosur's releases are stored both ways.
    """
    pattern = _company_prefix_re(tuple(n for n in company_names if n))
    if pattern is None or not title:
        return title or ''
    text = title
    for _ in range(3):
        m = pattern.match(text)
        if not m:
            break
        text = text[m.end():]
    return text.strip()


def news_title_keys(title, listing_date=None, company_names=()):
    """
    The keys a headline is matched on for the same release: news_title_key,
    and, given the company's names, the key of the headline with the
    company's own name taken off its front (strip_company_prefix). Two
    headlines are one release when their key sets meet, so every pair the
    plain key matched still matches, and a prefixed headline also matches
    the same words without the prefix. A prefix-less key too short to trust
    (under 20 characters: "Colombia update") is not one of them, so a
    headline that is only the company's name never matches another.
    """
    text = _without_furniture(title, listing_date)
    keys = {_fold_title(text)}
    if company_names:
        keys.add(_fold_title(strip_company_prefix(text, company_names)))
    keys.discard('')
    return frozenset(keys)


class ScrapedNewsMixin:
    """
    Match scraped news on what identifies the release, not on the URL alone.

    Keying on URL breaks the day a company moves domains: every release in the
    archive reappears under a new host and is stored a second time. Portofino
    Resources renaming to LatAm Lithium duplicated 44 of its 57 releases that
    way, and nothing about it looked like an error — the scrape reported
    "43 created" and the count simply doubled.

    Subclasses declare which fields carry the URL and the publication date.
    """

    URL_FIELD = 'url'
    DATE_FIELD = 'release_date'
    TITLE_FIELD = 'title'
    # Days apart two copies of one headline may be dated and still be one
    # release; merge_duplicate_releases uses the same window.
    SAME_HEADLINE_DAYS = 3

    @classmethod
    def scrape_moved(cls, row):
        """upsert_from_scrape has just given a stored row another headline or
        address. Nothing by default."""

    @classmethod
    def keeps_headline(cls, row, title):
        """upsert_from_scrape is about to give a stored row the headline
        `title`: True leaves the row's own headline in place. Never by
        default."""
        return False

    @classmethod
    def match_same_headline(cls, company, title, published_on):
        """
        The stored row carrying this headline within SAME_HEADLINE_DAYS of
        `published_on`, or None.

        A release on both an HTML page and its PDF has two URLs whose
        identities never match, and which one a crawl emits depends on the
        order it met them: 160 such pairs were stored by 2026-09-28, each
        flagged and summarised twice. merge_duplicate_releases removes one
        copy; this stops the next crawl that emits the removed URL from
        storing, and flagging, it again.

        A headline opening with the company's own name matches the same
        words without it (news_title_keys): Orosur's BrighterIR rows read
        "Orosur Mining Inc - Pepas West Expanding", its irtools rows of the
        same releases "Pepas West Expanding".
        """
        if not published_on:
            return None
        if isinstance(published_on, str):
            published_on = date.fromisoformat(published_on[:10])
        names = cls._company_names(company)
        keys = news_title_keys(title, published_on, names)
        if not keys:
            return None
        window = timedelta(days=cls.SAME_HEADLINE_DAYS)
        candidates = cls.objects.filter(
            company=company,
            **{f'{cls.DATE_FIELD}__range': (published_on - window, published_on + window)},
        ).only('pk', cls.TITLE_FIELD, cls.URL_FIELD, cls.DATE_FIELD).order_by(cls.DATE_FIELD, 'pk')
        for candidate in candidates:
            stored_keys = news_title_keys(getattr(candidate, cls.TITLE_FIELD),
                                          getattr(candidate, cls.DATE_FIELD), names)
            if stored_keys & keys:
                return candidate
        return None

    @staticmethod
    def _company_names(company):
        """The name, legal name and former names of `company` (an instance
        or a primary key), for strip_company_prefix; () when not found."""
        if isinstance(company, Company):
            return (company.name, company.legal_name, *company.former_names_list)
        row = (Company.objects.filter(pk=company)
               .values_list('name', 'legal_name', 'former_names').first())
        if row is None:
            return ()
        name, legal_name, former = row
        return (name, legal_name, *[n.strip() for n in (former or '').splitlines() if n.strip()])

    @classmethod
    def match_scraped(cls, company, url, published_on):
        """
        Find the stored row for a scraped item, or None.

        Exact URL first — the overwhelmingly common case, and unchanged from
        the behaviour this replaces. Only if that misses do we look for the
        same company's item on the same date with the same URL identity.
        Requiring company, date and identity together keeps this from ever
        merging two distinct releases: annual repeats like "AGM Results" share
        a title, but never a date.
        """
        existing = cls.objects.filter(
            company=company, **{cls.URL_FIELD: url}
        ).first()
        if existing is not None:
            return existing

        identity = news_url_identity(url)
        if not identity or not published_on:
            return None

        candidates = cls.objects.filter(
            company=company, **{cls.DATE_FIELD: published_on}
        )
        for candidate in candidates:
            if news_url_identity(getattr(candidate, cls.URL_FIELD)) == identity:
                return candidate
        return None

    @classmethod
    def upsert_from_scrape(cls, company, url, defaults, update_existing=True,
                           create_defaults=None, keep_ids=()):
        """
        Create or update the row for one scraped item. Returns (obj, created),
        like update_or_create.

        The stored URL is always moved onto the one just scraped, even when
        `update_existing` is False: a row still pointing at the old host is a
        link that dies when the redirect does. Everything else is left alone in
        that case, so callers wanting get_or_create semantics keep them.

        `keep_ids` are rows treated as if `update_existing` were False. The
        scrape tasks pass the company's flagged releases: a flag carries a
        reviewer's verdict on the headline it was shown, so a crawler fix that
        re-pairs headlines and URLs (Volta, release 18714 behind flag 1163)
        must not retitle those rows on the next daily run.
        resync_company_releases --include-flagged is the way to change them.

        `create_defaults` are written only when the row is created and never
        onto a row that already exists. The scrape tasks put release_type,
        is_material and release_date there: passed as `defaults`, the daily
        re-scrape rewrote them on ~1,800 re-seen rows a day, so a hand or model
        reclassification never stuck and a listing that shows today's date
        (the CSE page stored as release 16375 in February) was re-dated
        2026-09-22. The date also serves as the match key when `defaults`
        does not carry it. A value may be a callable; it is called only when
        the row is created (update_or_create resolves it), so the scrape's
        project match is not run for the ~1,800 rows it re-sees each day.

        A URL that matches nothing, carrying a headline stored within
        SAME_HEADLINE_DAYS under another URL, is that stored row: it is
        returned unchanged, not created (see match_same_headline).
        """
        create_defaults = dict(create_defaults or {})
        defaults = dict(defaults)
        for d in (defaults, create_defaults):
            if isinstance(d.get(cls.TITLE_FIELD), str):
                d[cls.TITLE_FIELD] = unescape_headline(d[cls.TITLE_FIELD])
        published_on = defaults.get(cls.DATE_FIELD, create_defaults.get(cls.DATE_FIELD))
        existing = cls.match_scraped(company, url, published_on)

        if existing is not None:
            before = (getattr(existing, cls.TITLE_FIELD), getattr(existing, cls.URL_FIELD))
            changed = []
            if update_existing and existing.pk not in keep_ids:
                values = dict(defaults)
                if (cls.TITLE_FIELD in values
                        and cls.keeps_headline(existing, values[cls.TITLE_FIELD])):
                    del values[cls.TITLE_FIELD]
                for field, value in values.items():
                    setattr(existing, field, value)
                changed = list(values)
            if getattr(existing, cls.URL_FIELD) != url:
                setattr(existing, cls.URL_FIELD, url)
                changed.append(cls.URL_FIELD)
            if changed:
                existing.save(update_fields=changed + ['updated_at'])
                if (getattr(existing, cls.TITLE_FIELD), getattr(existing, cls.URL_FIELD)) != before:
                    cls.scrape_moved(existing)
            return existing, False

        # Not the URL moving (the row keeps the one it has): the other copy
        # of a release already stored, which must not be stored or flagged
        # a second time.
        same = cls.match_same_headline(
            company, defaults.get(cls.TITLE_FIELD, create_defaults.get(cls.TITLE_FIELD)), published_on,
        )
        if same is not None:
            return same, False

        # Nothing matched. update_or_create rather than create, so two workers
        # racing on the same URL cannot both insert. A worker that loses the
        # race updates with `defaults` alone, keeping create-only fields.
        return cls.objects.update_or_create(
            company=company, **{cls.URL_FIELD: url}, defaults=defaults,
            create_defaults={**defaults, **create_defaults},
        )


# ============================================================================
# COMMUNICATIONS & DOCUMENTS
# ============================================================================

class NonReturningGeneratedField(models.GeneratedField):
    """A GeneratedField that an INSERT does not RETURN.

    Django's GeneratedField has db_returning = True, so every insert would
    end with RETURNING "search_vector" and ship the ~13 kB vector back to
    Python for nothing. deconstruct() reports the stock class so the
    migrations (0125) are unchanged by this subclass."""
    db_returning = False

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, 'django.db.models.GeneratedField', args, kwargs


class NewsReleaseManager(models.Manager):
    """Leaves search_vector out of every default read.

    The stored tsvector is about three quarters the size of the body
    (151 MB against 208 MB across the table, 13 kB a row, 2026-10-31) and
    no Python reads it: the two keyword searches filter on it in SQL.
    Deferring it keeps it out of list endpoints, the scrape loop and the
    admin. Related managers (company.news_releases) are built from this
    class, and Meta.base_manager_name makes forward access
    (flag.news_release) use it too; select_related('news_release') still
    copies every column and needs .defer('news_release__search_vector')
    where that matters. .only() wins where a caller names its columns;
    values()/filter() are unaffected. Because the column is generated,
    deferring it does not change how save() writes the row."""

    def get_queryset(self):
        return super().get_queryset().defer('search_vector')


class NewsRelease(ScrapedNewsMixin, models.Model):
    """Press releases and news"""
    RELEASE_TYPES = [
        ('drill_results', 'Drill Results'),
        ('financing', 'Financing Announcement'),
        ('resource_update', 'Resource Update'),
        ('study_results', 'Study Results'),
        ('corporate', 'Corporate Update'),
        ('acquisition', 'Acquisition/Disposition'),
        ('management', 'Management Change'),
        ('other', 'Other'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='news_releases')
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True)

    title = models.CharField(max_length=500)
    release_type = models.CharField(max_length=30, choices=RELEASE_TYPES)
    release_date = models.DateField()

    summary = models.TextField(blank=True)
    # Provenance for machine-written summaries (core/news_summaries.py), so a
    # re-run with a better prompt can target them and a hand edit is left alone.
    summary_model = models.CharField(
        max_length=60, blank=True, default='',
        help_text='Model that wrote `summary`; empty when hand-written or absent',
    )
    summary_generated_at = models.DateTimeField(null=True, blank=True)
    full_text = models.TextField(blank=True)
    url = models.URLField(max_length=500, blank=True)

    # Impact tracking
    is_material = models.BooleanField(default=False, help_text="Material news event")

    # Where release_type came from, and Jev's own answer whatever was stored
    # (core/release_type_decisions.py). '' / null on rows stored before
    # 2026-09-29 or while Jev was unavailable, so a replay or backfill can
    # target exactly the rows no model has seen. 'manual' is a hand edit in
    # the admin: no backfill, catch-up or keyword command ever touches it
    # (code review 3, B8).
    RELEASE_TYPE_SOURCES = [
        ('jev', 'Jev'),
        ('keywords', 'Keywords'),
        ('crawler', 'Crawler'),
        ('manual', 'Manual'),
    ]
    release_type_source = models.CharField(
        max_length=10, choices=RELEASE_TYPE_SOURCES, blank=True, default='',
        help_text="What set release_type: Jev at or above the confidence gate, the keyword "
                  "classifier, the crawler's own type, or a hand edit in the admin (never "
                  "overwritten); '' before 2026-09-29",
    )
    jev_release_type = models.CharField(
        max_length=30, blank=True, default='',
        help_text="Jev's release_type answer, stored even when the gate kept the keyword type",
    )
    jev_release_type_confidence = models.FloatField(
        null=True, blank=True, help_text="Confidence (0-1) of Jev's release_type Choice",
    )
    jev_reports_result = models.FloatField(
        null=True, blank=True,
        help_text="Jev's probability (0-1) that the headline reports an outcome rather than a plan or notice",
    )
    jev_drill_opening = models.FloatField(
        null=True, blank=True,
        help_text="Jev's probability (0-1) that a drill-typed release reports new results of its own "
                  "drilling, read from the headline and the opening of the stored text "
                  "(core.drill_opening); asked only where jev_reports_result is under the threshold. "
                  "Null when not asked (2026-12-11)",
    )
    jev_management_change = models.FloatField(
        null=True, blank=True,
        help_text="Jev's probability (0-1) that the headline announces someone joining, leaving or "
                  "changing role on the company's own team or board (the Management tab's news "
                  "trigger); null for a row answered before the question existed (2026-10-03)",
    )
    jev_model = models.CharField(
        max_length=60, blank=True, default='',
        help_text='Versioned model id the API reported, for calibration across releases',
    )
    jev_signals = models.JSONField(
        null=True, blank=True,
        help_text="Jev's answers to the further per-release questions (core/release_signals.py: "
                  "item kind, technical-report status and kind, financing step, identity events), "
                  "with their version; null for a row answered before 2026-12-08",
    )

    # The body fetch (core/news_bodies.py): outcome of the last attempt,
    # how many were made, and when. '' means never tried.
    body_status = models.CharField(
        max_length=12, blank=True, default='',
        choices=[('', 'Not tried'), ('stored', 'Stored'), ('short', 'Too short or empty'),
                 ('challenge', 'Bot challenge'), ('not_found', 'Not found'),
                 ('duplicate', 'Template page'), ('unsafe', 'Unsafe URL'),
                 ('error', 'Fetch error'),
                 ('reread', 'Judged not the release; next source pending'),
                 ('rejected', 'Not a release (every source judged)')],
        help_text='Outcome of the last body fetch (core/news_bodies.py)',
    )
    # Where the stored text (or the text the summariser last refused) came
    # from: news_bodies.SOURCES, or 'pasted'. '' on rows from before
    # 2026-11-22. db_default so the code deployed before this migration,
    # which does not name the column in its INSERTs, keeps working.
    body_source = models.CharField(max_length=12, blank=True, default='', db_default='')
    body_attempts = models.PositiveSmallIntegerField(default=0)
    body_checked_at = models.DateTimeField(null=True, blank=True)

    # The Adjective Assay (core/adjective_assay.py, 2026-12-05): promotion
    # over promotion plus evidence, 0 to 100, of the stored text; null when
    # the text was not scored (too short, or not read as a release).
    # `assay_version` is the scorer's VERSION it was scored with, also on a
    # row that got no score, so the sweep does not read it again; the sweep
    # reads a row again when its text was checked after `assay_scored_at`.
    # Nullable, no default: the code deployed before 0166 keeps inserting.
    assay_score = models.FloatField(null=True, blank=True)
    assay_version = models.PositiveSmallIntegerField(null=True, blank=True)
    assay_scored_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # to_tsvector('english', full_text) as a stored generated column
    # (migration 0125): Postgres computes it on every insert and update,
    # Model.save() never writes it, and it cannot be NULL. Stored rather
    # than an expression index because Postgres costs to_tsvector() as
    # free and, for a common term, re-parsed every body in a sequential
    # scan (83 s a pass, 2026-10-31); a column is read, not parsed. The
    # expression cannot be altered in place: a change is RemoveField +
    # AddField, and the AddField rewrites the table under a full lock;
    # deploy the code BEFORE such a migration (old code names the column
    # in its INSERTs, which a generated column rejects). serialize=False
    # keeps it out of dumpdata and the repair commands' JSON backups.
    # Tests: core/tests_news_search_vector.py.
    search_vector = NonReturningGeneratedField(
        expression=SearchVector('full_text', config='english'),
        output_field=SearchVectorField(),
        db_persist=True,
        serialize=False,
    )

    objects = NewsReleaseManager()

    # Full-text index on the body, for keyword search by name or rare term.
    FTS_INDEX_NAME = 'news_releases_search_gin'

    @classmethod
    def scrape_moved(cls, row):
        """The crawl gave this row another headline or address: its news
        chunks carry the old one (in the text, for a headline), so they are
        rebuilt from the stored text once the crawl is done
        (core/news_chunk_dates.py). Never raises."""
        from core.news_chunk_dates import queue_refresh
        queue_refresh(row.pk)

    @classmethod
    def keeps_headline(cls, row, title):
        """The crawl gives this row another headline: keep its own when the
        crawl's is it cut off ('... $4...'), or when the row's stored text
        states its own near its top and not the new one.
        The text is the release at the row's address, so it says which
        headline is the release's. A listing's short form (Power Metallic's
        cards: "Lion extends 25% deeper ..."), a headline a site links twice
        (Laurion's list names the Vass engagement and the January 12
        drilling release over one Jan12.pdf) and a headline corrected by hand
        were rewritten by the next crawl that read them; a crawl's headline
        the text does state (a glued 'View' or date taken off) still
        replaces the stored one (2026-12-03)."""
        from core.news_bodies import _norm, carries_headline, is_cut_off_form

        current = getattr(row, cls.TITLE_FIELD) or ''
        if not title or _norm(title) == _norm(current):
            return False
        if is_cut_off_form(title, current):
            # The listing cuts its headlines ('... Gross Proceeds of $4...'):
            # its words open the stored headline and so are in the text too.
            logger.info('[NEWS STORE] R%s keeps %r: the crawl gives it cut off', row.pk, current[:80])
            return True
        text = row.full_text
        if not text or not carries_headline(current, text) or carries_headline(title, text):
            return False
        logger.info('[NEWS STORE] R%s keeps %r: its text does not state %r', row.pk,
                    current[:80], title[:80])
        return True

    @staticmethod
    def shown_q(prefix: str = ''):
        """The rows a public list shows: every row but one the body fetch
        judged not a release on every source (`body_status` 'rejected'),
        unless a recorded financing came from it. `prefix` is the path to
        the release from the queried model ('news_releases__' from Company).

        A rejected row stays in the table: it is what keeps the address
        known, so the daily crawl does not store it again. Until 2026-12-03
        the lists showed them, text cleared (98 at active companies: Purepoint's
        weekly uranium commentary, Rio Silver's blog, interviews, webcasts, a
        LIFE offering document). A financing's own release whose text was
        refused (Osisko Development's notes closing, 18577, behind #616)
        still shows."""
        return (~models.Q(**{f'{prefix}body_status': 'rejected'})
                | models.Q(**{f'{prefix}financing_flag__status': 'reviewed_financing'}))

    class Meta:
        db_table = 'news_releases'
        ordering = ['-release_date']
        # Forward access (flag.news_release) goes through the base manager;
        # naming `objects` makes it defer search_vector as well. A base
        # manager must not filter rows, and this one does not.
        base_manager_name = 'objects'
        indexes = [
            models.Index(fields=['company', '-release_date']),
            GinIndex(fields=['search_vector'], name='news_releases_search_gin'),
        ]




class NewsSummaryBatch(models.Model):
    """One Message Batches API submission from core/news_summaries.py.

    Recorded so an interrupted run applies finished results instead of
    paying to resubmit them. `status` mirrors the API until the results are
    written, then reads 'applied'.
    """
    batch_id = models.CharField(max_length=80, unique=True)
    request_count = models.IntegerField(default=0)
    status = models.CharField(max_length=20, default='in_progress')
    written = models.IntegerField(default=0)
    note = models.CharField(max_length=200, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'news_summary_batches'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.batch_id} ({self.status}, {self.request_count} requests)"


class Document(models.Model):
    """Technical reports, presentations, financial statements"""
    DOCUMENT_TYPES = [
        ('ni43101', 'NI 43-101 Technical Report'),
        ('presentation', 'Corporate Presentation'),
        ('financial_stmt', 'Financial Statements'),
        ('mda', 'MD&A'),
        ('annual_report', 'Annual Report'),
        # Information-circular pipeline (core/tasks_circulars.py). Excluded
        # from the default document search (rag_utils.search_documents).
        ('info_circular', 'Information Circular'),
        ('factsheet', 'Fact Sheet'),
        ('map', 'Project Map'),
        ('other', 'Other'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='documents')
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True)

    title = models.CharField(max_length=300)
    document_type = models.CharField(max_length=30, choices=DOCUMENT_TYPES)
    # Nullable: the GPU worker has no publication date to work from and used to
    # default this to today, which then propagated into ResourceEstimate.report_date
    # and made three Ixtaca reports from 2015, 2017 and 2019 look simultaneous.
    # Unknown is recorded as unknown; backfill_document_dates recovers it from
    # the title afterwards.
    document_date = models.DateField(null=True, blank=True)

    # 500, not Django's 200 default: 25 GPU jobs failed outright on
    # "value too long for type character varying(200)" because SEDAR and
    # investor-relations PDF links routinely run past 200 characters.
    file_url = models.URLField(max_length=500)
    file_size_mb = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    description = models.TextField(blank=True)

    # Access control
    is_public = models.BooleanField(default=True)

    # When `extract_resources` last read this technical report for its
    # resource and study figures (2026-12-06), whether or not it found any:
    # the nightly task takes the reports with none. Null: never read.
    resources_extracted_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'documents'
        ordering = ['-document_date']

    def save(self, *args, **kwargs):
        # Normalize the title on every save: scrapers sometimes derive a title
        # from a source URL and leave its query string attached
        # (e.g. 'corporate presentation?v=020506'). Titles never legitimately
        # contain a '?', so trim everything from the first one. This is the
        # single chokepoint that keeps URL cruft out of titles regardless of
        # which code path creates the Document.
        if self.title and '?' in self.title:
            self.title = self.title.split('?', 1)[0].strip()
        super().save(*args, **kwargs)




class DocumentChunk(models.Model):
    """Chunks of document text for RAG/semantic search. Embeddings stored in ChromaDB."""
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='chunks')

    # Chunk metadata
    chunk_index = models.IntegerField()  # Order within document
    page_number = models.IntegerField(null=True, blank=True)
    section_title = models.CharField(max_length=500, blank=True)

    # Content
    text = models.TextField()  # The actual chunk text
    token_count = models.IntegerField()

    # ChromaDB reference (embeddings stored in ChromaDB, not in PostgreSQL)
    chroma_id = models.CharField(max_length=100, unique=True, blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)

    # Full-text index the BM25 arm of the technical-report search filters
    # candidates through (retrieval_enhancements.bm25_search_postgres).
    FTS_INDEX_NAME = 'document_chunks_text_gin'

    class Meta:
        db_table = 'document_chunks'
        ordering = ['document', 'chunk_index']
        indexes = [
            models.Index(fields=['document', 'chunk_index']),
            GinIndex(SearchVector('text', config='english'), name='document_chunks_text_gin'),
        ]




class NewsChunk(models.Model):
    """
    Chunks of news release/article content for RAG/semantic search.
    Embeddings stored in ChromaDB for semantic similarity search.
    """
    CONTENT_TYPES = [
        ('news_release', 'Company News Release'),
        ('news_article', 'External News Article'),
        ('company_news', 'Scraped Company News'),
    ]

    # Link to source (one of these will be set)
    news_release = models.ForeignKey(
        'NewsRelease',
        on_delete=models.CASCADE,
        related_name='chunks',
        null=True,
        blank=True
    )
    news_article = models.ForeignKey(
        'NewsArticle',
        on_delete=models.CASCADE,
        related_name='chunks',
        null=True,
        blank=True
    )
    # Company reference for filtering
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='news_chunks',
        null=True,
        blank=True
    )

    content_type = models.CharField(max_length=20, choices=CONTENT_TYPES)

    # Chunk metadata
    chunk_index = models.IntegerField()  # Order within the news item
    section_title = models.CharField(max_length=500, blank=True)

    # Content
    text = models.TextField()
    token_count = models.IntegerField()

    # ChromaDB reference
    chroma_id = models.CharField(max_length=100, unique=True, blank=True, null=True)

    # Source metadata for search results
    source_title = models.CharField(max_length=500)
    # 500, not Django's 200 default, for the same reason Document.file_url was
    # widened: SEDAR and investor-relations PDF links routinely run past 200
    # characters. Migrating news chunks off document_chunks failed on three
    # documents with "value too long for type character varying(200)" because
    # Document.file_url holds 500 and this field truncated it.
    source_url = models.URLField(max_length=500, blank=True)
    source_date = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    # Name of the full-text index the keyword arm of the news retriever
    # filters through (retrieval_enhancements.bm25_search_postgres). The
    # expression must match the SearchVector the query annotates, or the
    # planner scans the 284 MB table (3-4 s a term, measured 2026-10-14).
    FTS_INDEX_NAME = 'news_chunks_text_fts_gin'

    class Meta:
        db_table = 'news_chunks'
        ordering = ['company', 'source_date', 'chunk_index']
        indexes = [
            models.Index(fields=['company', 'content_type']),
            models.Index(fields=['source_date']),
            GinIndex(SearchVector('text', config='english'), name='news_chunks_text_fts_gin'),
        ]

    def __str__(self):
        return f"Chunk {self.chunk_index} of {self.source_title[:50]}"




class DocumentProcessingJob(models.Model):
    """Track document processing jobs for admin interface"""

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        # Rejected by a superuser from the document queue before the GPU picked
        # it up. Distinct from 'failed', which means processing was attempted.
        # Both the orchestrator and the worker select strictly on
        # status='pending', so a cancelled job is never claimed.
        ('cancelled', 'Cancelled'),
    ]

    DOCUMENT_TYPE_CHOICES = [
        ('ni43101', 'NI 43-101 Technical Report'),
        ('pea', 'Preliminary Economic Assessment'),
        ('news_release', 'News Release'),
        ('financial_statement', 'Financial Statement'),
        # Financial-document pipeline (core/tasks_financials.py). The GPU
        # worker maps these onto Document.document_type 'mda' and
        # 'annual_report'; 'financial_statement' maps to 'financial_stmt'.
        ('mda', 'MD&A'),
        ('annual_report', 'Annual Report'),
        # Information-circular pipeline (core/tasks_circulars.py); the GPU
        # worker stores it as Document.document_type 'info_circular'.
        ('info_circular', 'Information Circular'),
        ('presentation', 'Presentation'),
        ('fact_sheet', 'Fact Sheet'),
        ('other', 'Other'),
    ]

    # Job details
    url = models.URLField(max_length=500)
    document_type = models.CharField(max_length=30, choices=DOCUMENT_TYPE_CHOICES, default='ni43101')
    company_name = models.CharField(max_length=200, blank=True, help_text="Leave blank for auto-detection")
    project_name = models.CharField(max_length=200, blank=True, help_text="Leave blank for auto-detection")

    # Status tracking
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    progress_message = models.TextField(blank=True, help_text="Current processing step")
    error_message = models.TextField(blank=True)
    # Bounded automatic retries for transient failures only — timeouts, 5xx,
    # connection errors and worker crashes. A 403, 404, unsupported media type
    # or Docling pipeline failure is a property of the document or the host and
    # will fail identically on a retry, so those stay terminal rather than
    # burning GPU minutes to reconfirm it. See cleanup_stuck_jobs_task.
    retry_count = models.PositiveIntegerField(default=0)

    # Results
    document = models.ForeignKey(Document, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='processing_jobs')
    resources_created = models.IntegerField(default=0)
    chunks_created = models.IntegerField(default=0)

    # Timing
    created_at = models.DateTimeField(auto_now_add=True)
    # When the job last went into the queue: its creation, or the last time
    # it was put back to pending (a requeue, the flag page's resubmit, a
    # transient retry, requeue_failed_jobs). The GPU orchestrator's batch
    # rules read it, falling back to created_at for rows from before the
    # field (2026-12-09): a revived job keeps its first created_at, and read
    # by that a months-old job looked overdue and started a droplet on a day
    # with no batch. Whoever sets a job pending sets this too.
    queued_at = models.DateTimeField(null=True, blank=True, default=timezone.now)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    processing_time_seconds = models.IntegerField(null=True, blank=True)

    # User tracking
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        db_table = 'document_processing_jobs'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', '-created_at']),
            models.Index(fields=['created_by', '-created_at']),
        ]

    def __str__(self):
        return f"{self.get_status_display()}: {self.url[:50]}..."

    @property
    def duration_display(self):
        """Human-readable processing duration"""
        if self.processing_time_seconds:
            minutes = self.processing_time_seconds // 60
            seconds = self.processing_time_seconds % 60
            if minutes > 0:
                return f"{minutes}m {seconds}s"
            return f"{seconds}s"
        return "-"


# ============================================================================
# REAL-TIME FORUM MODELS
# ============================================================================




# ============================================================================
# NEWS ARTICLES MODELS
# ============================================================================

class NewsSource(models.Model):
    """Configuration for news scraping sources"""
    name = models.CharField(max_length=200, help_text="Display name for the source")
    url = models.URLField(unique=True, help_text="Base URL of the news source")
    is_active = models.BooleanField(default=True, help_text="Whether to include in scraping")

    # Scraping configuration
    scrape_selector = models.CharField(
        max_length=500,
        blank=True,
        help_text="CSS selector for article links (optional, for advanced configuration)"
    )

    # Tracking
    last_scraped_at = models.DateTimeField(null=True, blank=True)
    last_scrape_status = models.CharField(max_length=50, blank=True)
    articles_found_last_scrape = models.IntegerField(default=0)

    # Meta
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_news_sources'
    )

    class Meta:
        db_table = 'news_sources'
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({'Active' if self.is_active else 'Inactive'})"




class NewsArticle(models.Model):
    """Scraped news articles from mining news sources"""
    title = models.CharField(max_length=500)
    url = models.URLField(unique=True, max_length=500, help_text="URL to the full article")
    source = models.ForeignKey(
        NewsSource,
        on_delete=models.CASCADE,
        related_name='articles'
    )

    # Article metadata
    published_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Publication date from the source"
    )
    author = models.CharField(max_length=200, blank=True)
    summary = models.TextField(blank=True, help_text="Article excerpt or summary if available")
    image_url = models.URLField(blank=True, max_length=500, help_text="Featured image URL if available")

    # Categorization (optional)
    tags = models.JSONField(default=list, blank=True, help_text="Tags or categories from source")

    # Tracking
    scraped_at = models.DateTimeField(auto_now_add=True)
    is_visible = models.BooleanField(default=True, help_text="Whether to show in the feed")

    class Meta:
        db_table = 'news_articles'
        ordering = ['-published_at', '-scraped_at']
        indexes = [
            models.Index(fields=['-published_at']),
            models.Index(fields=['source', '-published_at']),
            models.Index(fields=['is_visible', '-published_at']),
        ]

    def __str__(self):
        return self.title[:100]

    @property
    def source_name(self):
        return self.source.name if self.source else "Unknown"




class NewsScrapeJob(models.Model):
    """Track scraping job execution"""
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    triggered_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="User who triggered manual scrape, null for scheduled"
    )
    is_scheduled = models.BooleanField(default=False, help_text="Whether this was a scheduled job")

    # Results
    sources_processed = models.IntegerField(default=0)
    articles_found = models.IntegerField(default=0)
    articles_new = models.IntegerField(default=0)
    errors = models.JSONField(default=list, blank=True)

    # Timing
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'news_scrape_jobs'
        ordering = ['-created_at']

    def __str__(self):
        return f"Scrape Job {self.id} - {self.status}"

    # The scrape task's hard time limit is ten minutes, so a row still
    # pending or running two hours after it was created belongs to a process
    # that died. A worker restart mid-run (acks_late) leaves its row
    # `running`; the broker hands the task out again two hours later under a
    # new row, and the old one stayed `running` for good (3786 on
    # 2026-11-28, 3789 on 2026-11-29), which made `manage.py
    # scrape_mining_news` refuse to start.
    STALE_AFTER = timedelta(hours=2)

    @classmethod
    def close_stale(cls, now=None) -> int:
        """Mark pending or running rows older than STALE_AFTER failed.
        Returns how many. A manual trigger's row still waiting in a busy
        queue is reset to pending by the task when it starts."""
        now = now or timezone.now()
        closed = 0
        for job in cls.objects.filter(status__in=('pending', 'running'),
                                      created_at__lt=now - cls.STALE_AFTER):
            job.errors = list(job.errors or []) + [
                f'still {job.status} {cls.STALE_AFTER} after it was created: '
                f'the process running it stopped (worker restart or crash)']
            job.status = 'failed'
            job.completed_at = now
            job.save(update_fields=['status', 'completed_at', 'errors'])
            closed += 1
        return closed


# ============================================================================
# COMPANY PORTAL MODELS (Resources, Events, Subscriptions)
# ============================================================================




class NewsReleaseFlag(models.Model):
    """
    Tracks news releases flagged for potential financing announcements.
    Superusers review these and can create Financing records from them.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending Review'),
        ('reviewed_financing', 'Confirmed Financing - Created'),
        ('reviewed_false_positive', 'False Positive - Dismissed'),
    ]

    news_release = models.OneToOneField(
        NewsRelease,
        on_delete=models.CASCADE,
        related_name='financing_flag'
    )
    
    # Detection metadata
    flagged_at = models.DateTimeField(auto_now_add=True)
    detected_keywords = models.JSONField(
        default=list,
        help_text="List of financing keywords that triggered the flag"
    )

    # Jev decision-model verdict (core/financing_decisions.py). Null / '' on
    # flags created before 2026-09-23 or while Jev was unavailable.
    DETECTION_SOURCES = [
        ('keywords', 'Keywords'),
        ('jev', 'Jev'),
        ('both', 'Keywords + Jev'),
    ]
    detection_source = models.CharField(
        max_length=10, choices=DETECTION_SOURCES, default='keywords',
        help_text='What produced the flag: the title keyword list, the Jev decision model, or both',
    )
    jev_probability = models.FloatField(
        null=True, blank=True,
        help_text="Jev's probability (0-1) that the release announces a financing; null when Jev did not run",
    )
    jev_financing_type = models.CharField(max_length=30, blank=True, default='')
    jev_stage = models.CharField(
        max_length=10, blank=True, default='',
        help_text="'new' announcement, 'update' on a round announced earlier, or 'none'",
    )
    jev_model = models.CharField(
        max_length=60, blank=True, default='',
        help_text='Versioned model id the API reported, for calibration across releases',
    )

    # Terms Claude read out of the release text (core/financing_extraction.py):
    # stage, type, structures with prices and warrant terms, dates, agent,
    # tranche and upsize figures. The review forms pre-fill from this; the
    # reviewer confirms. Cached here so reopening a form costs nothing.
    extracted_terms = models.JSONField(null=True, blank=True)
    extracted_at = models.DateTimeField(null=True, blank=True)
    extraction_model = models.CharField(max_length=60, blank=True, default='')

    # Review workflow
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='pending'
    )
    reviewed_by = models.ForeignKey(
        'User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_news_flags'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    
    # Link to created financing record (if confirmed)
    created_financing = models.ForeignKey(
        Financing,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='source_flag'
    )
    
    # Review notes
    review_notes = models.TextField(blank=True)
    
    class Meta:
        db_table = 'news_release_flags'
        ordering = ['-flagged_at']
        indexes = [
            models.Index(fields=['status', '-flagged_at']),
        ]
    
    def __str__(self):
        return f"Flag: {self.news_release.company.name} - {self.news_release.title[:50]}"
    
    def mark_as_financing(self, reviewer, financing_record, notes=''):
        """Mark as confirmed financing and link to created Financing record"""
        from django.utils import timezone
        
        self.status = 'reviewed_financing'
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.created_financing = financing_record
        self.review_notes = notes
        # Only the review columns: a full save() from a reviewer's stale
        # copy overwrote extracted_terms the auto-fill had just written
        # (audit 2026-10-24).
        self.save(update_fields=['status', 'reviewed_by', 'reviewed_at',
                                 'created_financing', 'review_notes'])
    
    def dismiss_as_false_positive(self, reviewer, notes='', suppress=True):
        """Dismiss as false positive.

        `suppress` records the release in DismissedNewsURL so a duplicate of
        it is not flagged again. The bulk clear passes False: it was used for
        steps of rounds already on file (10 announcements, 7 upsizes and 2
        tranche closings on 2026-09-26 alone), and every row it wrote put a
        genuine financing title on the suppression list.
        """
        from django.utils import timezone

        self.status = 'reviewed_false_positive'
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.review_notes = notes
        self.save()

        if suppress:
            DismissedNewsURL.record(self.news_release, 'false_positive', reviewer)


class NewsReportFlag(models.Model):
    """
    Tracks news releases flagged for potential technical reports
    (NI 43-101, PEA, PFS, DFS, MRE, etc.).
    Superusers review these, submit the report PDF URL, and the existing
    docling GPU pipeline ingests the document into the vector DB.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending Review'),
        ('reviewed_processed', 'Submitted for Processing'),
        ('reviewed_false_positive', 'False Positive - Dismissed'),
    ]

    REPORT_TYPE_CHOICES = [
        ('ni43101', 'NI 43-101 Technical Report'),
        ('pea', 'Preliminary Economic Assessment'),
        ('pfs', 'Prefeasibility Study'),
        ('dfs', 'Definitive Feasibility Study'),
        ('mre', 'Mineral Resource Estimate'),
        ('other', 'Other Technical Report'),
    ]

    news_release = models.OneToOneField(
        NewsRelease,
        on_delete=models.CASCADE,
        related_name='report_flag'
    )

    flagged_at = models.DateTimeField(auto_now_add=True)
    detected_keywords = models.JSONField(
        default=list,
        help_text="List of technical-report keywords that triggered the flag"
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='pending'
    )
    reviewed_by = models.ForeignKey(
        'User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_report_flags'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    # Set when the superuser submits the report PDF URL for docling processing
    report_url = models.URLField(max_length=2000, blank=True, default='')
    report_type = models.CharField(
        max_length=20,
        choices=REPORT_TYPE_CHOICES,
        blank=True,
        default=''
    )
    processing_job = models.ForeignKey(
        'DocumentProcessingJob',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='source_report_flags'
    )

    review_notes = models.TextField(blank=True)

    # ---- Automated report hunt -------------------------------------------
    # The flag records a news release whose title mentions a technical report.
    # The report itself is a separate document on the company's website, so
    # these fields track the search for it. See mcp_servers/report_hunter.py.

    HUNT_STATUS_CHOICES = [
        ('pending', 'Not yet searched'),
        ('found', 'Candidates found, awaiting review'),
        ('auto_queued', 'High-confidence candidate queued for processing'),
        # A Jev-only pick that cleared every gate, held for a superuser's
        # approval rather than queued (core/report_queue.py). The hunt never
        # revisits a flag in this state.
        ('awaiting_approval', "Jev's pick awaiting approval"),
        # Approved by a superuser; the next nightly hunt queues it at its
        # start so the job rides the night's droplet (approve_pick without
        # process_now). Never re-hunted either.
        ('approved', 'Approved, queued for the next nightly batch'),
        ('not_found', 'Searched, nothing found yet'),
        ('exhausted', 'Filing window closed without finding a report'),
        ('not_expected', 'Release does not imply a filed report'),
    ]

    DOCUMENT_CATEGORY_CHOICES = [
        ('filed', 'Report filed — exists now'),
        ('results', 'Results announced — report due within 45 days'),
        ('forward', 'Forward-looking — no report to find'),
        ('unknown', 'Unclassified'),
    ]

    document_category = models.CharField(
        max_length=20, choices=DOCUMENT_CATEGORY_CHOICES, blank=True, default='',
        help_text="What the release title implies about whether a report exists"
    )
    project_name = models.CharField(
        max_length=200, blank=True, default='',
        help_text="Project the release refers to, matched against the company's Project rows"
    )
    hunt_status = models.CharField(
        max_length=20, choices=HUNT_STATUS_CHOICES, default='pending', db_index=True
    )
    hunt_attempts = models.PositiveIntegerField(default=0)
    last_hunt_at = models.DateTimeField(null=True, blank=True)
    # Indexed because the scheduled hunt selects on it every run.
    next_hunt_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # release_date + 45 days per NI 43-101 s.4.2, plus grace. Past this with
    # nothing found, the hunt stops rather than crawling the site forever.
    expected_filing_by = models.DateField(null=True, blank=True)
    candidates = models.JSONField(
        default=list, blank=True,
        help_text="Ranked candidate documents: url, text, score, score_reasons"
    )

    class Meta:
        db_table = 'news_report_flags'
        ordering = ['-flagged_at']
        indexes = [
            models.Index(fields=['status', '-flagged_at']),
            # The scheduled hunt filters on exactly this pair.
            models.Index(fields=['status', 'next_hunt_at'], name='nrf_status_next_hunt_idx'),
        ]

    def __str__(self):
        return f"ReportFlag: {self.news_release.company.name} - {self.news_release.title[:50]}"

    def mark_as_processed(self, reviewer, job, report_url, report_type, notes=''):
        """Mark as submitted for docling processing and link the job."""
        from django.utils import timezone

        self.status = 'reviewed_processed'
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.processing_job = job
        self.report_url = report_url
        self.report_type = report_type
        self.review_notes = notes
        self.save()

    def dismiss_as_false_positive(self, reviewer, notes=''):
        """Dismiss as false positive (separate dismissal scope from financing flags)."""
        from django.utils import timezone

        self.status = 'reviewed_false_positive'
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.review_notes = notes
        self.save()

        # Record URL/title as dismissed under the 'report_false_positive' scope
        # so it does NOT suppress financing flags on the same URL (and vice versa).
        DismissedNewsURL.record(self.news_release, 'report_false_positive', reviewer)


class DismissedNewsURL(models.Model):
    # Unique per (url, reason) so the same URL can be dismissed independently
    # under the financing-flag scope ('false_positive') and the technical-report
    # scope ('report_false_positive') without one suppressing the other.
    url = models.URLField(max_length=2000, db_index=True)
    normalized_url = models.CharField(max_length=500, blank=True, db_index=True)
    title = models.CharField(max_length=500, blank=True)
    normalized_title = models.CharField(max_length=500, blank=True, db_index=True)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="dismissed_news_urls")
    dismissed_at = models.DateTimeField(auto_now_add=True)
    dismissed_by = models.ForeignKey("User", on_delete=models.SET_NULL, null=True, blank=True)
    reason = models.CharField(max_length=100, default="false_positive")
    # Date of the dismissed release, so a title or slug match can be limited to
    # releases near it in time (see is_similar_to_dismissed). Null on rows the
    # 0085 backfill could not join to a NewsRelease.
    release_date = models.DateField(null=True, blank=True)

    # How far apart two releases may be for a dismissal of one to suppress the
    # other. True duplicates (a repost, the same release on a second URL) sit
    # 0-8 days apart; the September 2026 releases the unbounded gate dropped
    # were 43 (Clean Air closing), 46 (White Gold PEA filing), 199
    # (Perseverance upsize) and 200 (Grizzly placement) days after the
    # dismissal they "matched".
    SUPPRESS_WINDOW_DAYS = 14

    class Meta:
        db_table = "dismissed_news_urls"
        constraints = [
            models.UniqueConstraint(fields=['url', 'reason'], name='uniq_dismissed_url_reason'),
        ]

    def __str__(self):
        return self.url

    @classmethod
    def record(cls, news_release, reason, reviewer=None):
        """Record a dismissed release under `reason`; returns the row or None."""
        if not (news_release and news_release.url):
            return None
        url = news_release.url
        title = news_release.title or ''
        dismissed, created = cls.objects.get_or_create(
            url=url,
            reason=reason,
            defaults={
                'company': news_release.company,
                'dismissed_by': reviewer,
                'title': title[:500],
                'normalized_url': cls.normalize_url(url)[:500],
                'normalized_title': cls.normalize_title(title)[:500],
                'release_date': news_release.release_date,
            }
        )
        if not created:
            changed = []
            # Fill a title the row was created without
            if not dismissed.title and title:
                dismissed.title = title[:500]
                dismissed.normalized_title = cls.normalize_title(title)[:500]
                changed += ['title', 'normalized_title']
            if dismissed.release_date is None and news_release.release_date:
                dismissed.release_date = news_release.release_date
                changed.append('release_date')
            if changed:
                dismissed.save(update_fields=changed)
        return dismissed

    def save(self, *args, **kwargs):
        # Auto-generate normalized fields on save
        if self.url and not self.normalized_url:
            self.normalized_url = self.normalize_url(self.url)
        if self.title and not self.normalized_title:
            self.normalized_title = self.normalize_title(self.title)
        super().save(*args, **kwargs)

    @staticmethod
    def normalize_url(url):
        """Normalize URL for comparison - remove trailing slashes, query params, and common suffixes"""
        import re
        from urllib.parse import urlparse, urlunparse

        if not url:
            return ''

        # Parse URL
        parsed = urlparse(url)

        # WordPress puts the post date in the path, so a repost lives under a
        # different /YYYY/MM/DD/: Capacitor's "Bloom Project update" at
        # /2026/09/15/...-cad/ and again at /2026/09/23/...-cad-2/. Drop the
        # date directories so the two share a slug.
        path = re.sub(r'/(?:19|20)\d{2}/\d{1,2}(?:/\d{1,2})?(?=/)', '', parsed.path)

        # Remove query string and fragment
        normalized = urlunparse((parsed.scheme, parsed.netloc, path, '', '', ''))

        # Remove trailing slashes
        normalized = normalized.rstrip('/')

        # Remove common WordPress duplicate suffixes like -2, -3, -2-2, etc.
        normalized = re.sub(r'-\d+(-\d+)*$', '', normalized)

        # Keep the query parameter that identifies the release. Without it
        # every release on a Q4 / index.php?content_id= site normalised to one
        # address, so one dismissal matched all of them: BeMetals, Aztec and
        # GoldMining each had rows that did.
        id_match = _URL_ID_PARAM.search(parsed.query or '')
        if id_match:
            normalized = f'{normalized}?{id_match.group(0)}'

        return normalized.lower()

    @staticmethod
    def normalize_title(title):
        """Normalize title for comparison - lowercase, remove punctuation, extra spaces"""
        import re

        if not title:
            return ''

        # Lowercase
        normalized = title.lower()

        # Remove common prefixes that vary
        normalized = re.sub(r'^(press release[:\s]*|news[:\s]*)', '', normalized)

        # Remove punctuation except spaces
        normalized = re.sub(r'[^\w\s]', '', normalized)

        # Collapse multiple spaces
        normalized = re.sub(r'\s+', ' ', normalized).strip()

        return normalized

    @classmethod
    def is_similar_to_dismissed(cls, company, url=None, title=None, similarity_threshold=0.85,
                                reason='false_positive', release_date=None, window_days=None):
        """
        Check if a URL or title is similar to any dismissed news for this company,
        within the given dismissal `reason` scope. Financing-flag dismissals
        (reason='false_positive') and report-flag dismissals
        (reason='report_false_positive') are tracked independently.
        Returns (is_similar, matched_dismissed_record) tuple.

        Only the exact URL suppresses unconditionally. A slug or title match
        suppresses only when the two releases are within `window_days`
        (default SUPPRESS_WINDOW_DAYS) of each other: a company's next
        "Announces Private Placement" reads almost exactly like its last one,
        and with no window every dismissed title suppressed its successors
        forever. `release_date` is the date of the release being checked;
        when it is unknown the match counts, as it did before.
        """
        from datetime import timedelta
        from difflib import SequenceMatcher

        window = timedelta(days=cls.SUPPRESS_WINDOW_DAYS if window_days is None else window_days)
        # Company-scoped: unscoped, a URL dismissed for company A suppressed
        # flagging of the identical URL for company B (shared newswire hosts).
        # A company has a few dozen rows at most, so they are compared here.
        rows = list(cls.objects.filter(company=company, reason=reason).order_by('id'))

        def near(row):
            if release_date is None:
                return True
            if row.release_date is not None:
                return abs(release_date - row.release_date) <= window
            # Date unknown (the backfill found no release for 10 of 777 rows).
            # The dismissed release came out on or before the day it was
            # dismissed, so one dated more than the window after that day is
            # certainly outside; anything else is treated as inside.
            if row.dismissed_at is not None:
                return release_date <= timezone.localtime(row.dismissed_at).date() + window
            return True

        # A URL whose identity is '' is a listing or template page (Nevada
        # Lithium's four dismissals are /news-releases/, /investors/news/, ...)
        # and says nothing about which release it is; match on title only.
        if url and news_url_identity(url):
            for row in rows:
                if row.url == url:
                    return True, row

            # Same slug on another address: a repost (-2) or a moved page. The
            # slug is also what WordPress reuses for the next post with the
            # same title, so this match is held to the window like a title.
            normalized_url = cls.normalize_url(url)
            if normalized_url:
                for row in rows:
                    if row.normalized_url == normalized_url and near(row):
                        return True, row

        # Title similarity: the BEST match inside the window, not the first
        # row over the threshold, so the log and any caller see the dismissal
        # this release actually resembles.
        if title:
            normalized_title = cls.normalize_title(title)
            if normalized_title:
                best, best_ratio = None, 0.0
                for row in rows:
                    if not row.normalized_title or not near(row):
                        continue
                    ratio = SequenceMatcher(None, normalized_title, row.normalized_title).ratio()
                    if ratio >= similarity_threshold and ratio > best_ratio:
                        best, best_ratio = row, ratio
                if best is not None:
                    return True, best

        return False, None




# ============================================================================
# COMPANY AUTO-POPULATION & SCRAPING MODELS
# ============================================================================

class CompanyPerson(models.Model):
    """
    Board members, executives, and technical team members for companies.
    Extracted during auto-population process.
    """
    ROLE_TYPES = [
        ('board_director', 'Board Director'),
        ('executive', 'Executive'),
        ('technical_team', 'Technical Team'),
        ('advisor', 'Advisor'),
    ]

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='people'
    )
    full_name = models.CharField(max_length=200)
    role_type = models.CharField(max_length=30, choices=ROLE_TYPES)
    title = models.CharField(max_length=200, blank=True, help_text="Job title, e.g., 'CEO', 'VP Exploration'")
    # Professional designations kept out of the name: 'P.Geo., MBA'.
    credentials = models.CharField(max_length=100, blank=True, default='')
    biography = models.TextField(blank=True)
    # 1000 wide: CDN image URLs run well past the URLField default of 200,
    # and truncating one leaves a broken image rather than no image.
    photo_url = models.URLField(max_length=1000, blank=True)
    photo_file = models.ImageField(upload_to='company_people/', blank=True, null=True)
    linkedin_url = models.URLField(max_length=500, blank=True)
    email = models.EmailField(blank=True)

    # Management tab (core/management_extraction.py, 2026-09-30). The rows the
    # onboarding scraper wrote before then have last_seen_at NULL and are never
    # displayed: a random 25 of them held 12 headlines, nav labels or
    # half-names ("Yukon Metals Announces", "Senior Vice").
    is_director = models.BooleanField(
        default=False,
        help_text="Sits on the board, executive directors included: a 'CEO & Director' "
                  "is role_type executive with this set",
    )
    is_current = models.BooleanField(
        default=True, db_index=True,
        help_text='Listed on the company website at the last check. People who leave '
                  'are kept with this cleared, not deleted',
    )
    last_seen_at = models.DateTimeField(
        null=True, blank=True, db_index=True,
        help_text='When the management extractor last found this person on the site; '
                  'NULL on rows it has never verified',
    )
    # The name as the site last spelled it, folded: what a read matches the
    # row by, so an admin's correction of full_name does not make a new row.
    read_name_key = models.CharField(max_length=200, blank=True, default='')
    admin_locked = models.BooleanField(
        default=False,
        help_text="Edited by an admin: reads keep this row's name, title, bio and visibility "
                  "(set automatically on an admin edit; clear it to let reads update the row)",
    )

    # Extraction metadata
    source_url = models.URLField(max_length=1000, blank=True, help_text="URL where this data was found")
    extraction_confidence = models.FloatField(
        default=1.0,
        validators=[MinValueValidator(0.0), MaxValueValidator(1.0)],
        help_text="Confidence score of extraction (0.0-1.0)"
    )
    extracted_at = models.DateTimeField(null=True, blank=True)
    last_verified_at = models.DateTimeField(null=True, blank=True)

    # Ordering
    display_order = models.IntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'company_people'
        ordering = ['company', 'role_type', 'display_order', 'full_name']
        verbose_name_plural = 'Company People'

    def __str__(self):
        return f"{self.full_name} - {self.title} ({self.company.name})"

    @classmethod
    def displayed(cls, company_id):
        """The people the Management tab shows: verified by the extractor and
        still on the company's website."""
        return cls.objects.filter(company_id=company_id, is_current=True, last_seen_at__isnull=False)




class CompanyDocument(models.Model):
    """
    Documents discovered and processed for companies.
    Stores PDFs, presentations, reports with processing status.
    """
    DOCUMENT_TYPES = [
        ('presentation', 'Corporate Presentation'),
        ('fact_sheet', 'Fact Sheet'),
        ('ni43101', 'NI 43-101 Technical Report'),
        ('financial_report', 'Financial Report'),
        ('annual_report', 'Annual Report'),
        ('quarterly_report', 'Quarterly Report'),
        ('news_release', 'News Release'),
        ('other', 'Other'),
    ]

    PROCESSING_STATUS = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='scraped_documents'
    )
    document_type = models.CharField(max_length=30, choices=DOCUMENT_TYPES)
    title = models.CharField(max_length=500)
    description = models.TextField(blank=True)

    # File storage
    source_url = models.URLField(help_text="Original URL where document was found")
    file_path = models.FileField(upload_to='company_documents/', blank=True, null=True)
    file_size_bytes = models.BigIntegerField(null=True, blank=True)
    file_format = models.CharField(max_length=20, blank=True, help_text="e.g., pdf, pptx")

    # Metadata
    publication_date = models.DateField(null=True, blank=True)
    year = models.IntegerField(null=True, blank=True)
    page_count = models.IntegerField(null=True, blank=True)
    is_latest = models.BooleanField(default=True, help_text="Is this the latest version of this document type?")

    # Processing
    processing_status = models.CharField(max_length=20, choices=PROCESSING_STATUS, default='pending')
    processing_error = models.TextField(blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    # Extracted content (for search/indexing)
    extracted_text = models.TextField(blank=True, help_text="Extracted text content for search")
    thumbnail_url = models.URLField(blank=True)

    # Extraction metadata
    relevance_score = models.FloatField(default=0.0)
    extracted_at = models.DateTimeField(null=True, blank=True)

    # The deck refresh (core/company_decks.py, 2026-11-30): the SHA-256 of the
    # file last read at source_url, so a deck put up again at the same
    # address is processed again and an unchanged one is not.
    content_sha256 = models.CharField(max_length=64, blank=True, default='',
                                      help_text="SHA-256 of the file last read at this address")
    checked_at = models.DateTimeField(null=True, blank=True,
                                      help_text="When the deck refresh last read this address")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'company_documents'
        ordering = ['-publication_date', '-created_at']
        indexes = [
            models.Index(fields=['company', 'document_type']),
            models.Index(fields=['company', 'is_latest']),
        ]

    def __str__(self):
        return f"{self.title} ({self.company.name})"




class ScrapingJob(models.Model):
    """
    Tracks scraping jobs for company auto-population.
    Provides audit trail and status tracking.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('success', 'Success'),
        ('partial', 'Partial Success'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
    ]

    # Target
    company = models.ForeignKey(
        Company,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='scraping_jobs'
    )
    company_name_input = models.CharField(max_length=300, help_text="Original company name or URL input")
    website_url = models.URLField(blank=True, help_text="Target website URL")

    # Which task this job belongs to. The stuck-job cleanup re-queues pending
    # jobs, and without this it could only guess — preview jobs were being
    # re-dispatched through the scrape-AND-SAVE task, silently creating
    # companies nobody asked for.
    JOB_TYPE_CHOICES = [
        ('preview', 'Preview (scrape only)'),
        ('scrape_and_save', 'Scrape and Save'),
    ]
    job_type = models.CharField(
        max_length=20, choices=JOB_TYPE_CHOICES, default='scrape_and_save',
        help_text="Which Celery task should run this job"
    )

    # Status
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')

    # Set when the stuck-job cleanup re-queues this job, so it is re-queued at
    # most once instead of every 30 minutes while the queue is backed up.
    requeued_at = models.DateTimeField(null=True, blank=True)

    # The onboarding request's flag, kept on the row so a re-queue runs the
    # job the way it was asked for. Until 2026-10-24 only the Celery call
    # carried it, and a rescued re-onboard ran as a create (a duplicate company
    # when the name already existed).
    update_existing = models.BooleanField(default=False)

    # Progress tracking
    sections_to_process = models.JSONField(default=list, help_text="List of sections to scrape")
    sections_completed = models.JSONField(default=list)
    sections_failed = models.JSONField(default=list)

    # Results
    data_extracted = models.JSONField(default=dict, help_text="Extracted data before saving to models")
    documents_found = models.IntegerField(default=0)
    people_found = models.IntegerField(default=0)
    news_found = models.IntegerField(default=0)

    # Errors
    error_messages = models.JSONField(default=list)
    error_traceback = models.TextField(blank=True)

    # Timing
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    # User tracking
    initiated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='scraping_jobs'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'scraping_jobs'
        ordering = ['-created_at']

    def __str__(self):
        return f"Scraping: {self.company_name_input} ({self.status})"

    @property
    def duration_seconds(self):
        if self.started_at and self.completed_at:
            return (self.completed_at - self.started_at).total_seconds()
        return None




class FailedCompanyDiscovery(models.Model):
    """
    Tracks failed attempts to discover/scrape companies.
    Useful for retry logic and manual intervention.
    """
    company_name = models.CharField(max_length=300)
    website_url = models.URLField(blank=True)

    # Failure details
    failure_reason = models.TextField()
    attempts = models.IntegerField(default=1)
    last_attempted_at = models.DateTimeField(auto_now=True)

    # Resolution
    resolved = models.BooleanField(default=False)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='resolved_discoveries'
    )
    resolution_notes = models.TextField(blank=True)

    # Link to successful company if resolved
    resolved_company = models.ForeignKey(
        Company,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='failed_discoveries'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'failed_company_discoveries'
        ordering = ['-last_attempted_at']
        verbose_name_plural = 'Failed Company Discoveries'

    def __str__(self):
        return f"Failed: {self.company_name} ({self.attempts} attempts)"




class CompanyVerificationLog(models.Model):
    """
    Tracks verification results for onboarded companies.
    Used to identify companies that need manual review.
    """
    STATUS_CHOICES = [
        ('complete', 'Complete'),
        ('incomplete', 'Incomplete'),
        ('needs_review', 'Needs Review'),
        ('error', 'Error'),
    ]

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='verification_logs'
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='incomplete')
    overall_score = models.IntegerField(default=0)  # 0-100 completeness score

    # Detailed issues (JSON array)
    issues = models.JSONField(default=list, blank=True)

    # Auto-fixes applied (JSON array of strings)
    fixes_applied = models.JSONField(default=list, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'company_verification_logs'
        ordering = ['-created_at']
        verbose_name = 'Company Verification Log'
        verbose_name_plural = 'Company Verification Logs'

    def __str__(self):
        return f"Verification: {self.company.name} ({self.status}, score: {self.overall_score})"


# ============================================================================
# METALS PRICING
# ============================================================================




# ============================================================================
# FAILED TASK LOG - Dead Letter Queue for Celery
# ============================================================================

class FailedTaskLog(models.Model):
    """
    Stores permanently failed Celery tasks for review and potential reprocessing.
    Acts as a 'dead letter queue' for tasks that failed after all retries.
    """
    task_name = models.CharField(max_length=255, db_index=True)
    task_id = models.CharField(max_length=255, unique=True)
    args = models.TextField(blank=True, default='')
    kwargs = models.TextField(blank=True, default='')
    exception_type = models.CharField(max_length=255)
    exception_message = models.TextField()
    traceback = models.TextField()

    # Status for manual review
    STATUS_CHOICES = [
        ('pending', 'Pending Review'),
        ('reviewed', 'Reviewed'),
        ('reprocessed', 'Reprocessed'),
        ('ignored', 'Ignored'),
    ]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True)
    review_notes = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='reviewed_failed_tasks'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'failed_task_log'
        ordering = ['-created_at']
        verbose_name = 'Failed Task Log'
        verbose_name_plural = 'Failed Task Logs'
        indexes = [
            models.Index(fields=['task_name', '-created_at'], name='failedtask_name_date_idx'),
            models.Index(fields=['status', '-created_at'], name='failedtask_status_date_idx'),
        ]

    def __str__(self):
        return f"{self.task_name} ({self.task_id[:8]}...) - {self.status}"


class NewsCrawlCheck(models.Model):
    """The last deep check of a company's news crawl: the daily crawl run
    over 12 months and compared with the releases on file
    (core/news_crawl_health.py). One row a company, rewritten at each check."""

    VERDICTS = [
        ('ok', "The site's releases are on file"),
        ('quiet', 'Nothing on the site in the window, nothing missing'),
        ('missing', 'The site shows releases we do not hold'),
        ('undated', 'Releases read without a date (never stored)'),
        ('blind', 'The crawl reads nothing from the site'),
        ('error', 'The check itself failed'),
    ]

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='news_crawl_check')
    checked_at = models.DateTimeField(db_index=True)
    verdict = models.CharField(max_length=10, choices=VERDICTS, db_index=True)
    items = models.PositiveIntegerField(default=0, help_text='Items the crawler returned over 12 months')
    dated = models.PositiveIntegerField(default=0)
    missing = models.PositiveIntegerField(default=0, help_text='Dated items that are not on file')
    newest_on_site = models.DateField(null=True, blank=True)
    newest_on_file = models.DateField(null=True, blank=True)
    read_from = models.CharField(max_length=500, blank=True, default='', help_text='The listing the crawl read')
    note = models.TextField(blank=True, default='')
    # The problem verdict ADMIN_EMAIL was last told about ('' when none):
    # a company is mailed when its verdict changes, not every fortnight.
    notified_verdict = models.CharField(max_length=10, blank=True, default='')
    wide_scrape_at = models.DateTimeField(null=True, blank=True,
                                          help_text='When the check last queued the 48-month scrape')

    class Meta:
        db_table = 'news_crawl_checks'
        ordering = ['-checked_at']
        verbose_name = 'News crawl check'
        verbose_name_plural = 'News crawl checks'

    def __str__(self):
        return f'{self.company.name}: {self.verdict} ({self.checked_at:%Y-%m-%d})'


class HeldNewsItem(models.Model):
    """An item a company's own website listed that the crawl did not store as
    a release, because it is not like that company's releases
    (core/news_guard.py). Kept so that nothing is dropped unseen: the list
    is what a compromised site is publishing, and the place to let in a real
    release the rule got wrong. One row an address; a later crawl that
    meets it again only moves `last_seen`."""

    REASONS = [
        ('out_of_character', "A part of the site none of its releases is in, and the headline does not name it"),
        ('script', 'Headline not in Latin script'),
    ]
    STATUSES = [
        ('held', 'Held'),
        ('allowed', 'Allowed: a real release'),
        ('dismissed', 'Dismissed: not a release'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='held_news_items')
    url = models.URLField(max_length=500)
    title = models.CharField(max_length=500, blank=True, default='')
    release_date = models.DateField(null=True, blank=True)
    reason = models.CharField(max_length=20, choices=REASONS)
    status = models.CharField(max_length=10, choices=STATUSES, default='held', db_index=True)
    first_seen = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(default=timezone.now)
    times_seen = models.PositiveIntegerField(default=1)
    reviewed_by = models.ForeignKey(User, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'held_news_items'
        ordering = ['-last_seen']
        constraints = [models.UniqueConstraint(fields=['company', 'url'], name='held_news_item_company_url')]
        verbose_name = 'Held news item'
        verbose_name_plural = 'Held news items'

    def __str__(self):
        return f'{self.company.name}: {self.title[:60]} ({self.status})'


class ReleaseDateFlag(models.Model):
    """A release whose stored date and the dateline of its own text fall on
    the same day of the year in different years (core/release_date_flags.py,
    2026-11-28). A listing that prints no year gets the most recent such day
    (infer_year_for_month_day), so a history crawl stores a release of 2023
    under this year; and a dateline has typos of its own (Nuvau's January
    2026 release reads "2025"). Flagged for a person to read, never changed
    by itself: Django admin, "Release date flags", with an action that sets
    the date to the dateline and one that dismisses the flag."""

    STATUSES = [
        ('open', 'Open'),
        ('applied', 'Set to the dateline'),
        ('dismissed', 'Dismissed: the stored date stands'),
    ]

    release = models.OneToOneField(NewsRelease, on_delete=models.CASCADE, related_name='date_flag')
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='release_date_flags')
    stored_date = models.DateField(help_text='The release date on file when it was flagged')
    dateline_date = models.DateField(help_text="The first full date past the headline in the release's text")
    address_date = models.DateField(null=True, blank=True, help_text="A date the release's address states, if any")
    status = models.CharField(max_length=10, choices=STATUSES, default='open', db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'release_date_flags'
        ordering = ['status', '-created_at']
        verbose_name = 'Release date flag'
        verbose_name_plural = 'Release date flags'

    def __str__(self):
        return f'{self.company.name}: release {self.release_id} {self.stored_date} vs {self.dateline_date}'

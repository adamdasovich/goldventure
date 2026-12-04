"""
Socrates tools over the site's own listings, reports and events (2026-11-07).

  properties_search   mineral properties listed on the Prospectors EX exchange:
                      active listings only, with the fields the public board
                      shows; one listing in detail by slug
  reports_weekly      the Friday Weekly Snapshot (WeeklyIndustryReport's frozen
                      data_snapshot), the executive summary and a digest, or
                      one section in full
  events_upcoming     company webinars and live events on the platform, and the
                      conferences, AGMs and roadshows companies list on their
                      profiles
  company_web_read    one page of a covered company's own website, refused
                      for any other host (added 2026-11-07 with the web tools);
                      a PDF there is read for its text since 2026-11-30

The audit of 2026-11-07 found none of these tables reachable from chat, so
"is there a gold property for option in BC" or "what happened in the sector
last week" had no answer although the pages exist. Every tool is read-only
and every row carries the URL of its page. Nothing here is tier-gated: the
listings board, the weekly report and the events are free on the site.
"""

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import unquote

from django.db.models import Q
from django.utils import timezone

from .base import BaseMCPServer
from .data_filter import source_block


def _f(value) -> Optional[float]:
    return float(value) if value is not None else None


def _iso(value) -> Optional[str]:
    return value.isoformat() if value else None


def _choice(value: Optional[str], choices) -> Optional[str]:
    """The code for `value`, given as a code or as its label ("gold",
    "Gold", "rare earth elements"); None when nothing matches."""
    wanted = (value or '').strip().lower().replace('-', ' ').replace('_', ' ')
    if not wanted:
        return None
    for code, label in choices:
        if wanted in (code.lower().replace('_', ' '), str(label).lower()):
            return code
    for code, label in choices:
        if wanted in str(label).lower():
            return code
    return None


def _trim(value: Any, limit: int) -> Any:
    """Lists cut to `limit` rows (a marker counts the rest), recursively."""
    if isinstance(value, list):
        out = [_trim(v, limit) for v in value[:limit]]
        if len(value) > limit:
            out.append({'_more': len(value) - limit})
        return out
    if isinstance(value, dict):
        return {k: _trim(v, limit) for k, v in value.items()}
    return value


# Snapshot keys never returned: a duplicate of `attention` kept for older
# readers, and two methodology notes about it.
WEEKLY_HIDDEN_KEYS = frozenset({'ga4_top_companies', 'attention_excluded_countries', 'attention_ranked_by'})

# Snapshot keys handed over under another name. The report stores a round's
# price against the stock's as `discount_pct` (the page and the email label
# it "vs market"), positive when the round is priced ABOVE the market: asked
# "at what discount", Socrates read three premiums as discounts on
# 2026-11-27. Stored reports keep the key; the model gets one that says
# what the figure is.
WEEKLY_RENAMED_KEYS = {'discount_pct': 'price_vs_market_pct'}
WEEKLY_PRICE_NOTE = ('price_vs_market_pct is the round\'s price against the stock\'s price when the report '
                     'was built: negative is a discount to the market, positive a premium over it.')


def _rename_keys(value):
    if isinstance(value, list):
        return [_rename_keys(v) for v in value]
    if isinstance(value, dict):
        return {WEEKLY_RENAMED_KEYS.get(k, k): _rename_keys(v) for k, v in value.items()}
    return value


def _mentions(value, key):
    if isinstance(value, list):
        return any(_mentions(v, key) for v in value)
    if isinstance(value, dict):
        return key in value or any(_mentions(v, key) for v in value.values())
    return False

# company_web_read: how much of a page and how many of its links reach the
# model, how long a read is kept, and the links that are files, not pages.
COMPANY_WEB_MAX_CHARS = 6000
# A PDF on the site (a deck, a fact sheet, a report the platform has not
# processed): a deck's text layer runs 15,000 to 40,000 characters.
COMPANY_WEB_PDF_MAX_CHARS = 30000
COMPANY_WEB_MAX_LINKS = 40
COMPANY_WEB_CACHE_S = 24 * 3600
# A site that will not serve the page to the server: the reader is told so in
# fixed words, with the copy on file named only when there is one.
COMPANY_WEB_REFUSED_STATUSES = frozenset({401, 403, 406, 429, 451})
COMPANY_WEB_REFUSED_LINE = "The company's website declined to show Socrates that page."
COMPANY_WEB_ASSET_SUFFIXES = ('.jpg', '.jpeg', '.png', '.gif', '.svg', '.webp', '.css', '.js', '.zip', '.mp4', '.mp3')

# The digest a question about "last week" gets when it names no section.
WEEKLY_DIGEST_KEYS = ('coverage', 'metals', 'gold_silver_ratio', 'indexes', 'stock_movers', 'material_releases',
                      'financings', 'technical_reports', 'emerging_themes', 'insider_activity')


class SiteToolsServer(BaseMCPServer):
    """Listings, the weekly report and events."""

    def _register_tools(self):
        self.register_tool(
            'properties_search',
            "Mineral properties listed for sale, option, joint venture or lease on the platform's "
            "Prospectors EX exchange (active listings only). Filter by mineral, country, province or "
            "state, listing type, exploration stage, maximum asking price, or words in the title and "
            "description; or pass a listing's slug for its full detail (geology, work done, assays, "
            "deal terms). Every row has the listing's URL: link it. A listing is the seller's own "
            "description, not a verified fact.",
            {
                'type': 'object',
                'properties': {
                    'query': {'type': 'string', 'description': 'Words to find in the title, summary, description or location'},
                    'mineral': {'type': 'string', 'description': 'Primary or secondary mineral, e.g. gold, copper, lithium, uranium'},
                    'country': {'type': 'string', 'description': 'Country name or ISO code, e.g. Canada or CA'},
                    'province': {'type': 'string', 'description': 'Province or state, e.g. British Columbia, Nevada'},
                    'listing_type': {'type': 'string', 'enum': ['sale', 'option', 'joint_venture', 'lease']},
                    'stage': {'type': 'string', 'enum': ['grassroots', 'early', 'advanced', 'development', 'past_producer']},
                    'max_price': {'type': 'number', 'description': 'Maximum asking price in the listing currency'},
                    'slug': {'type': 'string', 'description': 'One listing in full, by the slug from an earlier result'},
                    'limit': {'type': 'integer', 'description': 'Listings to return (default 10, max 30)'},
                },
            },
            self._properties_search,
        )
        self.register_tool(
            'reports_weekly',
            "The platform's Friday Weekly Snapshot: the sector's week in numbers. Without a section it "
            "returns the executive summary and a digest (metals, the JMI indexes, top stock movers, "
            "material releases, financings, new technical reports, themes, insider activity). Name a "
            "section for it in full: stock_movers, metals, indexes, financings, technical_reports, "
            "material_releases, emerging_themes, breadth, open_financings, warrant_radar, reports_due, "
            "release_mix, financial_filings, insider_activity, attention, previous_week. Defaults to "
            "the latest week; pass week_ending (a Friday, YYYY-MM-DD) for an earlier one. Link the "
            "report URL.",
            {
                'type': 'object',
                'properties': {
                    'week_ending': {'type': 'string', 'description': 'YYYY-MM-DD; the report for the week ending on or before this date'},
                    'section': {'type': 'string', 'description': 'One section in full (see the list above)'},
                    'limit': {'type': 'integer', 'description': 'Rows per list (default 5 in the digest, 15 for a section; max 50)'},
                },
            },
            self._reports_weekly,
        )
        self.register_tool(
            'company_web_read',
            "Read one page or PDF of a covered company's OWN website (its home page, a project page, its "
            "investor or presentations page, a deck or fact sheet PDF): for what the platform has not "
            "stored or may hold an older copy of. A PDF comes back as its text, page by page, with the "
            "processed copy on file when there is one. Only the company's own site can be read; another "
            "site is refused. Returns the text and, for a page, the site's other links (pass one's path as "
            "`page` to read it). The text is the company's own claims, not verified facts: say so when you "
            "use it, and link the page.",
            {
                'type': 'object',
                'properties': {
                    'company': {'type': 'string', 'description': 'Company name, ticker or id'},
                    'page': {'type': 'string', 'description': (
                        "A path on the company's site ('/projects/red-lake') or a full URL on it; "
                        "omit for the home page")},
                },
                'required': ['company'],
            },
            self._company_web_read,
        )
        self.register_tool(
            'events_upcoming',
            "Upcoming company events: live webinars and Q&A sessions hosted on the platform, and the "
            "conferences, AGMs, roadshows, site visits and presentations companies list on their "
            "profiles. Optionally one company, and how many days ahead (default 60). Each row has the "
            "date, the company, the format or venue, and the page or registration link.",
            {
                'type': 'object',
                'properties': {
                    'company': {'type': 'string', 'description': 'Optional: a company name, ticker or id'},
                    'days': {'type': 'integer', 'description': 'Days ahead to look (default 60, max 365)'},
                    'limit': {'type': 'integer', 'description': 'Events to return (default 15, max 50)'},
                },
            },
            self._events_upcoming,
        )

    # --------------------------------------------------------------- listings
    def _properties_search(self, query: str = None, mineral: str = None, country: str = None,
                           province: str = None, listing_type: str = None, stage: str = None,
                           max_price: float = None, slug: str = None, limit: int = 10) -> Dict[str, Any]:
        from core.models import PropertyListing

        qs = PropertyListing.objects.filter(status='active').select_related('prospector')
        if slug:
            listing = qs.filter(slug=slug.strip()).first()
            if listing is None:
                return {'found': False, 'error': f'No active listing with slug "{slug}".'}
            return {'found': True, 'listing': self._listing_detail(listing)}

        applied: Dict[str, Any] = {}
        if mineral:
            code = _choice(mineral, PropertyListing.MINERAL_TYPES)
            if code is None:
                return {'found': False, 'error': f'Unknown mineral "{mineral}".',
                        'minerals': [label for _, label in PropertyListing.MINERAL_TYPES]}
            qs = qs.filter(Q(primary_mineral=code) | Q(secondary_minerals__contains=[code]))
            applied['mineral'] = code
        if country:
            code = _choice(country, PropertyListing.COUNTRIES)
            if code is None:
                return {'found': False, 'error': f'No listings can be in "{country}": not a listed country.',
                        'countries': [label for _, label in PropertyListing.COUNTRIES]}
            qs = qs.filter(country=code)
            applied['country'] = code
        if province:
            qs = qs.filter(province_state__icontains=province.strip())
            applied['province'] = province.strip()
        if listing_type:
            code = _choice(listing_type, PropertyListing.LISTING_TYPES)
            if code:
                qs = qs.filter(listing_type=code)
                applied['listing_type'] = code
        if stage:
            code = _choice(stage, PropertyListing.EXPLORATION_STAGES)
            if code:
                qs = qs.filter(exploration_stage=code)
                applied['stage'] = code
        if max_price is not None:
            qs = qs.filter(asking_price__lte=max_price)
            applied['max_price'] = max_price
        if query:
            words = query.strip()
            qs = qs.filter(Q(title__icontains=words) | Q(summary__icontains=words) | Q(description__icontains=words)
                           | Q(region_district__icontains=words) | Q(nearest_town__icontains=words)
                           | Q(province_state__icontains=words))
            applied['query'] = words

        limit = max(1, min(int(limit or 10), 30))
        total = qs.count()
        rows = [self._listing_row(p) for p in qs.order_by('-is_featured', '-published_at', '-id')[:limit]]
        out = {'found': bool(rows), 'total_matches': total, 'returned': len(rows), 'filters': applied,
               'listings': rows, 'board_url': '/properties'}
        if not rows:
            out['message'] = ('No active listing matches. The exchange is small; say so and point the reader '
                              'to the board, which lists every active property.')
        return out

    @staticmethod
    def _listing_row(p) -> Dict[str, Any]:
        location = ', '.join(x for x in (p.region_district, p.province_state, p.get_country_display()) if x)
        return {
            'slug': p.slug,
            'title': p.title,
            'url': f'/properties/{p.slug}',
            'summary': p.summary or None,
            'property_type': p.get_property_type_display(),
            'location': location,
            'primary_mineral': p.get_primary_mineral_display(),
            'secondary_minerals': p.secondary_minerals or [],
            'stage': p.get_exploration_stage_display(),
            'listing_type': p.get_listing_type_display(),
            'asking_price': _f(p.asking_price),
            'currency': p.price_currency,
            'price_negotiable': p.price_negotiable,
            'hectares': _f(p.total_hectares),
            'claims': p.total_claims,
            'has_43_101_report': p.has_43_101_report,
            'prospector': p.prospector.display_name if p.prospector_id else None,
            'prospector_verified': bool(p.prospector_id and p.prospector.is_verified),
            'featured': p.is_featured,
            'listed': _iso(p.published_at.date() if p.published_at else None),
        }

    def _listing_detail(self, p) -> Dict[str, Any]:
        """The public listing page's substance. The seller's own words are
        quoted as source material; contact details are never returned (the
        page routes inquiries through the platform)."""
        row = self._listing_row(p)
        url = row['url']

        def quoted(text, title, n=1500):
            text = (text or '').strip()
            return source_block(text[:n], url=url, title=title) if text else None

        row.update({
            'description': quoted(p.description, p.title, 2500),
            'deposit_type': p.get_deposit_type_display() if p.deposit_type else None,
            'geological_setting': quoted(p.geological_setting, 'Geological setting'),
            'mineralization_style': quoted(p.mineralization_style, 'Mineralization'),
            'work_completed': (p.work_completed or [])[:12],
            'assay_highlights': (p.assay_highlights or [])[:12],
            'historical_production': quoted(p.historical_production, 'Historical production', 800),
            'resource_estimate': quoted(p.resource_estimate, 'Resource estimate', 800),
            'access': p.get_access_type_display() if p.access_type else None,
            'nearest_town': p.nearest_town or None,
            'claim_status': p.claim_status or None,
            'mineral_rights': p.get_mineral_rights_type_display() if p.mineral_rights_type else None,
            'surface_rights_included': p.surface_rights_included,
            'option_terms': quoted(p.option_terms, 'Option terms', 800),
            'joint_venture_terms': quoted(p.joint_venture_terms, 'Joint venture terms', 800),
            'lease_terms': quoted(p.lease_terms, 'Lease terms', 800),
            'nsr_royalty_pct': _f(p.nsr_royalty),
            'includes_equipment': p.includes_equipment,
            'note': "The seller's own description, not verified by the platform. Inquiries go through the listing page.",
        })
        return row

    # ---------------------------------------------------------- weekly report
    def _reports_weekly(self, week_ending: str = None, section: str = None, limit: int = None) -> Dict[str, Any]:
        from core.models import WeeklyIndustryReport

        qs = WeeklyIndustryReport.objects.filter(status='completed').defer('html').order_by('-week_ending')
        if week_ending:
            try:
                wanted = datetime.strptime(week_ending.strip()[:10], '%Y-%m-%d').date()
            except ValueError:
                return {'found': False, 'error': f'week_ending must be YYYY-MM-DD, got "{week_ending}".'}
            qs = qs.filter(week_ending__lte=wanted)
        report = qs.first()
        if report is None:
            return {'found': False, 'error': 'No weekly report on or before that date.'}

        snapshot = report.data_snapshot or {}
        week = report.week_ending.isoformat()
        available = [k for k in snapshot if k not in WEEKLY_HIDDEN_KEYS
                     and k not in ('week_ending', 'window_start', 'window_end')]
        out: Dict[str, Any] = {
            'found': True,
            'week_ending': week,
            'window': {'start': snapshot.get('window_start'), 'end': snapshot.get('window_end')},
            'url': f'/reports/weekly/{week}',
            'financings_roundup_url': f'/reports/financings/{week}',
            'sections_available': available,
        }
        if section:
            key = section.strip().lower().replace(' ', '_').replace('-', '_')
            if key not in available:
                return {**out, 'found': False, 'error': f'No section "{section}" in this report.'}
            out['section'] = key
            out[key] = _rename_keys(_trim(snapshot.get(key), max(1, min(int(limit or 15), 50))))
            if _mentions(out[key], 'price_vs_market_pct'):
                out['note'] = WEEKLY_PRICE_NOTE
            return out

        n = max(1, min(int(limit or 5), 50))
        out['executive_summary'] = report.executive_summary or None
        out['digest'] = _rename_keys({k: _trim(snapshot.get(k), n) for k in WEEKLY_DIGEST_KEYS if k in snapshot})
        out['note'] = 'A digest: name a section for it in full. Amounts are as the report states them.'
        if _mentions(out['digest'], 'price_vs_market_pct'):
            out['note'] += ' ' + WEEKLY_PRICE_NOTE
        return out

    # ------------------------------------------------------ company websites
    def _company_web_read(self, company: str, page: str = None) -> Dict[str, Any]:
        """One page of the company's own site (Option 1 of the 2026-11-07
        audit). The host must be the company's `website` host or its www
        twin, before and after redirects, so a URL in a question or a release
        cannot point the fetch anywhere else; the fetch itself is the
        release-body one (financing_extraction.fetch_page: SSRF check on the
        URL and on every redirect, 3 MB cap). No browser: a page built by
        JavaScript or behind a bot check is reported, not rendered. Results
        are cached a day per URL."""
        import hashlib
        from urllib.parse import urljoin, urlsplit

        from bs4 import BeautifulSoup
        from django.core.cache import cache

        from core.financing_extraction import (
            PDF_MAX_BYTES, ExtractionError, fetch_page, html_to_text, is_pdf_payload, looks_like_challenge,
            unusable,
        )

        c = self._resolve_company(company)
        if c is None:
            return {'found': False, 'error': f'No single company matches "{company}".'}
        site = (c.website or '').strip()
        if not site:
            return {'found': False, 'error': f'No website is on file for {c.name}.'}
        if '://' not in site:
            site = 'https://' + site
        root = urlsplit(site)
        host = (root.hostname or '').lower()
        if not host:
            return {'found': False, 'error': f'The website on file for {c.name} ({site}) is not a usable URL.'}
        bare = host[4:] if host.startswith('www.') else host
        hosts = {bare, 'www.' + bare}

        target = urljoin(f'{root.scheme or "https"}://{host}/', (page or '').strip() or '/')
        parts = urlsplit(target)
        if parts.scheme not in ('http', 'https') or (parts.hostname or '').lower() not in hosts:
            return {'found': False, 'website': site,
                    'error': (f'"{page}" is not on {c.name}\'s website ({bare}). This tool reads only the '
                              'company\'s own site.')}
        target = parts._replace(fragment='').geturl()

        key = 'company-web:' + hashlib.sha256(target.encode('utf-8')).hexdigest()
        cached = cache.get(key)
        if cached is not None:
            return {**cached, 'cached': True}

        try:
            final_url, content_type, body = fetch_page(target, pdf_max_bytes=PDF_MAX_BYTES)
        except ExtractionError as exc:
            return {'found': False, 'url': target, 'error': str(exc)[:200]}
        except Exception as exc:  # DNS, TLS, timeouts, HTTP errors
            error = f'{type(exc).__name__}: {exc}'[:200]
            if getattr(getattr(exc, 'response', None), 'status_code', None) in COMPANY_WEB_REFUSED_STATUSES:
                return self._refused(c, target, error)
            return {'found': False, 'url': target, 'error': error}
        if (urlsplit(final_url).hostname or '').lower() not in hosts:
            return {'found': False, 'url': target,
                    'error': 'The page redirected off the company\'s website, so it was not read.'}
        if is_pdf_payload(content_type, body) or final_url.lower().split('?')[0].endswith('.pdf'):
            out = self._company_pdf(c, final_url, body)
            if out.get('found'):
                cache.set(key, out, COMPANY_WEB_CACHE_S)
            return out

        text = html_to_text(body)
        if unusable(text):
            error = ('The site did not return readable text (a bot check, or a page built by '
                     'JavaScript). Give the reader the link instead.')
            if looks_like_challenge(text):
                return self._refused(c, final_url, error)
            return {'found': False, 'url': final_url, 'error': error}

        soup = BeautifulSoup(body, 'html.parser')
        title = soup.title.get_text(' ', strip=True)[:200] if soup.title else ''
        links, seen = [], {urlsplit(final_url)._replace(fragment='').geturl()}
        for a in soup.find_all('a', href=True):
            href = urljoin(final_url, a['href'].strip())
            p = urlsplit(href)
            if p.scheme not in ('http', 'https') or (p.hostname or '').lower() not in hosts:
                continue
            clean = p._replace(fragment='').geturl()
            if clean in seen or p.path.lower().endswith(COMPANY_WEB_ASSET_SUFFIXES):
                continue
            seen.add(clean)
            label = a.get_text(' ', strip=True)[:80]
            links.append({'path': p.path + (f'?{p.query}' if p.query else ''), 'label': label or None})
            if len(links) >= COMPANY_WEB_MAX_LINKS:
                break

        out = {
            'found': True,
            'company': c.name,
            'company_id': c.id,
            'url': final_url,
            'title': title or None,
            'text': source_block(text[:COMPANY_WEB_MAX_CHARS], url=final_url, title=title or c.name),
            'truncated': len(text) > COMPANY_WEB_MAX_CHARS,
            'links': links,
            'note': ("The company's own website: its claims, not verified facts. Pass a link's path as "
                     "`page` to read it."),
        }
        cache.set(key, out, COMPANY_WEB_CACHE_S)
        return out

    def _stored_copy(self, c, url: str) -> Optional[Dict[str, Any]]:
        """The processed document on file at this address (a deck, a fact
        sheet, a report or a filing), newest first; None when there is none.
        An HTML page is never stored, so this finds a copy for a PDF alone."""
        from core.company_decks import DECK_DOCUMENT_TYPES, stored_copies
        from core.models import Document

        on_file = stored_copies(c.id, url, documents=Document.objects.filter(company_id=c.id, is_public=True))
        if not on_file:
            # A report or filing has the same address forms as a deck.
            on_file = stored_copies(c.id, url, documents=Document.objects.filter(
                company_id=c.id, is_public=True).exclude(document_type__in=DECK_DOCUMENT_TYPES))
        if not on_file:
            return None
        return {'document_id': on_file[0].id, 'title': on_file[0].title,
                'document_date': on_file[0].document_date.isoformat() if on_file[0].document_date else None,
                'processed_on': on_file[0].created_at.date().isoformat()}

    def _refused(self, c, url: str, error: str) -> Dict[str, Any]:
        """The site would not serve the page (a 401 / 403 / 406 / 429 / 451,
        or a bot check where the text should be). The reader is told so in
        fixed words (2026-12-04, the personality layer's error states), with
        the copy on file named only when there is one: an error message may
        promise nothing that is not true."""
        out = {'found': False, 'url': url, 'error': error, 'refused': True}
        stored = self._stored_copy(c, url)
        if stored:
            day = date.fromisoformat(stored['processed_on'])
            out['stored_copy'] = stored
            out['stored_document_id'] = stored['document_id']
            out['hint'] = (
                f'Tell the reader in these words: "{COMPANY_WEB_REFUSED_LINE} The copy on file is from '
                f'{day.strftime("%B")} {day.day}, {day.year}, and the answer uses it." Say the second sentence '
                'only if you then read that copy (reports_get_content with stored_document_id, or '
                'documents_search) and answer from it; otherwise say the first sentence and give the link.')
        else:
            out['hint'] = (f'Tell the reader in these words: "{COMPANY_WEB_REFUSED_LINE}" Then give the link. '
                           'No copy of that page is on file.')
        return out

    def _company_pdf(self, c, url: str, body: bytes) -> Dict[str, Any]:
        """A PDF on the company's site (2026-11-30): its text layer, read on
        the spot (core.company_decks.pdf_pages, pypdf; not Docling), and the
        processed copy of the same address when one is on file. Until then a
        PDF was refused, and Socrates told a reader he could not open 1911
        Gold's deck, which was on file."""
        from core.company_decks import pages_text, pdf_pages

        texts, total = pdf_pages(body)
        text = pages_text(texts)
        stored = self._stored_copy(c, url)
        if not text.strip():
            out = {'found': False, 'url': url, 'is_pdf': True, 'pages': total,
                   'error': ('The PDF has no text layer to read (slides as images) or could not be opened. '
                             + ('Its processed copy is on file: reports_get_content(stored_document_id).'
                                if stored else 'Give the reader the link.'))}
            if stored:
                out['stored_document_id'] = stored['document_id']
            return out
        name = url.rsplit('/', 1)[-1].split('?')[0] or c.name
        return {
            'found': True,
            'company': c.name,
            'company_id': c.id,
            'url': url,
            'title': unquote(name),
            'is_pdf': True,
            'pages': total,
            'pages_read': len(texts),
            'text': source_block(text[:COMPANY_WEB_PDF_MAX_CHARS], url=url, title=name),
            'truncated': len(text) > COMPANY_WEB_PDF_MAX_CHARS or total > len(texts),
            'stored_copy': stored,
            'note': ("The PDF's text as the company's site serves it today, read page by page ([Page N]); "
                     "its claims, not verified facts. "
                     + ("A processed copy of the same address is on file (stored_copy, with the day it was "
                        "processed): documents_search searches it, reports_get_content reads it whole. "
                        "This text is the current file." if stored else
                        "Not processed on the platform yet.")),
        }

    # ----------------------------------------------------------------- events
    def _events_upcoming(self, company: str = None, days: int = 60, limit: int = 15) -> Dict[str, Any]:
        from core.models import SpeakerEvent, SpeakingEvent

        now = timezone.now()
        days = max(1, min(int(days or 60), 365))
        limit = max(1, min(int(limit or 15), 50))
        until = now + timedelta(days=days)

        c = None
        if company:
            c = self._resolve_company(company)
            if c is None:
                return {'found': False, 'error': f'No single company matches "{company}".'}

        # Hosted on the platform: what the homepage card shows, scheduled or
        # live and not more than an hour past its start.
        hosted = (SpeakerEvent.objects
                  .filter(status__in=['scheduled', 'live'], scheduled_start__gte=now - timedelta(hours=1),
                          scheduled_start__lte=until, company__is_deleted=False)
                  .select_related('company').prefetch_related('speakers__user'))
        # Listed by the company: the profile's events (SpeakingEventViewSet.upcoming).
        listed = (SpeakingEvent.objects
                  .filter(status__in=['upcoming', 'live'], start_datetime__gte=now, start_datetime__lte=until,
                          company__is_deleted=False)
                  .select_related('company'))
        if c is not None:
            hosted = hosted.filter(company=c)
            listed = listed.filter(company=c)

        rows: List[Dict[str, Any]] = []
        for e in hosted.order_by('scheduled_start')[:limit]:
            speakers = []
            for s in e.speakers.all():
                name = s.user.get_full_name().strip() if s.user_id else ''
                speakers.append({'name': name or None, 'title': s.title or None})
            rows.append({
                'kind': 'hosted',
                'title': e.title,
                'company': e.company.name,
                'company_id': e.company_id,
                'start': _iso(e.scheduled_start),
                'timezone': e.timezone,
                'format': e.get_format_display(),
                'status': e.get_status_display(),
                'topic': e.topic or None,
                'speakers': speakers,
                'url': f'{e.company.profile_path}/events/{e.id}',
                'note': 'Hosted on the platform: register and ask questions on the event page.',
            })
        for e in listed.order_by('start_datetime')[:limit]:
            rows.append({
                'kind': 'listed',
                'title': e.title,
                'company': e.company.name,
                'company_id': e.company_id,
                'start': _iso(e.start_datetime),
                'timezone': e.timezone,
                'type': e.get_event_type_display(),
                'event_name': e.event_name or None,
                'location': 'Virtual' if e.is_virtual and not e.location else (e.location or None),
                'status': e.get_status_display(),
                'speakers': e.speakers or None,
                'registration_url': e.registration_url or None,
                'url': f'{e.company.profile_path}?tab=events',
            })
        rows.sort(key=lambda r: r['start'] or '')
        rows = rows[:limit]
        out = {'found': bool(rows), 'days_ahead': days, 'company': c.name if c else None,
               'returned': len(rows), 'events': rows}
        if not rows:
            out['message'] = (f'No upcoming events in the next {days} days'
                              f'{" for " + c.name if c else ""} are on the platform.')
        return out

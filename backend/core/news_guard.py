"""
A guard on what a company's own website can put on file as its release
(2026-11-27).

BULGOLD's website was compromised and published gambling and filler posts on
its own domain: ordinary WordPress posts at the site's root, where its 58
releases all sit under /news/. The crawler reads a site's WordPress post
feed, which lists them, and stored twelve as BULGOLD releases over five
weeks; that morning's two were on the public /news page, dated that day,
before anyone looked. On 2026-11-27 the feed's fifteen newest posts were all
spam.

Two rules, applied to the items of a crawl that the store would take (dated,
not a French twin; ``_storable``) before any is stored:

1. **Out of character.** Once a company has ``MIN_HISTORY`` releases on file
   from its own website, an item from that website is held when both hold:
   its address is in a part of the site none of those releases is in
   (``place``: the first path segment, a dated permalink as one place
   whatever the year, a single-segment address as the root), and its
   headline does not name the company (its name, a former name, or its
   ticker). Either alone is ordinary: a site adds a section, and plenty of
   headlines leave the company out.
2. **Script.** A headline mostly in a non-Latin script is held, for any
   company and any host.

What was tried and dropped, replayed over the 26,448 headlines then on file:
a gambling vocabulary in the headline flagged 101 rows, nearly all real
(the Casino project, the Blackjack deposit, Goliath's Surebet zone, Kuya's
Bethania mine); "not English or French" flagged eight German versions of
real releases. Rule 1 as first written (address and name alone), replayed
day by day as each crawl would have met its rows, held 16 real releases
among 40, all from history scrapes that read a part of a site for the first
time (Peloton's releases as PDFs under /wordpress/, Aztec's /news/). Hence
two exceptions:

- **A vouched place.** A place where the same crawl found a headline that
  names the company is the company's (``vouched_places``).
- **On file.** An item the store would take for a release it already has
  (``NewsRelease.match_scraped`` / ``match_same_headline``) is not new and
  is not held.

With them the replay holds 26 rows of the 26,448, in seven companies since
January, none of them a release: ATEX's event pages (5), American Lithium's
quarterly statements (6), Bold Ventures' newsletters (6), Nuvau's blog (4),
a Luca offering document, a German letter at Magma, and by rule 2 three
Korean press articles about NEO Battery. BULGOLD's crawl of 2026-11-27: 12
posts held of 12, none of its 18 dated releases.

Because a rule of this kind will be wrong some day, a held item is never
dropped unseen: it is kept in ``HeldNewsItem`` (Django admin), where "Allow"
stores it as a release at once (``store_allowed``: a daily crawl looks back
three months and would never bring an older item back) and "Dismiss"
settles it as not a release; and the first time a company's site yields
held items the Socrates report recipients get one mail naming them (again
after ``ALERT_DAYS``), which is also the notice that a company's site may be
compromised. A row already stored is its company's habit: delete spam rows
that got in, or their place stays known. A row judged not a release
(`rejected`, the summariser's verdict or an editor's) is not (2026-12-04).

Limits: a company with fewer than ten releases from its own site is not
judged by rule 1, and where every release sits at the site's root (89 of
the 375 companies with ten that day) a root-level post passes the address
test, so only rule 2 protects those.

``guard(company, items)`` is what the store paths call (the two scrape
tasks, mcp_servers/news_release_storage.py); ``screen`` judges without
writing, for the crawl-health check, which would otherwise report held spam
as releases missing from the file.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

MIN_HISTORY = 10
ALERT_DAYS = 14
ALERT_KEY = 'news-guard:{company_id}'
ADMIN_PATH = '/admin/core/heldnewsitem/'

OUT_OF_CHARACTER = 'out_of_character'
SCRIPT = 'script'

_YEAR = re.compile(r'^(19|20)\d{2}$')
_YEAR_TAIL = re.compile(r'[-_]?(19|20)\d{2}$')
_LETTER = re.compile(r'[^\W\d_]', re.UNICODE)
_LATIN = re.compile('[A-Za-zÀ-ɏḀ-ỿ]')
_ALNUM = re.compile(r'[^\W_]+', re.UNICODE)
# Left out of a company's name before it is looked for in a headline.
_LEGAL = frozenset('inc corp corporation ltd limited plc sa nv ag co company the'.split())
# A first word too common to stand for the company by itself.
_WEAK = frozenset("""gold silver copper lithium uranium nickel zinc metals metal mining minerals resources new
north south east west first american canadian canada global international critical energy royal golden
pacific atlantic western eastern northern southern great big blue red white black green""".split())


# ---------------------------------------------------------------------------
# The pieces
# ---------------------------------------------------------------------------

def host_of(url: str) -> str:
    host = (urlparse(url or '').netloc or '').lower()
    return host[4:] if host.startswith('www.') else host


def place(url: str) -> str:
    """The part of a site an address is in."""
    parts = [p for p in urlparse(url or '').path.split('/') if p]
    if len(parts) <= 1:
        return '(root)'
    first = parts[0].lower()
    if _YEAR.match(first):
        return '(dated)'
    return _YEAR_TAIL.sub('', first) or first


def mostly_non_latin(title: str) -> bool:
    letters = _LETTER.findall(title or '')
    if len(letters) < 8:
        return False
    return sum(1 for ch in letters if not _LATIN.match(ch)) / len(letters) > 0.5


def name_keys(name: str) -> Set[str]:
    """What a headline may call a company: its first word when that is
    distinctive, its first two words, its whole name; legal suffixes aside.
    Lower case, words separated by one space."""
    words = [w.lower() for w in _ALNUM.findall(name or '') if w.lower() not in _LEGAL]
    keys: Set[str] = set()
    if not words:
        return keys
    if len(words[0]) >= 4 and words[0] not in _WEAK:
        keys.add(words[0])
    if len(words) >= 2:
        keys.add(' '.join(words[:2]))
    keys.add(' '.join(words))
    return keys


def names_company(title: str, keys: Iterable[str], ticker: str = '') -> bool:
    """Whether a headline names the company. A key matches as whole words,
    or run together ("StrikePoint" for Strike Point Gold); a ticker of three
    letters or more as a whole word (GoldQuest's "Trading Halt - GQC")."""
    words = [w.lower() for w in _ALNUM.findall(title or '')]
    spaced = ' ' + ' '.join(words) + ' '
    for key in keys:
        if f' {key} ' in spaced:
            return True
        joined = key.replace(' ', '')
        if ' ' in key and len(joined) >= 6 and any(w.startswith(joined) for w in words):
            return True
    ticker = (ticker or '').strip().lower()
    return len(ticker) >= 3 and ticker in words


# ---------------------------------------------------------------------------
# A company's own habits
# ---------------------------------------------------------------------------

@dataclass
class Profile:
    hosts: Set[str] = field(default_factory=set)        # the company's own website(s)
    places: Set[str] = field(default_factory=set)       # where its releases on file live there
    own_count: int = 0                                  # releases on file from those hosts
    keys: Set[str] = field(default_factory=set)
    ticker: str = ''

    @property
    def established(self) -> bool:
        return self.own_count >= MIN_HISTORY


def build_profile(name: str, former_names: Iterable[str], ticker: str, site_urls: Iterable[str],
                  release_urls: Iterable[str]) -> Profile:
    prof = Profile(ticker=ticker or '')
    prof.hosts = {h for h in (host_of(u) for u in site_urls if u) if h}
    for n in [name, *former_names]:
        prof.keys |= name_keys(n)
    for url in release_urls:
        if host_of(url) in prof.hosts:
            prof.places.add(place(url))
            prof.own_count += 1
    return prof


def profile_for(company) -> Profile:
    """One query: the addresses of the company's releases on file. A row
    judged not a release (`rejected`: by the summariser over every source, or
    by an editor's hand) is not one of them: Bold Ventures' September
    newsletter, rejected by hand on 2026-12-03, made /newsletter/ a known
    place and November's passed rule 1 the next morning. On 2026-12-04 such
    rows alone held six places at six companies' sites (media pages and an
    interview, a copy under /_resources/), and Bold Ventures' /newsletter/
    once November's was rejected too; no release was at any of them."""
    from core.models import NewsRelease
    return build_profile(
        company.name, getattr(company, 'former_names_list', []) or [], company.ticker_symbol,
        [company.website, company.news_url, company.last_working_news_url],
        NewsRelease.objects.filter(company=company).exclude(body_status='rejected').values_list('url', flat=True),
    )


def reason_for(url: str, title: str, prof: Profile, vouched: Iterable[str] = ()) -> Optional[str]:
    """Why an item is held, or None when it may be stored. `vouched` are the
    places a headline of the same crawl that names the company sits in."""
    if mostly_non_latin(title):
        return SCRIPT
    if (prof.established and host_of(url) in prof.hosts and place(url) not in prof.places
            and place(url) not in vouched and not names_company(title, prof.keys, prof.ticker)):
        return OUT_OF_CHARACTER
    return None


def vouched_places(items: Iterable[dict], prof: Profile) -> Set[str]:
    """The parts of the company's site where this crawl found a storable
    headline that names the company: a section the site has added, or one a
    history scrape reads for the first time. Its other headlines are not out
    of character. (Peloton's 48-month scrape of 2026-11-24 read 23 releases
    as PDFs under /wordpress/, 16 of them headed without the company's name;
    7 named it.)"""
    out: Set[str] = set()
    for item in items or []:
        url = (item.get('url') or '').strip()
        if (host_of(url) in prof.hosts and _storable(item)
                and names_company((item.get('title') or '').strip(), prof.keys, prof.ticker)):
            out.add(place(url))
    return out


def _on_file(company, url: str, title: str, published_on) -> bool:
    """Whether the store would take the item for a release it already has
    (NewsRelease.upsert_from_scrape's own two matches): nothing new would be
    stored, so there is nothing to hold."""
    from core.models import NewsRelease
    return (NewsRelease.match_scraped(company, url, published_on) is not None
            or NewsRelease.match_same_headline(company, title, published_on) is not None)


def screen(company, items: List[dict], prof: Optional[Profile] = None,
           settled: Optional[Dict[str, str]] = None) -> Tuple[List[dict], List[Tuple[dict, str]]]:
    """(the items that may be stored, [(item, reason)] held). Writes
    nothing. An address the owner allowed passes whatever the rules say."""
    prof = prof or profile_for(company)
    if settled is None:
        settled = settled_urls(company)
    vouched = vouched_places(items, prof) if prof.established else set()
    kept, held = [], []
    for item in items or []:
        url = (item.get('url') or '').strip()
        title = (item.get('title') or '').strip()
        why = None
        if settled.get(url[:500]) != 'allowed' and _storable(item):
            why = reason_for(url, title, prof, vouched)
            if why and _on_file(company, url, title, _item_date(item)):
                why = None
        if why:
            held.append((item, why))
        else:
            kept.append(item)
    return kept, held


def _storable(item) -> bool:
    """Whether the store would take the item at all. It skips an item read
    without a date and a French headline (a crawl returns dozens of undated
    links), so those pass unjudged: holding them would fill the list a
    person reads with what was never going to be stored."""
    from core.news_language import is_not_english_title
    return bool(_item_date(item)) and not is_not_english_title((item.get('title') or '').strip())


def settled_urls(company) -> Dict[str, str]:
    """{address: status} of this company's held items a person has ruled on."""
    from core.models import HeldNewsItem
    return dict(HeldNewsItem.objects.filter(company=company).exclude(status='held')
                .values_list('url', 'status'))


# ---------------------------------------------------------------------------
# Keeping and telling
# ---------------------------------------------------------------------------

def _item_date(item) -> Optional[date]:
    raw = item.get('date')
    if isinstance(raw, date):
        return raw
    try:
        return date.fromisoformat(str(raw)[:10]) if raw else None
    except ValueError:
        return None


def record(company, held: List[Tuple[dict, str]]) -> list:
    """Keep each held item, one row an address; returns the rows that are
    new. A row someone dismissed stays dismissed."""
    from django.db.models import F
    from django.utils import timezone

    from core.models import HeldNewsItem

    new_rows = []
    now = timezone.now()
    for item, why in held:
        url = (item.get('url') or '').strip()[:500]
        if not url:
            continue
        row, created = HeldNewsItem.objects.get_or_create(
            company=company, url=url,
            defaults={'title': (item.get('title') or '').strip()[:500], 'release_date': _item_date(item),
                      'reason': why, 'last_seen': now},
        )
        if created:
            new_rows.append(row)
        else:
            HeldNewsItem.objects.filter(pk=row.pk).update(last_seen=now, times_seen=F('times_seen') + 1)
    return new_rows


def alert(company, new_rows: list) -> bool:
    """One mail when a company's site starts yielding held items, and no
    more than one every ALERT_DAYS."""
    if not new_rows:
        return False
    from django.conf import settings

    from core.notifications import mail_recipients_once

    site = getattr(settings, 'SITE_URL', 'https://juniorminingintelligence.com').rstrip('/')
    lines = [f"  {row.release_date or 'no date'}  {row.title[:110]}\n      {row.url}" for row in new_rows[:15]]
    more = len(new_rows) - 15
    subject = f"News crawl: {len(new_rows)} item(s) from {company.name}'s website held, not stored"
    text = (
        f"{subject}.\n\n"
        f"{company.name} ({company.website}) listed these, and the crawl did not store them as releases: each "
        "is in a part of the site none of its releases is in and does not name the company, or is not in "
        "Latin script.\n\n"
        + '\n'.join(lines) + (f"\n  ... and {more} more" if more > 0 else '') + "\n\n"
        "If they are not the company's (gambling, filler, another language), its website has probably been "
        "compromised: nothing needs doing here, and the company may want to know.\n"
        "If one is a real release, tick it in the admin and choose Allow: it is stored at once.\n\n"
        f"{site}{ADMIN_PATH}?company__id__exact={company.id}&status__exact=held\n"
    )
    return mail_recipients_once(ALERT_KEY.format(company_id=company.id), ALERT_DAYS * 86400, subject, text,
                                '[NEWS GUARD]')


def store_allowed(rows) -> dict:
    """Store the held items a person has allowed, at once, through the
    manual store (the same duplicate checks, typing and body fetch as a
    crawled release). The daily crawl looks back three months: an older
    item, held during a history scrape, would never come back to be stored.
    {'created', 'on_file', 'errors'}."""
    from mcp_servers.news_release_storage import store_news_releases

    by_company: Dict[int, tuple] = {}
    for row in rows:
        if row.status == 'allowed' and row.release_date:
            by_company.setdefault(row.company_id, (row.company, []))[1].append(
                {'title': row.title, 'url': row.url, 'date': row.release_date.isoformat()})
    out = {'created': 0, 'on_file': 0, 'errors': []}
    for company, items in by_company.values():
        try:
            stats = store_news_releases(company.name, items)
        except Exception as exc:  # noqa: BLE001
            logger.exception('[NEWS GUARD] %s: allowed items could not be stored', company.name)
            out['errors'].append(f'{company.name}: {exc}')
            continue
        out['created'] += stats.get('created', 0)
        out['on_file'] += stats.get('skipped', 0)
        out['errors'] += stats.get('errors', [])
    return out


def guard(company, items: List[dict]) -> List[dict]:
    """The items of a crawl that may be stored. What is held is kept in
    HeldNewsItem and, when new, mailed once. Never raises: a guard that
    fails must not stop the day's releases from being stored."""
    try:
        kept, held = screen(company, items)
    except Exception:  # noqa: BLE001
        logger.exception('[NEWS GUARD] %s: could not judge the crawl; everything passed', company.name)
        return items
    if not held:
        return kept
    for item, why in held:
        logger.info('[NEWS GUARD] %s: held (%s): %s | %s', company.name, why,
                    (item.get('title') or '')[:80], (item.get('url') or '')[:120])
    try:
        alert(company, record(company, held))
    except Exception:  # noqa: BLE001
        logger.exception('[NEWS GUARD] %s: held items could not be kept or mailed', company.name)
    return kept

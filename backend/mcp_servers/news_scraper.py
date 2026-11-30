"""
News Article Scraper for Mining Industry News Sources
Uses Crawl4AI to scrape articles from configured news sources like The Northern Miner, Mining.com, etc.
"""

import asyncio
import logging
import re
import sys
from urllib.parse import urljoin, urlparse
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
from bs4 import BeautifulSoup

# SECURITY: Import URL validation for SSRF prevention
from core.security_utils import is_safe_url

logger = logging.getLogger(__name__)


_TRAILING_DATE = re.compile(
    r'\s*(?:January|February|March|April|May|June|July|August|September|'
    r'October|November|December)\s+\d{1,2},\s*\d{4}$'
)


def _looks_like_tag_list(text):
    """
    True when a "summary" is actually the article's category list.

    The card scrapers fall back to the first <p> in an article card, and on
    several sources that paragraph is the category links plus the card's
    date, all run together: "Financing,News,PoliticsApril 24, 2026". The
    date's own comma-space is why a naive prose test misses these — so the
    trailing date is stripped first, and having had one is itself strong
    evidence of card furniture (the date belongs in published_at, which is
    stored separately). A real excerpt is prose: spaces after its commas,
    sentence length, no glued date.
    """
    text = (text or '').strip()
    if not text or len(text) > 150:
        return False
    stripped = _TRAILING_DATE.sub('', text).strip().rstrip(',')
    had_date = stripped != text.rstrip(',')
    if not stripped:
        return bool(had_date)
    if ', ' in stripped:
        return False
    parts = [p.strip() for p in stripped.split(',')]
    if len(parts) < (1 if had_date else 2):
        return False
    # Category labels are Title-Cased ("Regulatory Issues", "Editors' Picks");
    # prose that happens to end in a date is not ("The mine closed in").
    def _label(part):
        return (part and len(part) <= 30 and not part.endswith('.')
                and all(w[0].isupper() or not w[0].isalpha()
                        for w in part.split()))
    return all(_label(p) for p in parts)


def _tags_from_list(text):
    """'Latest Videos,News,VideoSeptember 28, 2026' -> ['Latest Videos',
    'News', 'Video']. Splitting before the card's date was stripped stored
    tags like 'VideoSeptember 28', and '2026' on 1,297 rows."""
    stripped = _TRAILING_DATE.sub('', (text or '').strip()).strip().rstrip(',')
    return [t.strip() for t in stripped.split(',') if t.strip()]


# The Northern Miner's paid content and podcasts, as they appear in its feed.
# Of 2,097 stored articles on 2026-09-28 this rule matches 168 (sponsored
# titles, podcasts, and TNM's 'JV' - Joint Venture, its paid-content label -
# items), with no match on a title lacking 'sponsor', 'podcast' or 'JV'. Every
# one showed on the homepage as news because is_visible was never written.
# Editorial videos ('Roundup Video: ...') stay.
_PROMO_TAGS = frozenset({'promoted content', 'joint venture article'})
_JV_HEADS = ('jv', 'jv video', 'jv q&a', 'jv article')


def is_promotional(title, url='', tags=None):
    """True for a sponsored/'JV' item or a podcast episode: stored hidden."""
    title = (title or '').strip()
    low = title.lower()
    if low.startswith('sponsored'):
        return True
    if any((t or '').strip().lower() in _PROMO_TAGS for t in (tags or [])):
        return True
    if '/promoted-content/' in urlparse(url or '').path.lower():
        return True
    if ':' in title[:60]:
        head = ' '.join(low.split(':', 1)[0].split())
        words = set(re.findall(r'[a-z]+', head))
        if 'sponsored' in words or 'podcast' in words:
            return True
        # 'JV:', 'PDAC JV Video:', 'London Symposium JV Video:'. Anchored on
        # the end of the head so a news title such as 'Nevada Gold Mines JV:'
        # is not caught.
        if head in _JV_HEADS or any(head.endswith(' ' + h) for h in _JV_HEADS[1:]):
            return True
    return False


# NewsArticle.url and .image_url were URLFields at Django's default 200
# characters. One longer URL raised DataError inside the save loop, which
# failed the whole job and its three retries: 583 FailedTaskLog rows since
# 2026-02-06, and every article after the bad one in a run was never stored.
# Since 2026-11-30 both columns hold 500 (migration 0154): at 200 Resource
# World's slugs did not fit, and its Tudor Gold articles were skipped.
URL_MAX_LENGTH = 500


def _fit_url(url):
    """The URL without query/fragment when that is what makes it too long;
    None when it still does not fit."""
    url = (url or '').strip()
    if len(url) <= URL_MAX_LENGTH:
        return url
    parsed = urlparse(url)
    bare = parsed._replace(query='', fragment='').geturl()
    return bare if len(bare) <= URL_MAX_LENGTH else None


# Industry-news sources the scheduled job skips, by hostname (the host or any
# subdomain of it), whatever their NewsSource row says. Add a host here to
# switch a source off without touching its NewsSource row or its stored
# articles. Mining.com was here from 2026-09-28 (b86) to 2026-11-29; it is
# now read from its feed through the egress proxy (PROXIED_SOURCE_HOSTS).
DISABLED_SOURCE_HOSTS = frozenset()

# Sources read from their RSS / Atom feed instead of their front page, by
# hostname. A NewsSource whose own url is a feed (/feed/, /rss/..., .rss,
# .xml) is read the same way with no entry here (feed_url_for).
SOURCE_FEEDS = {
    'mining.com': 'https://www.mining.com/feed/',
}

# Sources whose host refuses the droplet's address, fetched through the
# residential egress proxy the company crawlers use
# (settings.SCRAPER_EGRESS_PROXY_URL; nothing is proxied when it is empty).
# Mining.com's CloudFront answers the droplet HTTP 403 "Request blocked" on
# every address, its feed included (2026-09-28, again 2026-11-29: nothing
# stored after 2026-03-21). Through the proxy its feed answers 200 to a
# browser's user agent and 403 to a bare "Mozilla/5.0". About 75 KB
# compressed a fetch, three fetches a day.
PROXIED_SOURCE_HOSTS = frozenset({'mining.com'})

# Feeds that list a site's own pages beside its stories, by hostname: the
# path every story's address starts with. North of 60's feed brought its
# "Events Calendar" (/page/events-calendar/7904.html) in as a story on
# 2026-11-25, shown on the homepage; its 18 stories are under /story/.
SOURCE_STORY_PATHS = {
    'miningnewsnorth.com': '/story/',
}

# A feed's user agent: CloudFront refuses mining.com's feed to anything that
# does not name a browser, through any address.
FEED_USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                   '(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36')
FEED_TIMEOUT = 45
FEED_MAX_BYTES = 5_000_000   # Stockhead's feed is 1.3 MB with its bodies
FEED_MAX_REDIRECTS = 3


def _matching_host(url, hosts):
    """The entry of `hosts` that is `url`'s hostname or a parent of it, or None."""
    host = (urlparse(url or '').hostname or '').lower().rstrip('.')
    return next((h for h in hosts if host == h or host.endswith('.' + h)), None)


def not_a_story(url):
    """Whether a feed item's address is one of its site's own pages, outside
    the path its source's stories live under (SOURCE_STORY_PATHS)."""
    host = _matching_host(url, SOURCE_STORY_PATHS)
    return host is not None and not urlparse(url or '').path.startswith(SOURCE_STORY_PATHS[host])


def source_switched_off(url):
    """Whether the scheduled job skips this source (DISABLED_SOURCE_HOSTS)."""
    return _matching_host(url, DISABLED_SOURCE_HOSTS) is not None


_FEED_PATH = re.compile(r'(?:^|/)(?:feed|feeds|rss|atom)(?:/|$)|\.(?:rss|xml)$', re.I)


def feed_url_for(source_url):
    """The feed a source is read from, or '' to read its pages in the browser:
    SOURCE_FEEDS by hostname, else the source's own url when it is a feed."""
    key = _matching_host(source_url, SOURCE_FEEDS)
    if key:
        return SOURCE_FEEDS[key]
    path = urlparse(source_url or '').path or ''
    return source_url if _FEED_PATH.search(path) else ''


def source_proxy_url(url):
    """The egress proxy URL for a host in PROXIED_SOURCE_HOSTS, or '' for the
    direct route. One port a source and Toronto day (spread_port), as for
    a proxied company; logs the proxy's host, never its credentials."""
    key = _matching_host(url, PROXIED_SOURCE_HOSTS)
    if not key:
        return ''
    from django.conf import settings
    proxy = (getattr(settings, 'SCRAPER_EGRESS_PROXY_URL', '') or '').strip()
    if not proxy:
        return ''
    from mcp_servers.egress_proxy import proxy_host, spread_port
    proxy = spread_port(proxy, f'news-source:{key}',
                        int(getattr(settings, 'SCRAPER_EGRESS_PROXY_PORT_SPREAD', 0) or 0))
    logger.info(f"[EGRESS] news source {key}: feed through the egress proxy {proxy_host(proxy)}")
    return proxy


def fetch_feed(feed_url, proxy_url=''):
    """The feed's bytes, SSRF-checked at every redirect hop and capped at
    FEED_MAX_BYTES. Raises RuntimeError for a refused URL, a refusing site
    (401 / 403 / 429) or any other non-200."""
    import requests
    from mcp_servers.egress_proxy import requests_proxies
    from core.security_utils import validate_redirect_url

    ok, reason = is_safe_url(feed_url, resolve_dns=True)
    if not ok:
        raise RuntimeError(f"Refusing to fetch {feed_url}: {reason}")
    headers = {
        'User-Agent': FEED_USER_AGENT,
        'Accept': 'application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.5',
    }
    proxies = requests_proxies(proxy_url)
    current, resp = feed_url, None
    try:
        resp = requests.get(current, headers=headers, timeout=FEED_TIMEOUT,
                            allow_redirects=False, stream=True, proxies=proxies)
        hops = 0
        while resp.is_redirect and hops < FEED_MAX_REDIRECTS:
            location = urljoin(current, resp.headers.get('Location') or '')
            ok, reason = validate_redirect_url(current, location)
            if not ok:
                raise RuntimeError(f"Refusing redirect to {location}: {reason}")
            resp.close()
            current = location
            resp = requests.get(current, headers=headers, timeout=FEED_TIMEOUT,
                                allow_redirects=False, stream=True, proxies=proxies)
            hops += 1
        if resp.status_code in (401, 403, 429):
            raise RuntimeError(
                f"HTTP {resp.status_code} from {current}: the site is refusing this server")
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code} from {current}")
        chunks, size = [], 0
        for chunk in resp.iter_content(65536):
            chunks.append(chunk)
            size += len(chunk)
            if size > FEED_MAX_BYTES:
                raise RuntimeError(f"{current} is over {FEED_MAX_BYTES} bytes")
        return b''.join(chunks)
    finally:
        if resp is not None:
            resp.close()


def _local(tag):
    """'{http://purl.org/dc/elements/1.1/}creator' -> 'creator'."""
    return tag.rsplit('}', 1)[-1] if isinstance(tag, str) else ''


def _children(el, name):
    return [c for c in el if _local(c.tag) == name]


def _child_text(el, *names):
    for name in names:
        for c in _children(el, name):
            text = ''.join(c.itertext()).strip()
            if text:
                return text
    return ''


def _plain(text):
    """Feed text as one plain line: tags out, entities decoded (an HTML
    excerpt's '&#8217;' survives the XML parse as text), whitespace
    collapsed."""
    import html
    if '<' in (text or ''):
        text = BeautifulSoup(text, 'html.parser').get_text(' ')
    return ' '.join(html.unescape(text or '').split())


# WordPress closes every feed excerpt with "The post <title> appeared first
# on <site>."; it is furniture, not summary.
_APPEARED_FIRST = re.compile(r'\s*The post .{1,400}? appeared first on .{1,100}?\.?\s*$', re.S)


def _feed_when(text):
    """An RSS (RFC 822) or Atom (ISO 8601) date as an ISO datetime string
    with its offset, or None."""
    import email.utils
    text = (text or '').strip()
    if not text:
        return None
    try:
        when = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        when = None
    if when is None:
        try:
            when = datetime.fromisoformat(text.replace('Z', '+00:00'))
        except ValueError:
            return None
    if when.tzinfo is None:
        from datetime import timezone as dt_timezone
        when = when.replace(tzinfo=dt_timezone.utc)
    return when.isoformat()


def parse_feed(body, source_name, base_url=''):
    """Article dicts (the card scraper's keys plus `tags`) from an RSS 2.0,
    RSS 1.0 or Atom document, in the feed's order. Raises ValueError for a
    body that is not a feed."""
    import xml.etree.ElementTree as ET

    head = body[:2048].lstrip()
    if b'<!ENTITY' in body[:65536]:
        # No feed declares entities; refuse rather than expand them.
        raise ValueError('feed declares XML entities')
    if not re.search(rb'<(?:\w+:)?(?:rss|feed|RDF)\b', head):
        raise ValueError(f'not an RSS or Atom document: {head[:80]!r}')
    root = ET.fromstring(body)

    articles = []
    for el in root.iter():
        kind = _local(el.tag)
        if kind not in ('item', 'entry'):
            continue
        title = _plain(_child_text(el, 'title'))
        if kind == 'item':
            link = _child_text(el, 'link')
            if not link:
                guid = next(iter(_children(el, 'guid')), None)
                if guid is not None and (guid.get('isPermaLink') or 'true') == 'true':
                    link = (guid.text or '').strip()
            when = _child_text(el, 'pubDate', 'date')
            summary = _child_text(el, 'description', 'summary')
            tags = [_plain(''.join(c.itertext())) for c in _children(el, 'category')]
        else:
            link = ''
            for ln in _children(el, 'link'):
                if (ln.get('rel') or 'alternate') == 'alternate' and ln.get('href'):
                    link = ln.get('href')
                    break
            when = _child_text(el, 'published', 'updated')
            summary = _child_text(el, 'summary', 'content')
            tags = [_plain(c.get('term') or c.get('label') or '') for c in _children(el, 'category')]
        if not title or not link:
            continue
        image = ''
        for name in ('content', 'thumbnail', 'enclosure'):
            for c in _children(el, name):
                kind_attr = (c.get('type') or c.get('medium') or 'image').lower()
                if c.get('url') and kind_attr.startswith('image'):
                    image = c.get('url')
                    break
            if image:
                break
        summary = _APPEARED_FIRST.sub('', _plain(summary)).strip()
        if summary == title:
            summary = ''
        articles.append({
            'source_name': source_name,
            'title': title,
            'url': urljoin(base_url, link.strip()),
            'published_at': _feed_when(when),
            'summary': summary[:500],
            'image_url': urljoin(base_url, image) if image else '',
            'tags': [t for t in tags if t],
        })
    return articles


# Headline openings the card scraper drops (_extract_article); a feed item is
# held to the same list.
UNWANTED_TITLE_PREFIXES = (
    'the northern miner',
    'opinion:',
    'site visit:',
    'watch latest videos on mining.com',
    'jv video:',
    'jv article:',
)


def _published_at(value):
    """The stored published_at for a scraped date: midnight (Toronto) of its
    day. A card's 'YYYY-MM-DD' is that already; a feed's ISO datetime is
    put on its Toronto day and its time dropped.

    The day alone on purpose: the card scraper has only the day, and the
    homepage lists the newest 5 of all sources. With its times kept, every
    feed item of a day sorted above that day's Northern Miner items (all at
    midnight), and the top 5 were one source's."""
    from django.utils import timezone
    if not value:
        return None
    try:
        if len(value) == 10:
            day = datetime.strptime(value, '%Y-%m-%d')
        else:
            when = datetime.fromisoformat(value)
            if when.tzinfo is None:
                when = timezone.make_aware(when)
            day = datetime.combine(timezone.localtime(when).date(), datetime.min.time())
    except (ValueError, TypeError):
        return None
    return timezone.make_aware(day)


# The same story under two sources. Mining.com, The Northern Miner and
# Canadian Mining Journal share a newsroom: 14 of the 36 items in mining.com's
# feed on 2026-11-29 were already on file from The Northern Miner that week
# (49 of its 483 rows before March), and as many again carry the same story
# under other words ("Codelco commercial chief said to join Trafigura" /
# "Trafigura poaches Codelco commercial executive in fresh shakeup"). A
# second copy within DUPLICATE_WINDOW of a visible one is stored hidden, so
# the homepage shows the story once; the first copy stored keeps it
# (HeadlineIndex).
DUPLICATE_WINDOW = timedelta(days=4)
# How far back the visible headlines are read: a feed lists items up to a
# few weeks old (North of 60's weekly issues), each judged on its own day.
DUPLICATE_LOOKBACK = timedelta(days=45)
# The headlines the word weights are counted over (HeadlineIndex.weight).
WEIGHT_CORPUS = timedelta(days=730)
_APOSTROPHES = re.compile(r"['‘’ʼ`]")
_POSSESSIVE = re.compile(r"['’]s\b")


def _fold(title):
    """Lower case, accents folded ("Entrée"), possessives and apostrophes
    out ("Turkey's" -> "turkey", "won’t" -> "wont")."""
    import unicodedata
    text = _APOSTROPHES.sub('', _POSSESSIVE.sub('', title or ''))
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode().lower()


def headline_key(title):
    """A headline reduced for an exact comparison: folded, punctuation as
    spaces. '' for a headline under three words, which is never matched."""
    words = re.findall(r'[a-z0-9]+', _fold(title))
    return ' '.join(words) if len(words) >= 3 else ''


# Words that say nothing about which story a headline tells.
_STOPWORDS = frozenset("""
a an the and or of in on at to for from by with as is are was were be been being it its this that
these those after before over under into amid about up down out off than then so but not no new says
say said could would will may might can should near more most less vs via per
""".split())
# "Brazilian mine" and "Brazil mine" are one place.
_DEMONYMS = {
    'brazilian': 'brazil', 'chilean': 'chile', 'peruvian': 'peru', 'canadian': 'canada',
    'mexican': 'mexico', 'australian': 'australia', 'chinese': 'china', 'african': 'africa',
    'indonesian': 'indonesia', 'argentine': 'argentina', 'argentinian': 'argentina',
    'colombian': 'colombia', 'ecuadorian': 'ecuador', 'congolese': 'congo', 'zambian': 'zambia',
    'ghanaian': 'ghana', 'malian': 'mali', 'turkish': 'turkey', 'japanese': 'japan',
    'indian': 'india', 'russian': 'russia', 'ukrainian': 'ukraine', 'swedish': 'sweden',
    'finnish': 'finland', 'norwegian': 'norway', 'german': 'germany', 'french': 'france',
    'british': 'uk', 'mongolian': 'mongolia', 'guinean': 'guinea', 'bolivian': 'bolivia',
    'kazakh': 'kazakhstan', 'serbian': 'serbia', 'philippine': 'philippines',
    'filipino': 'philippines',
}


def _stem(word):
    if word in _DEMONYMS:
        return _DEMONYMS[word]
    if len(word) > 5 and word.endswith('ing'):
        return word[:-3]
    if len(word) > 4 and word.endswith('ed'):
        return word[:-2]
    if len(word) > 4 and word.endswith('ies'):
        return word[:-3] + 'y'
    if len(word) > 3 and word.endswith('s') and not word.endswith('ss'):
        return word[:-1]
    return word


def headline_words(title):
    """The set of a headline's telling words, roughly stemmed ("halts" and
    "halt" alike), with figures kept whole ("$1.1B" -> "11b")."""
    text = _fold(title).replace('$', ' ')
    text = re.sub(r'(?<=\d)[.,](?=\d)', '', text)
    return {_stem(w) for w in re.findall(r'[a-z0-9]+', text) if w not in _STOPWORDS and len(w) > 1}


# Two headlines from different sources within DUPLICATE_WINDOW: the share of
# the shorter one's word weight that they share (weights favour rare words:
# "Codelco", "Marimaca", "$327M"). Read over every pair on file on
# 2026-11-29 (2,633 articles, December 2025 to November 2026): from 0.6 all
# 91 reworded pairs were one story, but for two Rio-Glencore pieces four
# days apart; from 0.4 to 0.6 (32 pairs) half were one story (Saudi
# Arabia's mining forum, Ero Copper's flooded mine) and half another about
# the same company or place (Fortuna and Montage in Cote d'Ivoire, two
# Vizsla stories), which Claude Haiku is asked to tell apart. Below 0.4 they
# are left alone.
REWORDED_SCORE = 0.6
ASK_SCORE = 0.4
# Shared weight below which a pair is too thin to judge: two-word overlaps
# such as "Infographic: Global gold demand" / "Infographic: Gold value of
# World Cup trophy jumps" (7.0; one-story pairs from 0.4 were 11.9 and up).
MIN_SHARED_WEIGHT = 12.0
# Haiku calls one scrape run may make, whatever the feeds hold.
MAX_JUDGE_CALLS = 20
JUDGE_MODEL = 'claude-haiku-5-5'
JUDGE_SYSTEM = (
    "You decide whether two mining-industry news items from different outlets report the same "
    "news event: the same announcement, deal, result, incident, forecast, data release or "
    "decision, reported in other words. Items about the same company, project, country or "
    "commodity that report different events are not the same event, nor are different stages "
    "of one story (a strike starting and a strike ending, a bid and its approval). Answer with "
    "the JSON object only."
)
JUDGE_SCHEMA = {
    'type': 'object',
    'properties': {'same_event': {'type': 'boolean'}},
    'required': ['same_event'],
    'additionalProperties': False,
}


def judge_same_event(first, second, client=None):
    """True or False from Claude Haiku on whether two items (dicts with
    title, summary, source and day) report one event; None when it could
    not be asked or gave no clear answer, which the caller reads as not."""
    import json
    import anthropic
    from django.conf import settings

    if client is None:
        api_key = getattr(settings, 'ANTHROPIC_API_KEY', '')
        if not api_key:
            return None
        client = anthropic.Anthropic(api_key=api_key, max_retries=1, timeout=30.0)

    def item(n, it):
        line = f"Item {n} ({it.get('source', '')}, {it.get('day', '')}): {it['title']}"
        summary = (it.get('summary') or '').strip()
        return line + (f"\nSummary: {summary[:300]}" if summary else '')

    try:
        # The pinned SDK predates output_config, so it goes through
        # extra_body (as in core/management_extraction.py).
        response = client.messages.create(
            model=JUDGE_MODEL,
            max_tokens=1024,
            system=JUDGE_SYSTEM,
            messages=[{'role': 'user', 'content': item(1, first) + '\n\n' + item(2, second)}],
            extra_body={'output_config': {
                'effort': 'low',
                'format': {'type': 'json_schema', 'schema': JUDGE_SCHEMA},
            }},
        )
    except anthropic.APIError as exc:
        from claude_integration import billing
        if not billing.notice('news_duplicate_judge', exc):
            logger.warning(f"[NEWS DUP] Haiku could not be asked: {type(exc).__name__}: {str(exc)[:200]}")
        return None
    if response.stop_reason != 'end_turn':
        logger.info(f"[NEWS DUP] Haiku stopped with {response.stop_reason}; treated as not the same")
        return None
    text = next((b.text for b in response.content if getattr(b, 'type', '') == 'text'), '')
    try:
        return bool(json.loads(text)['same_event'])
    except (ValueError, KeyError, TypeError):
        return None


class HeadlineIndex:
    """The visible articles of the last DUPLICATE_LOOKBACK, against which a
    new article is judged a second copy (`find`), and to which each visible
    article stored is added (`add`)."""

    def __init__(self, corpus_titles=()):
        from collections import Counter
        self.df = Counter()
        self.n = 0
        for title in corpus_titles:
            self.df.update(headline_words(title))
            self.n += 1
        self.entries = []
        self.by_key = {}
        self.judge_calls = 0

    def weight(self, word):
        """log(N / df), a new headline counted in: rare words weigh most."""
        import math
        return math.log((self.n + 1) / (self.df.get(word, 0) + 1))

    def add(self, title, day, source_id, summary='', source_name=''):
        entry = {'title': title, 'summary': summary or '', 'day': day, 'source_id': source_id,
                 'source': source_name, 'key': headline_key(title), 'words': headline_words(title)}
        self.entries.append(entry)
        if entry['key']:
            self.by_key.setdefault(entry['key'], []).append(entry)
        return entry

    def score(self, words, other_words):
        """(share of the shorter headline's weight shared, shared weight)."""
        shared = words & other_words
        if not shared:
            return 0.0, 0.0
        shared_w = sum(self.weight(w) for w in shared)
        least = min(sum(self.weight(w) for w in words), sum(self.weight(w) for w in other_words))
        return (shared_w / least if least else 0.0), shared_w

    def find(self, title, day, source_id, summary='', source_name='', judge=None):
        """(how, entry) for the visible article a new one repeats: 'exact'
        (same headline, any source), 'reworded' (another source, score from
        REWORDED_SCORE) or 'judged' (another source, from ASK_SCORE, and
        Haiku says one event); (None, None) when it repeats none. `judge`
        is judge_same_event when None; False asks nobody."""
        if judge is None:
            judge = judge_same_event
        key = headline_key(title)
        for entry in self.by_key.get(key, ()) if key else ():
            if abs(day - entry['day']) <= DUPLICATE_WINDOW:
                return 'exact', entry
        words = headline_words(title)
        ranked = []
        for entry in self.entries:
            if entry['source_id'] == source_id or abs(day - entry['day']) > DUPLICATE_WINDOW:
                continue
            sim, shared_w = self.score(words, entry['words'])
            if sim >= ASK_SCORE and shared_w >= MIN_SHARED_WEIGHT:
                ranked.append((sim, entry))
        ranked.sort(key=lambda r: -r[0])
        if ranked and ranked[0][0] >= REWORDED_SCORE:
            return 'reworded', ranked[0][1]
        new = {'title': title, 'summary': summary, 'source': source_name,
               'day': timezone_day(day)}
        for sim, entry in ranked[:2]:
            if judge is False or self.judge_calls >= MAX_JUDGE_CALLS:
                break
            self.judge_calls += 1
            verdict = judge(dict(entry, day=timezone_day(entry['day'])), new)
            logger.info(f"[NEWS DUP] Haiku {'same' if verdict else 'different' if verdict is False else 'no answer'}"
                        f" ({sim:.2f}): {title[:60]} / {entry['title'][:60]}")
            if verdict:
                return 'judged', entry
        return None, None


def timezone_day(when):
    """An aware datetime as its Toronto date, ISO."""
    from django.utils import timezone
    return timezone.localtime(when).date().isoformat() if when else ''


# Fix Windows console encoding for Unicode characters
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')


class MiningNewsScraper:
    """
    Scraper for mining industry news websites.
    Extracts article titles, URLs, publication dates, and summaries.
    """

    # Site-specific configurations
    SITE_CONFIGS = {
        'northernminer.com': {
            'article_selectors': ['article', '.post', '.news-item', '.article-card'],
            'title_selectors': ['h2 a', 'h3 a', '.entry-title a', '.post-title a'],
            'date_selectors': ['.date', '.post-date', 'time', '.entry-date', '.published', '.byline', '.meta', 'span.date'],
            'summary_selectors': ['.excerpt', '.summary', '.entry-excerpt', 'p'],
            # Selectors to find date on the article detail page
            'detail_date_selectors': ['time', '.date', '.published', '.entry-date', '.post-date', '.byline time', 'meta[property="article:published_time"]', '.article-date', '.post-meta time'],
        },
        'mining.com': {
            'article_selectors': ['article', '.post', '.news-item', '.story'],
            'title_selectors': ['h2 a', 'h3 a', '.entry-title a', '.story-title a'],
            'date_selectors': ['.date', '.post-date', 'time', '.entry-date', '.byline', '.meta'],
            'summary_selectors': ['.excerpt', '.summary', '.teaser', 'p'],
            'detail_date_selectors': ['time', '.date', '.published', 'meta[property="article:published_time"]', '.post-date'],
        },
        'default': {
            'article_selectors': ['article', '.post', '.news-item', '.article', '.story', '.entry'],
            'title_selectors': ['h2 a', 'h3 a', 'h4 a', '.title a', '.entry-title a'],
            'date_selectors': ['.date', 'time', '.published', '.post-date', '.entry-date', '.byline', '.meta'],
            'summary_selectors': ['.excerpt', '.summary', '.description', 'p'],
            'detail_date_selectors': ['time', '.date', '.published', 'meta[property="article:published_time"]', '.entry-date', '.post-date', '.article-date'],
        }
    }

    def __init__(self):
        self.articles = []
        self.crawler = None  # Will be set during scraping

    def _get_site_config(self, url: str) -> Dict:
        """Get site-specific configuration or default"""
        domain = urlparse(url).netloc.lower()
        for key in self.SITE_CONFIGS:
            if key in domain:
                return self.SITE_CONFIGS[key]
        return self.SITE_CONFIGS['default']

    async def scrape_source(
        self,
        source_url: str,
        source_name: str,
        custom_selector: str = None,
        max_articles: int = 50
    ) -> List[Dict]:
        """
        Scrape articles from a single news source.

        Args:
            source_url: Base URL of the news source
            source_name: Display name of the source
            custom_selector: Custom CSS selector for articles (optional)
            max_articles: Maximum number of articles to scrape

        Returns:
            List of article dictionaries
        """
        # SECURITY: Validate source URL to prevent SSRF attacks
        is_safe, reason = is_safe_url(source_url, resolve_dns=True)
        if not is_safe:
            logger.warning(f"[{source_name}] Blocked unsafe URL: {reason}")
            return []

        self.articles = []

        feed_url = feed_url_for(source_url)
        if feed_url:
            self.articles = await asyncio.to_thread(
                self._scrape_feed, feed_url, source_name, max_articles)
            return self.articles

        config = self._get_site_config(source_url)

        browser_config = BrowserConfig(
            headless=True,
            verbose=False
        )

        crawler_config = CrawlerRunConfig(
            cache_mode="bypass",
        )

        async with AsyncWebCrawler(config=browser_config) as crawler:
            self.crawler = crawler
            self.crawler_config = crawler_config

            # Try common news listing pages
            pages_to_try = [
                source_url,
                urljoin(source_url, '/news'),
                urljoin(source_url, '/latest'),
                urljoin(source_url, '/articles'),
                urljoin(source_url, '/category/news'),
            ]

            # Mining.com's CloudFront answers this server with HTTP 403
            # ("Request blocked", checked 2026-09-28); its last stored article
            # is from 2026-03-21. The source was still stamped 'success, 0
            # articles' every run, so nothing said the feed had died.
            refused_status = None

            for page_url in pages_to_try:
                try:
                    result = await crawler.arun(url=page_url, config=crawler_config)
                    status_code = getattr(result, 'status_code', None)
                    if status_code in (401, 403, 429):
                        refused_status = status_code
                        continue
                    if not result.success:
                        continue

                    soup = BeautifulSoup(result.html, 'html.parser')

                    # Use custom selector if provided, otherwise try configured selectors
                    if custom_selector:
                        article_containers = soup.select(custom_selector)
                    else:
                        article_containers = []
                        for selector in config['article_selectors']:
                            article_containers.extend(soup.select(selector))

                    logger.info(f"[{source_name}] Found {len(article_containers)} potential articles on {page_url}")

                    for container in article_containers[:max_articles]:
                        article = self._extract_article(container, page_url, source_name, config)
                        if article and article.get('title') and article.get('url'):
                            # Avoid duplicates
                            if not any(a['url'] == article['url'] for a in self.articles):
                                self.articles.append(article)
                                try:
                                    logger.debug(f"  [+] {article['title'][:60]}...")
                                except UnicodeEncodeError:
                                    logger.debug(f"  [+] Found article")

                    # If we found articles, don't try other pages
                    if self.articles:
                        break

                except Exception as e:
                    logger.info(f"[{source_name}] Error scraping {page_url}: {str(e)}")
                    continue

            if not self.articles and refused_status:
                # Raised so scrape_all_sources records the error and the
                # source is stamped 'failed' rather than 'success'.
                raise RuntimeError(
                    f"HTTP {refused_status} from {source_url}: the site is refusing this server"
                )

            # Second pass: fetch dates from article detail pages for articles missing dates
            articles_missing_dates = [a for a in self.articles if not a.get('published_at')]
            if articles_missing_dates:
                logger.info(f"[{source_name}] Fetching dates from {len(articles_missing_dates)} article pages...")
                for article in articles_missing_dates:
                    try:
                        date_str = await self._fetch_article_date(article['url'], config)
                        if date_str:
                            article['published_at'] = date_str
                            logger.info(f"  [DATE] {article['title'][:40]}... -> {date_str}")
                    except Exception as e:
                        logger.warning(f"  [WARN] Could not fetch date for {article['url']}: {str(e)}")

        return self.articles

    def _scrape_feed(self, feed_url: str, source_name: str, max_articles: int) -> List[Dict]:
        """The newest `max_articles` items of a source's feed. A feed that
        fails, refuses or lists nothing raises, so the source is stamped
        'failed' rather than 'success, 0 articles'."""
        body = fetch_feed(feed_url, proxy_url=source_proxy_url(feed_url))
        try:
            items = parse_feed(body, source_name, base_url=feed_url)
        except (ValueError, SyntaxError) as e:   # ET.ParseError is a SyntaxError
            raise RuntimeError(f"{feed_url} is not a readable feed: {e}") from e
        if not items:
            raise RuntimeError(f"{feed_url} lists no items")
        articles = []
        for item in items:
            if item['title'].lower().startswith(UNWANTED_TITLE_PREFIXES):
                continue
            if not_a_story(item['url']):
                logger.info(f"[{source_name}] not a story, left out: {item['title'][:60]} ({item['url']})")
                continue
            if any(a['url'] == item['url'] for a in articles):
                continue
            articles.append(item)
            if len(articles) >= max_articles:
                break
        logger.info(f"[{source_name}] {len(articles)} articles from the feed {feed_url}")
        return articles

    async def _fetch_article_date(self, article_url: str, config: Dict) -> Optional[str]:
        """Fetch the publication date from an article's detail page"""
        if not self.crawler:
            return None

        # SECURITY: Validate article URL to prevent SSRF attacks
        is_safe, reason = is_safe_url(article_url, resolve_dns=True)
        if not is_safe:
            logger.warning(f"Blocked unsafe article URL: {reason}")
            return None

        try:
            result = await self.crawler.arun(url=article_url, config=self.crawler_config)
            if not result.success:
                return None

            soup = BeautifulSoup(result.html, 'html.parser')

            # Try detail page date selectors
            detail_selectors = config.get('detail_date_selectors', config['date_selectors'])

            for selector in detail_selectors:
                # Handle meta tag selectors specially
                if selector.startswith('meta['):
                    meta_elem = soup.select_one(selector)
                    if meta_elem and meta_elem.get('content'):
                        date_str = self._parse_date(meta_elem['content'])
                        if date_str:
                            return date_str
                else:
                    date_elem = soup.select_one(selector)
                    if date_elem:
                        # Check for datetime attribute first
                        if date_elem.has_attr('datetime'):
                            date_str = self._parse_date(date_elem['datetime'])
                            if date_str:
                                return date_str
                        # Then check text content
                        text = date_elem.get_text(strip=True)
                        if text:
                            date_str = self._parse_date(text)
                            if date_str:
                                return date_str

            # Try to find any date in the page content as fallback
            # Look for common date patterns in the article body
            article_body = soup.select_one('article') or soup.select_one('.entry-content') or soup.select_one('.post-content') or soup.select_one('main')
            if article_body:
                text = article_body.get_text()
                # Try to find dates like "December 15, 2025" or "Dec 15, 2025"
                date_str = self._parse_date(text[:1000])  # Only check first 1000 chars
                if date_str:
                    return date_str

        except Exception as e:
            logger.debug(f"    [DEBUG] Error fetching article date: {str(e)}")

        return None

    def _extract_article(
        self,
        container,
        base_url: str,
        source_name: str,
        config: Dict
    ) -> Optional[Dict]:
        """Extract article data from a container element"""

        article = {
            'source_name': source_name,
        }

        # Extract title and URL
        title_elem = None
        for selector in config['title_selectors']:
            title_elem = container.select_one(selector)
            if title_elem:
                break

        # If no title found with selectors, try finding any link with substantial text
        if not title_elem:
            links = container.find_all('a', href=True)
            for link in links:
                link_text = link.get_text(strip=True)
                if len(link_text) > 20:
                    title_elem = link
                    break

        if title_elem:
            article['title'] = title_elem.get_text(strip=True)
            href = title_elem.get('href', '')
            if href:
                article['url'] = urljoin(base_url, href)
        else:
            return None

        # Filter out unwanted article types
        if article['title'].lower().startswith(UNWANTED_TITLE_PREFIXES):
            return None

        # Extract publication date
        date_str = None
        for selector in config['date_selectors']:
            date_elem = container.select_one(selector)
            if date_elem:
                # Check for datetime attribute first
                if date_elem.has_attr('datetime'):
                    date_str = date_elem['datetime']
                else:
                    date_str = date_elem.get_text(strip=True)
                break

        if date_str:
            article['published_at'] = self._parse_date(date_str)
        else:
            article['published_at'] = None

        # Extract summary/excerpt
        summary_text = ''
        for selector in config['summary_selectors']:
            summary_elem = container.select_one(selector)
            if summary_elem:
                summary_text = summary_elem.get_text(strip=True)
                # Make sure it's not just the title repeated
                if summary_text and summary_text != article.get('title', ''):
                    article['summary'] = summary_text[:500]  # Limit length
                    break

        if 'summary' not in article:
            article['summary'] = ''

        # If no date found yet, try to extract from summary text or container text
        if not article.get('published_at'):
            # First try the summary text
            if summary_text:
                parsed_date = self._parse_date(summary_text)
                if parsed_date:
                    article['published_at'] = parsed_date
                    # Remove the date from summary if it's at the start
                    article['summary'] = self._clean_date_from_summary(summary_text)

            # If still no date, try the entire container text
            if not article.get('published_at'):
                container_text = container.get_text(strip=True)
                parsed_date = self._parse_date(container_text)
                if parsed_date:
                    article['published_at'] = parsed_date

        # Extract image URL if available
        img_elem = container.find('img')
        if img_elem and img_elem.get('src'):
            article['image_url'] = urljoin(base_url, img_elem['src'])
        else:
            article['image_url'] = ''

        return article

    def _clean_date_from_summary(self, summary: str) -> str:
        """Remove date patterns from the beginning of summary text"""
        if not summary:
            return ''

        # Pattern for "Month Day, Year" at start
        cleaned = re.sub(
            r'^(January|February|March|April|May|June|July|August|September|October|November|December|'
            r'Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[.\s]+\d{1,2}[,\s]+\d{4}\s*',
            '',
            summary,
            flags=re.IGNORECASE
        )

        # Pattern for "Day Month Year" at start
        cleaned = re.sub(
            r'^\d{1,2}[.\s]+(January|February|March|April|May|June|July|August|September|October|November|December|'
            r'Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[.\s]+\d{4}\s*',
            '',
            cleaned,
            flags=re.IGNORECASE
        )

        return cleaned.strip()[:500]

    def _parse_date(self, date_str: str) -> Optional[str]:
        """Parse various date formats and return ISO format"""
        if not date_str:
            return None

        # Try ISO format first
        iso_match = re.search(r'(\d{4})-(\d{2})-(\d{2})', date_str)
        if iso_match:
            return f"{iso_match.group(1)}-{iso_match.group(2)}-{iso_match.group(3)}"

        # Try "Month Day, Year" format
        month_day_year = re.search(
            r'(January|February|March|April|May|June|July|August|September|October|November|December|'
            r'Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[.\s]+(\d{1,2})[,\s]+(\d{4})',
            date_str,
            re.IGNORECASE
        )
        if month_day_year:
            month_name = month_day_year.group(1).lower()[:3]
            day = month_day_year.group(2).zfill(2)
            year = month_day_year.group(3)

            month_map = {
                'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
                'may': '05', 'jun': '06', 'jul': '07', 'aug': '08',
                'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'
            }
            month = month_map.get(month_name, '01')
            return f"{year}-{month}-{day}"

        # Try "Day Month Year" format
        day_month_year = re.search(
            r'(\d{1,2})[.\s]+(January|February|March|April|May|June|July|August|September|October|November|December|'
            r'Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[.\s]+(\d{4})',
            date_str,
            re.IGNORECASE
        )
        if day_month_year:
            day = day_month_year.group(1).zfill(2)
            month_name = day_month_year.group(2).lower()[:3]
            year = day_month_year.group(3)

            month_map = {
                'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
                'may': '05', 'jun': '06', 'jul': '07', 'aug': '08',
                'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'
            }
            month = month_map.get(month_name, '01')
            return f"{year}-{month}-{day}"

        # Try numeric formats MM/DD/YYYY or DD/MM/YYYY
        numeric_match = re.search(r'(\d{1,2})[/-](\d{1,2})[/-](\d{4})', date_str)
        if numeric_match:
            first = int(numeric_match.group(1))
            second = int(numeric_match.group(2))
            year = numeric_match.group(3)
            # Prefer MM/DD for US-based sites, but a first component > 12 can
            # only be DD/MM — the blind MM/DD assumption emitted impossible
            # strings like "2026-25-12" that strptime downstream rejected,
            # leaving those articles dateless
            if first > 12 and second <= 12:
                month, day = second, first
            else:
                month, day = first, second
            if not (1 <= month <= 12 and 1 <= day <= 31):
                return None
            return f"{year}-{month:02d}-{day:02d}"

        return None


async def scrape_all_sources(sources: List[Dict]) -> Dict:
    """
    Scrape all configured news sources.

    Args:
        sources: List of source dictionaries with 'name', 'url', and optional 'selector'

    Returns:
        Dictionary with results including articles and statistics
    """
    scraper = MiningNewsScraper()
    all_articles = []
    errors = []
    sources_processed = 0

    for source in sources:
        if not source.get('is_active', True):
            continue

        try:
            logger.debug(f"\n{'='*60}")
            logger.debug(f"Scraping: {source['name']} ({source['url']})")
            logger.debug(f"{'='*60}")

            articles = await scraper.scrape_source(
                source_url=source['url'],
                source_name=source['name'],
                custom_selector=source.get('scrape_selector', None)
            )

            all_articles.extend(articles)
            sources_processed += 1

            logger.info(f"[{source['name']}] Found {len(articles)} articles")

        except Exception as e:
            error_msg = f"Failed to scrape {source['name']}: {str(e)}"
            logger.error(f"[ERROR] {error_msg}")
            errors.append(error_msg)

    return {
        'articles': all_articles,
        'sources_processed': sources_processed,
        'articles_found': len(all_articles),
        'errors': errors
    }


async def run_scrape_job(job_id: int = None):
    """
    Run a complete scrape job using configured sources from the database.

    Args:
        job_id: Optional job ID to update with progress

    Returns:
        Dictionary with job results
    """
    import os
    import sys
    import django

    # Set up Django when run on its own. Never again inside a Celery child:
    # a second setup() re-runs the logging config, whose new console handler
    # binds to Celery's stderr proxy, and every later line from that child
    # reaches the log file only, not the journal (seen 2026-10-09).
    from django.apps import apps
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    if not apps.ready:
        django.setup()

    from core.models import NewsSource, NewsArticle, NewsScrapeJob
    from django.utils import timezone
    from asgiref.sync import sync_to_async

    from django.db import close_old_connections

    # Wrap all Django ORM operations with sync_to_async
    #
    # These run on asgiref's long-lived executor thread, whose database
    # connection Celery's per-task cleanup (main thread only) never checks. A
    # connection the server had dropped raised "InterfaceError: connection
    # already closed" at the first query: 126 FailedTaskLog rows, March-July
    # 2026. The job lookup is that first query, so drop dead connections there.
    @sync_to_async
    def get_job(job_id):
        close_old_connections()
        return NewsScrapeJob.objects.get(id=job_id)

    @sync_to_async
    def create_job():
        close_old_connections()
        return NewsScrapeJob.objects.create(status='pending', is_scheduled=True)

    @sync_to_async
    def update_job_running(job):
        job.status = 'running'
        job.started_at = timezone.now()
        job.save()

    @sync_to_async
    def get_active_sources():
        # DISABLED_SOURCE_HOSTS are dropped here, so they are neither crawled
        # nor stamped by update_source_stats below.
        return [s for s in NewsSource.objects.filter(is_active=True)
                .values('id', 'name', 'url', 'scrape_selector', 'is_active')
                if not source_switched_off(s['url'])]

    @sync_to_async
    def update_job_no_sources(job):
        job.status = 'completed'
        job.completed_at = timezone.now()
        job.errors = ['No active news sources configured']
        job.save()

    @sync_to_async
    def get_source_by_name(name):
        return NewsSource.objects.filter(name=name).first()

    @sync_to_async
    def article_exists(url):
        return NewsArticle.objects.filter(url=url).exists()

    @sync_to_async
    def headline_index():
        """A HeadlineIndex of the visible articles of the last
        DUPLICATE_LOOKBACK (published_at, else the day it was scraped),
        its word weights counted over WEIGHT_CORPUS of headlines."""
        from django.db.models.functions import Coalesce
        now = timezone.now()
        corpus = (NewsArticle.objects.annotate(day=Coalesce('published_at', 'scraped_at'))
                  .filter(day__gte=now - WEIGHT_CORPUS).values_list('title', flat=True))
        index = HeadlineIndex(corpus)
        rows = (NewsArticle.objects.filter(is_visible=True)
                .annotate(day=Coalesce('published_at', 'scraped_at'))
                .filter(day__gte=now - DUPLICATE_LOOKBACK)
                .values_list('title', 'summary', 'day', 'source_id', 'source__name'))
        for title, summary, day, source_id, source_name in rows:
            index.add(title, day, source_id, summary, source_name)
        return index

    @sync_to_async
    def create_article(title, url, source, published_at, summary, image_url, tags=None,
                       duplicate=False):
        """Stores the article; returns whether it is visible."""
        # A category list scraped into the summary slot goes to `tags`,
        # where the model has a field for exactly that; summary stays empty
        # rather than holding "Analysis,Financing,News" as if it were prose.
        # A feed hands its categories over as `tags` itself.
        tags = list(tags or [])
        if summary and _looks_like_tag_list(summary):
            tags += _tags_from_list(summary)
            summary = ''
        # A picture is optional, so one that does not fit the column is
        # dropped, never truncated.
        image_url = _fit_url(image_url) or ''
        visible = not duplicate and not is_promotional(title, url, tags)
        NewsArticle.objects.create(
            title=title[:500],
            url=url,
            source=source,
            published_at=published_at,
            summary=summary[:1000] if summary else '',
            image_url=image_url,
            tags=tags,
            is_visible=visible,
        )
        return visible

    @sync_to_async
    def update_source_stats(source_name, articles_count, status='success'):
        source = NewsSource.objects.filter(name=source_name).first()
        if source:
            source.last_scraped_at = timezone.now()
            source.last_scrape_status = status
            source.articles_found_last_scrape = articles_count
            source.save()

    @sync_to_async
    def get_all_active_source_names():
        return [name for name, url in NewsSource.objects.filter(is_active=True)
                .values_list('name', 'url') if not source_switched_off(url)]

    @sync_to_async
    def update_job_completed(job, sources_processed, articles_found, articles_new, errors):
        job.status = 'completed'
        job.completed_at = timezone.now()
        job.sources_processed = sources_processed
        job.articles_found = articles_found
        job.articles_new = articles_new
        job.errors = errors
        job.save()

    @sync_to_async
    def update_job_failed(job, error_msg):
        job.status = 'failed'
        job.completed_at = timezone.now()
        job.errors = [error_msg]
        job.save()

    # Get or create job
    if job_id:
        job = await get_job(job_id)
    else:
        job = await create_job()

    # Mark job as running
    await update_job_running(job)

    try:
        # Get active sources
        sources = await get_active_sources()

        if not sources:
            await update_job_no_sources(job)
            return {'error': 'No active news sources configured'}

        # Run the scraping
        results = await scrape_all_sources(sources)

        # Save articles to database
        articles_new = 0
        duplicates_hidden = 0
        index = await headline_index()
        for article_data in results['articles']:
            # Find the source
            source = await get_source_by_name(article_data['source_name'])
            if not source:
                continue

            url = _fit_url(article_data['url'])
            if url is None:
                logger.warning(f"Skipping article with a URL over {URL_MAX_LENGTH} characters: "
                               f"{article_data['url'][:120]}...")
                continue

            # Check if article already exists
            if await article_exists(url):
                continue

            published_at = _published_at(article_data.get('published_at'))
            day = published_at or timezone.now()
            summary = article_data.get('summary', '')
            how, twin = await asyncio.to_thread(
                index.find, article_data['title'], day, source.id, summary, source.name)
            duplicate = how is not None
            if duplicate:
                logger.info(f"[{source.name}] same story as {twin['source'] or 'another source'}'s "
                            f"\"{twin['title'][:60]}\" ({how}), stored hidden: {article_data['title'][:80]}")

            # Create the article. One bad row is logged and skipped: raising
            # here failed the job, and the retry scraped every source again
            # only to stop at the same article.
            try:
                visible = await create_article(
                    title=article_data['title'],
                    url=url,
                    source=source,
                    published_at=published_at,
                    summary=article_data.get('summary', ''),
                    image_url=article_data.get('image_url', ''),
                    tags=article_data.get('tags'),
                    duplicate=duplicate,
                )
            except Exception as e:
                msg = f"Could not store article {url[:120]}: {type(e).__name__}: {str(e)[:200]}"
                logger.warning(msg)
                results['errors'].append(msg)
                continue
            articles_new += 1
            duplicates_hidden += duplicate
            if visible:
                index.add(article_data['title'], day, source.id, summary, source.name)

        # Update source statistics. Sources whose scrape threw are stamped
        # 'failed' — the unconditional 'success' used to show admins
        # "success, 0 articles" for a broken source.
        failed_sources = {
            err.split('Failed to scrape ', 1)[1].split(':', 1)[0]
            for err in results.get('errors', [])
            if err.startswith('Failed to scrape ')
        }
        source_names = await get_all_active_source_names()
        for source_name in source_names:
            articles_count = len([
                a for a in results['articles']
                if a['source_name'] == source_name
            ])
            status = 'failed' if source_name in failed_sources else 'success'
            await update_source_stats(source_name, articles_count, status)

        # Update job
        await update_job_completed(job, results['sources_processed'], results['articles_found'], articles_new, results['errors'])

        return {
            'job_id': job.id,
            'status': 'completed',
            'sources_processed': results['sources_processed'],
            'articles_found': results['articles_found'],
            'articles_new': articles_new,
            'duplicates_hidden': duplicates_hidden,
            'errors': results['errors']
        }

    except Exception as e:
        await update_job_failed(job, str(e))
        raise


if __name__ == '__main__':
    # Test scraping
    async def test():
        test_sources = [
            {'name': 'Northern Miner', 'url': 'https://www.northernminer.com/', 'is_active': True},
            {'name': 'Mining.com', 'url': 'https://mining.com/', 'is_active': True},
        ]
        results = await scrape_all_sources(test_sources)
        logger.debug(f"\nTotal articles found: {results['articles_found']}")
        for article in results['articles'][:5]:
            logger.debug(f"  - {article['title'][:60]}...")

    asyncio.run(test())

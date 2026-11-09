"""
A service company's or dealer's own news: the posts on its news page or blog,
stored as ServiceProviderRelease rows for Socrates (mcp_servers/services_tools.py).

The issuer news crawler (website_crawler.crawl_news_releases) is built for
junior miners' IR pages and finds nothing on a typical firm blog (HubSpot,
WordPress, Squarespace, Wix). Those almost always publish a feed, so the
order is:

  1. the feed: <link rel="alternate"> on the news page or homepage, else the
     usual paths (rss.xml, /feed, ?format=rss, blog-feed.xml). RSS 2.0 and
     Atom, parsed with the standard library. A feed often carries the whole
     post (content:encoded), so most posts need no page fetch;
  2. the news page's own links, following /page/N, when the feed is missing
     or does not reach back the whole window;
  3. the issuer crawler, last (it starts a browser).

Every fetch goes through financing_extraction.fetch_page (SSRF-checked, each
redirect too, 3 MB cap). Only posts on the firm's own domain are kept, within
the window (24 months by default). Idempotent: a post is keyed by its URL.
"""

from __future__ import annotations

import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from .service_catalog import domain_of

logger = logging.getLogger(__name__)

DEFAULT_MONTHS = 24
MAX_POSTS = 80
MAX_LISTING_PAGES = 10
MAX_BODY_CHARS = 60_000
MIN_FEED_TEXT = 400      # less than this in the feed: fetch the page for the body
FETCH_PAUSE_S = 0.5

FEED_TYPES = ('application/rss+xml', 'application/atom+xml', 'application/feed+json', 'application/xml',
              'text/xml')
NS = {
    'atom': 'http://www.w3.org/2005/Atom',
    'content': 'http://purl.org/rss/1.0/modules/content/',
    'dc': 'http://purl.org/dc/elements/1.1/',
}
_NEWS_WORDS = re.compile(r'\b(news|blog|press|media|insights?|updates?|articles?|announcements?)\b', re.I)
_NOT_POST = re.compile(r'/(page|tag|tags|topic|topics|author|authors|category|categories|archive|feed|rss)(/|$)'
                       r'|\.(xml|pdf|jpe?g|png|gif)$', re.I)


# ---------------------------------------------------------------------------
# pure parsing (tested without network: core/tests_service_mentions.py)
# ---------------------------------------------------------------------------

def on_site(url: str, domain: str) -> bool:
    """The firm's own host or a subdomain of it (blog.firm.com), never a
    look-alike (notfirm.com)."""
    d = domain_of(url)
    return bool(domain) and (d == domain or d.endswith('.' + domain))


def parse_date(value: str) -> Optional[date]:
    value = (value or '').strip()
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).date()  # RSS: "Tue, 14 Apr 2026 14:59:34 GMT"
    except (TypeError, ValueError, IndexError):
        pass
    try:
        from dateutil import parser as du
        return du.isoparse(value).date()  # Atom / meta tags: ISO 8601
    except (ValueError, OverflowError):
        pass
    try:
        from dateutil import parser as du
        return du.parse(value, fuzzy=False).date()
    except (ValueError, OverflowError):
        return None


def _text(el) -> str:
    return (el.text or '').strip() if el is not None else ''


def parse_feed(data: bytes) -> List[Dict]:
    """[{title, url, date, summary_html, content_html}] from RSS 2.0 or
    Atom bytes; [] for anything else. Expat refuses entity expansion bombs
    (Python 3.12 bundles expat >= 2.6)."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    items: List[Dict] = []
    tag = root.tag.split('}')[-1].lower()
    if tag == 'rss' or root.find('channel') is not None:
        for it in root.iter('item'):
            items.append({
                'title': _text(it.find('title')),
                'url': _text(it.find('link')),
                'date': parse_date(_text(it.find('pubDate')) or _text(it.find('dc:date', NS))),
                'summary_html': _text(it.find('description')),
                'content_html': _text(it.find('content:encoded', NS)),
            })
    elif tag == 'feed':
        for e in root.findall('atom:entry', NS):
            link = ''
            for ln in e.findall('atom:link', NS):
                if ln.get('rel', 'alternate') == 'alternate' and ln.get('href'):
                    link = ln.get('href')
                    break
            items.append({
                'title': _text(e.find('atom:title', NS)),
                'url': link,
                'date': parse_date(_text(e.find('atom:published', NS)) or _text(e.find('atom:updated', NS))),
                'summary_html': _text(e.find('atom:summary', NS)),
                'content_html': _text(e.find('atom:content', NS)),
            })
    return [i for i in items if i['title'] and i['url'].startswith(('http://', 'https://'))]


def feed_links(html, page_url: str) -> List[str]:
    """The feeds a page declares with <link rel="alternate">."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or '', 'html.parser')
    out = []
    for ln in soup.find_all('link', href=True):
        rel = ' '.join(ln.get('rel') or []).lower()
        if 'alternate' in rel and (ln.get('type') or '').lower() in FEED_TYPES:
            out.append(urljoin(page_url, ln['href']))
    return list(dict.fromkeys(out))


def guessed_feeds(news_url: str, website: str) -> List[str]:
    base = (news_url or website or '').rstrip('/')
    site = (website or news_url or '').rstrip('/')
    out = [f'{base}/rss.xml', f'{base}/feed/', f'{base}/rss', f'{base}?format=rss',
           f'{site}/blog-feed.xml', f'{site}/feed/']
    return list(dict.fromkeys(u for u in out if u.startswith('http')))


def news_page_link(html, page_url: str, domain: str) -> str:
    """The homepage's link to its news or blog page, '' when there is none."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or '', 'html.parser')
    best, best_score = '', 0
    for a in soup.find_all('a', href=True):
        url = urljoin(page_url, a['href'].strip()).split('#')[0]
        if urlparse(url).scheme not in ('http', 'https') or not on_site(url, domain):
            continue
        path = urlparse(url).path.rstrip('/')
        if not path or path.count('/') > 2 or _NOT_POST.search(path):
            continue
        label = f"{a.get_text(' ', strip=True)} {path.replace('-', ' ').replace('/', ' ')}"
        score = len(_NEWS_WORDS.findall(label))
        if score > best_score:
            best, best_score = url, score
    return best


def listing_links(html, page_url: str, news_url: str, domain: str) -> Tuple[List[Tuple[str, str]], List[str]]:
    """(posts as (url, anchor text), further listing pages) on a news page:
    links one level under the news page's path, and its /page/N links."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or '', 'html.parser')
    root = urlparse(news_url).path.rstrip('/')
    posts: Dict[str, str] = {}
    pages: List[str] = []
    for a in soup.find_all('a', href=True):
        url = urljoin(page_url, a['href'].strip()).split('#')[0].split('?')[0]
        p = urlparse(url)
        if p.scheme not in ('http', 'https') or not on_site(url, domain):
            continue
        path = p.path.rstrip('/')
        if re.fullmatch(re.escape(root) + r'/page/\d+', path):
            pages.append(f'{p.scheme}://{p.netloc}{path}')
            continue
        if not path.startswith(root + '/') or _NOT_POST.search(path):
            continue
        if path[len(root) + 1:].count('/') > 2:
            continue
        key = f'{p.scheme}://{p.netloc}{path}'
        text = a.get_text(' ', strip=True)
        if len(text) > len(posts.get(key, '')):
            posts[key] = text[:300]
    return list(posts.items()), list(dict.fromkeys(pages))


def page_meta(html) -> Dict:
    """{'title', 'date'} from a post page: Open Graph / article meta, JSON-LD
    datePublished, a <time datetime>, else the <h1> or <title>."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or '', 'html.parser')
    found: Optional[date] = None
    for attr, name in (('property', 'article:published_time'), ('property', 'og:article:published_time'),
                       ('name', 'article:published_time'), ('itemprop', 'datePublished'),
                       ('name', 'date'), ('name', 'publish-date'), ('name', 'pubdate')):
        tag = soup.find('meta', attrs={attr: name})
        if tag and tag.get('content'):
            found = parse_date(tag['content'])
            if found:
                break
    if not found:
        for script in soup.find_all('script', type='application/ld+json'):
            m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', script.string or '')
            if m:
                found = parse_date(m.group(1))
                if found:
                    break
    if not found:
        t = soup.find('time', datetime=True)
        if t:
            found = parse_date(t['datetime'])
    title = ''
    og = soup.find('meta', attrs={'property': 'og:title'})
    if og and og.get('content'):
        title = og['content'].strip()
    elif soup.h1:
        title = soup.h1.get_text(' ', strip=True)
    elif soup.title:
        title = soup.title.get_text(' ', strip=True)
    return {'title': title[:500], 'date': found}


def html_text(html) -> str:
    from .financing_extraction import html_to_text
    return html_to_text(html)[:MAX_BODY_CHARS] if html else ''


# ---------------------------------------------------------------------------
# network
# ---------------------------------------------------------------------------

def _get(url: str) -> Optional[Tuple[str, str, bytes]]:
    """(final url, content type, body), or None when the page did not load
    or was refused. Never raises."""
    from .financing_extraction import fetch_page
    try:
        return fetch_page(url)
    except Exception as e:  # noqa: BLE001 - ExtractionError, requests errors, timeouts
        logger.info(f'[SERVICES] fetch {url}: {type(e).__name__}: {e}')
        return None


def _looks_like_feed(ctype: str, body: bytes) -> bool:
    head = body[:400].lstrip().lower()
    return 'xml' in ctype or 'rss' in ctype or 'atom' in ctype or head.startswith((b'<?xml', b'<rss', b'<feed'))


def _fetch_post(url: str) -> Tuple[str, Dict, str]:
    """(text, meta, body_status) for one post page."""
    from .service_mentions import looks_binary
    got = _get(url)
    if got is None:
        return '', {}, 'failed'
    _final, ctype, body = got
    if 'html' not in ctype and not body[:200].lstrip().lower().startswith((b'<!doctype', b'<html')):
        return '', {}, 'binary'
    text = html_text(body)
    if looks_binary(text):
        return '', {}, 'binary'
    return text, page_meta(body), ('fetched' if text else 'empty')


def crawl(provider, months: int = DEFAULT_MONTHS, apply: bool = False, browser: bool = True) -> Dict:
    """Find the firm's posts within `months` and (with apply) store them.
    Returns a summary: news_url, feed_url, method, found, in_window, new,
    updated, failed, posts (the first ten)."""
    from django.utils import timezone

    from .models.services import ServiceProviderRelease
    from .trading_calendar import today_et

    summary = {'news_url': provider.news_url, 'feed_url': '', 'method': '', 'found': 0, 'in_window': 0,
               'new': 0, 'updated': 0, 'failed': 0, 'posts': []}
    if not provider.website:
        summary['method'] = 'no website'
        return summary
    domain = provider.domain or domain_of(provider.website)
    cutoff = today_et() - timedelta(days=round(months * 30.44))

    # The news page: the admin's, else the homepage's link to one.
    news_url = provider.news_url
    home = _get(provider.website)
    if not news_url and home is not None:
        news_url = news_page_link(home[2], home[0], domain)
    summary['news_url'] = news_url

    # 1. A feed.
    candidates: List[str] = []
    page = _get(news_url) if news_url else None
    for src in (page, home):
        if src is not None:
            candidates += feed_links(src[2], src[0])
    candidates += guessed_feeds(news_url, provider.website)
    posts: Dict[str, Dict] = {}
    for feed_url in dict.fromkeys(candidates):
        if not on_site(feed_url, domain):
            continue
        got = _get(feed_url)
        if got is None or not _looks_like_feed(got[1], got[2]):
            continue
        items = parse_feed(got[2])
        if items:
            summary['feed_url'] = feed_url
            summary['method'] = 'feed'
            for it in items:
                posts.setdefault(it['url'], dict(it, source='feed'))
            break

    # 2. The news page's own links, when there is no feed or it does not
    #    reach back to the cutoff (feeds often carry only the latest 10-20).
    oldest = min((p['date'] for p in posts.values() if p.get('date')), default=None)
    if news_url and page is not None and (not posts or (oldest and oldest > cutoff)):
        queue, seen, listing_posts = [news_url], set(), []
        while queue and len(seen) < MAX_LISTING_PAGES:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            got = page if url == news_url else _get(url)
            if got is None:
                continue
            found, more = listing_links(got[2], got[0], news_url, domain)
            listing_posts += found
            queue += [m for m in more if m not in seen]
            time.sleep(FETCH_PAUSE_S)
        for url, text in listing_posts:
            if url not in posts:
                posts[url] = {'title': text, 'url': url, 'date': None, 'summary_html': '', 'content_html': '',
                              'source': 'listing'}
        if listing_posts and not summary['method']:
            summary['method'] = 'listing'

    # 3. The issuer crawler, last: it starts a browser.
    if not posts and browser:
        import asyncio
        from mcp_servers.website_crawler import crawl_news_releases
        try:
            items, _ok = asyncio.run(crawl_news_releases(url=provider.website, months=months,
                                                         custom_news_url=news_url or None))
        except Exception as e:  # noqa: BLE001
            logger.warning(f'[SERVICES] news crawler failed for {provider.website}: {e}')
            items = []
        for it in items:
            url = it.get('url') or ''
            if url and on_site(url, domain):
                posts.setdefault(url, {'title': it.get('title') or '', 'url': url,
                                       'date': parse_date(it.get('date') or ''), 'summary_html': '',
                                       'content_html': '', 'source': 'crawler'})
        if posts:
            summary['method'] = 'crawler'

    summary['found'] = len(posts)
    existing = {r.url: r for r in ServiceProviderRelease.objects.filter(provider=provider)}
    kept = 0
    for url, p in sorted(posts.items(), key=lambda kv: kv[1].get('date') or date.min, reverse=True):
        if kept >= MAX_POSTS:
            break
        if not on_site(url, domain):
            continue
        if p.get('date') and p['date'] < cutoff:
            continue
        old = existing.get(url)
        text, status = '', ''
        feed_text = html_text(p.get('content_html') or '')
        if len(feed_text) >= MIN_FEED_TEXT:
            text, status = feed_text, 'feed'
        elif old is not None and old.full_text:
            text, status = old.full_text, old.body_status
        else:
            text, meta, status = _fetch_post(url)
            p['date'] = p.get('date') or meta.get('date')
            if not p.get('title') or len(p['title']) < 8:
                p['title'] = meta.get('title') or p.get('title') or url
            time.sleep(FETCH_PAUSE_S)
            if p['date'] and p['date'] < cutoff:
                continue  # dated only by its page, and older than the window
        if status in ('failed', 'binary'):
            summary['failed'] += 1
        kept += 1
        summary['in_window'] += 1
        if len(summary['posts']) < 10:
            summary['posts'].append({'date': str(p.get('date') or ''), 'title': p['title'][:120], 'url': url,
                                     'chars': len(text), 'status': status})
        if not apply:
            continue
        fields = {'title': (p['title'] or url)[:500], 'release_date': p.get('date'),
                  'summary': html_text(p.get('summary_html') or '')[:2000], 'full_text': text,
                  'body_status': status, 'source': p['source']}
        if old is None:
            ServiceProviderRelease.objects.create(provider=provider, url=url[:500], **fields)
            summary['new'] += 1
        elif any(getattr(old, k) != v for k, v in fields.items() if v not in ('', None)):
            for k, v in fields.items():
                if v not in ('', None):
                    setattr(old, k, v)
            old.save()
            summary['updated'] += 1

    if apply:
        provider.releases_checked_at = timezone.now()
        update = ['releases_checked_at', 'updated_at']
        if news_url and not provider.news_url:
            provider.news_url = news_url[:500]
            update.append('news_url')
        provider.save(update_fields=update)
    return summary


def summary_line(s: Dict) -> str:
    how = s['method'] or 'nothing found'
    return (f"{s['in_window']} posts in the window ({s['new']} new, {s['updated']} updated, {s['failed']} "
            f"without text) via {how}" + (f" ({s['feed_url']})" if s['feed_url'] else ''))


def dumps(s: Dict) -> str:
    return json.dumps(s, indent=1, default=str, ensure_ascii=False)

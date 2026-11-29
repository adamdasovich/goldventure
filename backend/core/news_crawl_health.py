"""
News-crawl health: is a company's daily crawl still reading its site?

Westhaven rebuilt its site in September 2026 and the daily crawl answered
"0 new, 0 updated" for two months before anyone looked; on 2026-11-22, 52
companies had logged no release item in 18 days. Nothing told them apart
from a quiet company, because the daily crawl looks back three months
(NEWS_SCRAPE_MONTHS_DAILY) and a company with no news in that window logs
the same nothing as one whose news page moved.

This asks the question the daily crawl cannot: for a company with no release
stored in STALE_DAYS, run the same crawl over CHECK_MONTHS (it stores
nothing) and compare what the site shows with the rows on file.

    ok        the site's releases are all on file
    quiet     the site shows nothing in the window and we hold nothing there
    missing   the site shows dated releases we do not hold
    undated   the crawler reads releases but no date on any (they are never
              stored: Q2 Metals from June to November 2026)
    blind     the crawler reads nothing where we hold releases of the last
              year, or have never held any
    error     the check itself failed (timeout, exception)

`missing` is repaired on the spot when it is small: the wide scrape an admin
would trigger by hand (scrape_company_news_task, 48 months), once a company
per WIDE_SCRAPE_EVERY_DAYS. The rest is mailed to ADMIN_EMAIL, once per
change of verdict, and kept on NewsCrawlCheck (Django admin, and
`manage.py news_crawl_health`). The usual fix for `blind` is the company's
`news_url`; for `undated`, the crawler.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from typing import List, Optional

from django.db.models import F, Max, Q
from django.utils import timezone

logger = logging.getLogger(__name__)

STALE_DAYS = 30             # no release stored for this long: worth a look
RECHECK_DAYS = 14           # a company is not looked at again sooner
PER_RUN = 12                # companies a run; a check is 20 s to 5 min
CHECK_MONTHS = 12
# Above the crawler's own limit: a crawl over more than six months gives its
# sweep 300 s, checked before each page (website_crawler, time_limit_no_news),
# so it ends near 300 s plus one page. At 280 s the check cut off the longest
# crawls, the blind ones guessing every pattern, and called them 'error':
# Cygnus Metals on 2026-11-23, with nothing on file.
CRAWL_TIMEOUT_S = 400
WIDE_SCRAPE_MAX = 60        # more missing than this is a person's call
WIDE_SCRAPE_EVERY_DAYS = 30
PROBLEMS = ('missing', 'undated', 'blind', 'error')


def _item_date(item) -> Optional[date]:
    value = item.get('date')
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def judge(items: List[dict], rows: List[dict], today: date) -> dict:
    """The verdict on one crawl. `items`: what the crawler returned (title,
    url, date); `rows`: the company's releases on file (title, url,
    release_date). Pure."""
    from core.models.news import news_title_key, news_url_identity
    keys = {news_title_key(r['title'], r['release_date']) for r in rows} - {''}
    urls = {(r['url'] or '').rstrip('/').lower() for r in rows}
    idents = {news_url_identity(r['url']) for r in rows} - {''}
    newest_on_file = max((r['release_date'] for r in rows if r['release_date']), default=None)

    def on_file(item) -> bool:
        key = news_title_key(item.get('title') or '', _item_date(item))
        url = (item.get('url') or '').rstrip('/').lower()
        ident = news_url_identity(item.get('url') or '')
        return bool((key and key in keys) or url in urls or (ident and ident in idents))

    # An item at an address on file is dated by its row: a listing that
    # prints no year has the crawl give the most recent such day, so Targa's
    # Nov 25, 2024 release read as 2026-11-25, "newest on the site" (2026-11-29).
    # A key two rows of different dates share (a slug a company reuses under
    # a dated directory, Rocky Shore's /news/<day>/<slug>) says nothing.
    dates_at = {}
    for r in rows:
        if r['release_date']:
            for k in ((r['url'] or '').rstrip('/').lower(), news_url_identity(r['url'] or '')):
                if k:
                    dates_at.setdefault(k, set()).add(r['release_date'])
    stored_at = {k: next(iter(d)) for k, d in dates_at.items() if len(d) == 1}

    def site_date(item) -> Optional[date]:
        url = (item.get('url') or '').rstrip('/').lower()
        return stored_at.get(url) or stored_at.get(news_url_identity(item.get('url') or '')) or _item_date(item)

    dated = [it for it in items if _item_date(it)]
    missing = sorted((it for it in dated if not on_file(it)), key=_item_date, reverse=True)
    newest_on_site = max((site_date(it) for it in dated), default=None)
    year_ago = today - timedelta(days=365)
    if missing:
        verdict = 'missing'
    elif items and not dated and any(not on_file(it) for it in items):
        verdict = 'undated'
    elif items:
        verdict = 'ok'
    elif not rows or (newest_on_file and newest_on_file >= year_ago):
        verdict = 'blind'
    else:
        verdict = 'quiet'
    return {
        'verdict': verdict, 'items': len(items), 'dated': len(dated), 'missing': len(missing),
        'newest_on_site': newest_on_site, 'newest_on_file': newest_on_file,
        'missing_items': [{'date': _item_date(it), 'title': (it.get('title') or '')[:120], 'url': it.get('url') or ''}
                          for it in missing[:5]],
    }


def candidates(limit: int = PER_RUN, now=None):
    """Active companies with a website and no release stored in STALE_DAYS,
    not checked in RECHECK_DAYS, the longest unchecked first."""
    from core.models import Company
    now = now or timezone.now()
    today = timezone.localtime(now).date()
    return (
        Company.objects.filter(is_active=True, is_deleted=False).exclude(website='')
        .annotate(_newest=Max('news_releases__release_date'))
        .filter(Q(_newest__lt=today - timedelta(days=STALE_DAYS)) | Q(_newest__isnull=True))
        .exclude(news_crawl_check__checked_at__gte=now - timedelta(days=RECHECK_DAYS))
        .order_by(F('news_crawl_check__checked_at').asc(nulls_first=True), F('_newest').asc(nulls_first=True), 'id')
    )[:limit]


def crawl(company) -> tuple:
    """(items, read_from) of the crawl the daily task runs, over
    CHECK_MONTHS. Stores nothing. Raises on a timeout or a crawler error."""
    from mcp_servers.egress_proxy import proxy_url_for
    from mcp_servers.website_crawler import crawl_news_releases
    items, read_from = asyncio.run(asyncio.wait_for(
        crawl_news_releases(
            url=company.website, months=CHECK_MONTHS, max_depth=2,
            custom_news_url=company.news_url or None,
            cached_news_url=company.last_working_news_url or None,
            proxy_url=proxy_url_for(company, 'news crawl check'),
        ),
        timeout=CRAWL_TIMEOUT_S,
    ))
    return items or [], read_from or ''


def check_company(company, save: bool = True) -> dict:
    """Check one company and (with `save`) keep the result. Returns the
    judge() dict plus 'read_from' and 'note'."""
    from core.models import NewsCrawlCheck, NewsRelease
    rows = list(NewsRelease.objects.filter(company=company).values('title', 'url', 'release_date'))
    today = timezone.localtime().date()
    try:
        items, read_from = crawl(company)
        # What the store would hold back (core/news_guard.py) is not a
        # release missing from the file. Judged only, nothing is written.
        from core.news_guard import screen
        items, _held = screen(company, items)
        result = judge(items, rows, today)
        note = '; '.join(f"{m['date']} {m['title']}" for m in result['missing_items'])
    except asyncio.TimeoutError:
        result = judge([], rows, today)
        result['verdict'], read_from, note = 'error', '', f'timed out after {CRAWL_TIMEOUT_S} s'
    except Exception as exc:  # noqa: BLE001 - the crawler raises a mix of things
        result = judge([], rows, today)
        result['verdict'], read_from, note = 'error', '', f'{type(exc).__name__}: {str(exc)[:300]}'
    result.update(read_from=read_from, note=note)
    if save:
        NewsCrawlCheck.objects.update_or_create(company=company, defaults={
            'checked_at': timezone.now(), 'verdict': result['verdict'], 'items': result['items'],
            'dated': result['dated'], 'missing': result['missing'],
            'newest_on_site': result['newest_on_site'], 'newest_on_file': result['newest_on_file'],
            'read_from': read_from[:500], 'note': note[:2000],
        })
    logger.info('[CRAWL HEALTH] %s (%s): %s, %d items, %d dated, %d missing, site %s / file %s',
                company.name, company.id, result['verdict'], result['items'], result['dated'], result['missing'],
                result['newest_on_site'], result['newest_on_file'])
    return result


def autoscrape() -> bool:
    """NEWS_CRAWL_HEALTH_AUTOSCRAPE=0 keeps the check to reporting."""
    import os
    return os.getenv('NEWS_CRAWL_HEALTH_AUTOSCRAPE', '1').strip().lower() not in ('0', 'false', 'no', '')


def repair(company, result: dict, now=None) -> bool:
    """Queue the wide scrape for a company whose site shows a few releases
    we do not hold. True when queued."""
    from core.models import NewsCrawlCheck
    now = now or timezone.now()
    if result['verdict'] != 'missing' or not 1 <= result['missing'] <= WIDE_SCRAPE_MAX or not autoscrape():
        return False
    check = NewsCrawlCheck.objects.filter(company=company).first()
    if check is None:
        return False
    if check.wide_scrape_at and check.wide_scrape_at > now - timedelta(days=WIDE_SCRAPE_EVERY_DAYS):
        return False
    from core.tasks import scrape_company_news_task
    scrape_company_news_task.delay(company.id)
    NewsCrawlCheck.objects.filter(pk=check.pk).update(wide_scrape_at=now)
    logger.info('[CRAWL HEALTH] %s (%s): wide scrape queued for %d missing', company.name, company.id,
                result['missing'])
    return True


def run(limit: int = PER_RUN) -> dict:
    """Check the next `limit` companies, repair what can be repaired and
    mail what changed. Returns counts by verdict."""
    from core.models import NewsCrawlCheck
    counts, news = {}, []
    for company in list(candidates(limit)):
        result = check_company(company)
        counts[result['verdict']] = counts.get(result['verdict'], 0) + 1
        queued = repair(company, result)
        check = NewsCrawlCheck.objects.filter(company=company).first()
        if check is None:
            continue
        if result['verdict'] in PROBLEMS and check.notified_verdict != result['verdict']:
            news.append((company, result, queued))
        if check.notified_verdict != result['verdict']:
            # Remember what was last said, problem or not: a company that
            # goes blind, recovers and goes blind again is news twice.
            NewsCrawlCheck.objects.filter(pk=check.pk).update(
                notified_verdict=result['verdict'] if result['verdict'] in PROBLEMS else '')
    if news:
        _mail(news)
    counts['mailed'] = len(news)
    return counts


_ADVICE = {
    'missing': 'the site shows releases that are not on file',
    'undated': 'the crawler reads its releases without a date, so none is stored (a crawler fix)',
    'blind': 'the crawler reads nothing from the site (has the news page moved? set news_url)',
    'error': 'the check failed',
}


def _mail(news) -> None:
    from core.email_service import EmailService
    lines = ['The news-crawl health check found these since it last wrote:', '']
    for company, result, queued in news:
        lines.append(f"{company.name} (id {company.id}): {result['verdict']} - {_ADVICE[result['verdict']]}")
        lines.append(f"  crawl: {result['items']} items, {result['dated']} dated, {result['missing']} not on file; "
                     f"newest on the site {result['newest_on_site'] or '-'}, on file {result['newest_on_file'] or '-'}")
        lines.append(f"  read from: {result['read_from'] or '-'} | news_url: {company.news_url or '-'} "
                     f"| website: {company.website}")
        if result['note']:
            lines.append(f"  {result['note'][:400]}")
        if queued:
            lines.append('  a wide scrape (48 months) has been queued')
        elif result['verdict'] == 'missing':
            lines.append(f"  not queued: over {WIDE_SCRAPE_MAX} releases, or scraped in the last "
                         f"{WIDE_SCRAPE_EVERY_DAYS} days; trigger /api/companies/{company.id}/scrape-news/ after a look")
        lines.append('')
    lines.append('Every result: Django admin > News crawl checks, or manage.py news_crawl_health --status')
    try:
        EmailService.send_admin_notice(f'News crawl: {len(news)} compan{"y" if len(news) == 1 else "ies"} to look at',
                                       '\n'.join(lines))
    except Exception as exc:  # noqa: BLE001 - the results are stored either way
        logger.warning('[CRAWL HEALTH] mail failed: %s', exc)

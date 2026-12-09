"""
Everything the platform can fill in for ONE company, in one place.

Onboarding scrapes the website, saves the profile, crawls the news, reads
the team page and runs the Claude verification. It did not touch the other
pipelines: share count, price history, insider filings, financing and
report flags older than the onboarding window, the financial-filings hunt,
release-to-project links, project countries, summaries, the profile vector.
Each of those has a nightly or weekly task that would reach a new company
eventually: the price fetch the next weekday at 4:30 PM, the share count on
Saturday, insiders when the schedule got round to it, the filings hunt
when it was selected. NevGold (company 432, onboarded 2026-10-24) had a
ticker, 56 releases with bodies and 11 people an hour after the click, and
no price, no share count, no market cap, no insiders, no filings and a
financing history that stopped at 90 days.

`backfill_company_task` runs every per-company step now. Steps that are a
query or a couple of HTTP calls run inline; steps that are a crawl or a
browser are dispatched to their own queue (the insider fetch, the two
hunts, the profile vector) and the status endpoint reads their outcome
from the rows they write. The report of the last run is cached per company
for a week (`report_for`) and shown on /admin/companies after onboarding.

Entry points: chained from `scrape_and_save_company_task`, the superuser
endpoint `admin/companies/<id>/backfill/` (POST runs, GET reads), and
`manage.py backfill_company --company ID`.
"""

import io
import logging
import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable, Dict, List, Optional

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache
from django.core.management import call_command
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

CACHE_KEY = 'company-backfill:{}'
CACHE_TTL = 7 * 24 * 3600
# One run per company at a time: the chained task's news-wait retry and an
# admin's click can land together, and two runs would both pass the
# summaries guard before either batch row exists. Held for the task's
# time limit at most.
LOCK_KEY = 'company-backfill-lock:{}'
LOCK_TTL = 1800

# Months of releases the financing-flag backfill scans for a new company.
# Onboarding flags 90 days so a long-listed company does not drop a year of
# closed rounds into the review queue at once; this run is explicit, so it
# goes back far enough to carry the last two or three raises.
FINANCING_FLAG_MONTHS = 12
REPORT_FLAG_MONTHS = 48

# How long to wait for the onboarding news crawl before running the steps
# that read releases (flags, links, summaries). The crawl ran ~3 minutes
# for NevGold; a site that never yields a release stops the wait at the cap.
NEWS_WAIT_RETRIES = 8
NEWS_WAIT_SECONDS = 120

STEPS: List[str] = [
    'listing',            # ticker + exchange present (everything below the line needs them)
    'share_count',        # exchange's own figure (TMX Money / Yahoo)
    'price_history',      # Yahoo daily closes, so the index entry rule can count 60
    'price_today',        # today's quote, current_price and market cap
    'insiders',           # SEDI filings via TMX (dispatched)
    'financing_flags',    # 12 months of financings to Jev, auto-fill follows
    'report_flags',       # technical-report flags over 48 months
    'technical_hunt',     # find the reports those flags name (dispatched)
    'financial_documents',  # annual / quarterly filings catalogue (dispatched)
    'release_projects',   # NewsRelease.project from the title
    'project_locations',  # Project.country / province from the releases
    'duplicates',         # same release stored twice
    'summaries',          # Haiku summaries via the Batches API (applied by the daily task)
    'executives',         # ceo_name / cfo_name from the management table
    'profile_vector',     # company_profiles collection in Chroma (dispatched)
    'logo',               # an inline-svg header logo rendered to a PNG when none was found (dispatched)
]

_SUMMARY_NOTE = 'onboarding backfill company {}'

CEO_RE = re.compile(r'\b(CEO|Chief Executive)\b', re.I)
CFO_RE = re.compile(r'\b(CFO|Chief Financial)\b', re.I)


def report_for(company_id: int) -> Optional[Dict]:
    return cache.get(CACHE_KEY.format(company_id))


def _save(report: Dict) -> None:
    cache.set(CACHE_KEY.format(report['company_id']), report, CACHE_TTL)


QUEUED_TTL = 30 * 60
# Taken with cache.add by the click that queues a run, and dropped when the
# run starts: two clicks (or two tabs) landing together cannot both queue.
QUEUED_KEY = 'company-backfill-queued:{}'


def busy(company_id: int) -> Optional[str]:
    """'running' while a run holds the company's lock, 'waiting' while a run
    is queued or the onboarding chain waits for the news crawl and that mark
    is younger than QUEUED_TTL; None otherwise. The lock rather than the
    report says 'running': a worker killed outright leaves the report at
    'running' for the week it lives, the lock for its time limit only."""
    if cache.get(LOCK_KEY.format(company_id)):
        return 'running'
    if cache.get(QUEUED_KEY.format(company_id)):
        return 'waiting'
    current = report_for(company_id) or {}
    if current.get('status') == 'waiting':
        try:
            started = datetime.fromisoformat(current.get('started_at') or '')
        except ValueError:
            return None
        if timezone.now() - started < timedelta(seconds=QUEUED_TTL):
            return 'waiting'
    return None


def mark_queued(company_id: int) -> bool:
    """
    Show a manual run as 'waiting' from the click, not from the moment a
    worker picks it up: with the interactive worker busy (the onboarding job
    itself, on 2026-11-20) the task sat 80 s in the queue, the checklist
    showed nothing, and the button was clicked five times. False, and
    nothing is queued (the view answers 409), while a run is waiting or
    running (`busy`): until 2026-11-23 only the button stopped a second run,
    and Canuc got six full runs in 40 s. Short TTL: a task that never starts
    must not pin the button for the week the report lives.
    """
    if busy(company_id):
        return False
    if not cache.add(QUEUED_KEY.format(company_id), timezone.now().isoformat(), QUEUED_TTL):
        return False
    cache.set(CACHE_KEY.format(company_id), {
        'company_id': company_id, 'status': 'waiting', 'steps': {},
        'started_at': timezone.now().isoformat(), 'finished_at': None,
        'detail': 'queued, starts when a worker is free',
    }, QUEUED_TTL)
    return True


def clear_queued(company_id: int) -> None:
    """Take the mark back when the enqueue itself failed."""
    cache.delete(QUEUED_KEY.format(company_id))
    cache.delete(CACHE_KEY.format(company_id))


def _step(report: Dict, name: str, status: str, detail: str = '') -> None:
    report['steps'][name] = {'status': status, 'detail': detail[:500],
                             'at': timezone.now().isoformat()}
    _save(report)


def _run(report: Dict, name: str, fn: Callable[[], str]) -> None:
    """Run one inline step; a failure is recorded on the step, not raised,
    so one source being down does not stop the rest."""
    _step(report, name, 'running')
    try:
        detail = fn() or ''
    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 - every step reports its own failure
        logger.exception('[BACKFILL] %s failed for company %s', name, report['company_id'])
        _step(report, name, 'failed', f'{type(exc).__name__}: {exc}')
        return
    status = 'skipped' if detail.startswith('skipped') else 'ok'
    _step(report, name, status, detail)


def _command(name: str, *args, pick: Optional[str] = None) -> str:
    """call_command with its output captured. The detail is the last
    non-empty line (the summary backfill_price_history and
    merge_duplicate_releases end on), or, with `pick`, every line matching
    that regex: the two flag commands end on a '[Complete]' banner and
    print their counts a few lines earlier."""
    out = io.StringIO()
    call_command(name, *[str(a) for a in args], stdout=out, stderr=out)
    lines = [ln.strip() for ln in out.getvalue().splitlines() if ln.strip()]
    if pick:
        hits = [re.sub(r'^\[[A-Za-z ]+\]\s*', '', ln) for ln in lines if re.search(pick, ln)]
        if hits:
            return '; '.join(hits)
    return lines[-1] if lines else ''


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

def step_share_count(company) -> str:
    from core.tasks_share_counts import refresh_share_counts
    rep = refresh_share_counts(company_ids=[company.id], apply=True)
    if rep.get('locked'):
        return 'skipped: a share-count refresh is already running; Saturday covers it'
    company.refresh_from_db(fields=['shares_outstanding', 'shares_outstanding_source',
                                    'shares_outstanding_as_of'])
    if company.shares_outstanding:
        return (f'{company.shares_outstanding:,} shares '
                f'({company.shares_outstanding_source or "on file"} '
                f'{company.shares_outstanding_as_of or ""})'.strip())
    notes = [str(x) for x in (rep.get('no_data') or []) + (rep.get('errors') or []) + (rep.get('mismatch') or [])]
    return 'no count from the exchange' + (f': {notes[0]}' if notes else '')


def step_price_history(company) -> str:
    return _command('backfill_price_history', '--company', company.id, '--apply')


def step_price_today(company) -> str:
    from core.models import StockPrice
    from mcp_servers.stock_price_scraper import StockPriceScraper
    scraper = StockPriceScraper()
    quote = scraper.fetch_company_price(company)
    if not quote:
        n = StockPrice.objects.filter(company=company).count()
        problem = scraper.last_problem  # (kind, detail) or None
        why = ': '.join(str(p) for p in problem) if isinstance(problem, (tuple, list)) else (problem or 'no source answered')
        return f'no quote today ({why}); {n} closes on file'
    if not scraper.save_price(company, quote):
        return 'quote fetched but not saved'
    company.refresh_from_db(fields=['current_price', 'market_cap_usd', 'shares_outstanding'])
    cap = f', market cap US${company.market_cap_usd:,.0f}' if company.market_cap_usd else ''
    return f"{quote.get('date', '')} close {company.current_price}{cap}"


def step_clear_bogus_market_cap(company) -> None:
    """The profile scraper's market-cap regex reads '$111.92' off a page and
    stores it as US$111.92. Below US$1,000 is not a market cap; clear it so
    the first priced day writes the real one (shares x close x FX)."""
    if company.market_cap_usd is not None and company.market_cap_usd < Decimal('1000'):
        company.market_cap_usd = None
        company.save(update_fields=['market_cap_usd'])


def step_insiders(company) -> str:
    from core.tasks_insiders import fetch_insider_filings_task
    res = fetch_insider_filings_task.apply_async(kwargs={'company_ids': [company.id]})
    return f'queued on default ({res.id}); the Insiders tab fills when it lands'


def step_financing_flags(company) -> str:
    return _command('backfill_financing_flags', '--months', FINANCING_FLAG_MONTHS,
                    '--company-id', company.id, '--apply',
                    pick=r'Created \d+ flags|Already flagged|New keyword matches|No new financing')


def step_report_flags(company) -> str:
    return _command('backfill_report_flags', '--months', REPORT_FLAG_MONTHS,
                    '--company-id', company.id,
                    pick=r'Created \d+ flag|Already flagged|New matches|No new report')


def step_technical_hunt(company) -> str:
    from core import report_queue
    from core.models import NewsReportFlag
    from core.tasks import hunt_technical_reports_task
    ids = list(
        NewsReportFlag.objects.filter(news_release__company=company, status='pending')
        .exclude(hunt_status__in=list(report_queue.HELD_STATUSES) + ['auto_queued', 'exhausted', 'not_expected'])
        .values_list('id', flat=True)
    )
    if not ids:
        return 'skipped: no pending report flags to hunt'
    res = hunt_technical_reports_task.apply_async(kwargs={'flag_ids': ids})
    return f'{len(ids)} flag(s) queued on scrape ({res.id}); GPU jobs ride the next batch'


def step_financial_documents(company) -> str:
    from core.tasks_financials import hunt_financial_documents_task
    if not company.website:
        return 'skipped: no website to crawl'
    res = hunt_financial_documents_task.apply_async(kwargs={'company_ids': [company.id]})
    return (f'queued on scrape ({res.id}); filings are catalogued, and recent ones queued for the GPU '
            f'on the next queue night (Mon/Wed/Fri)')


def step_release_projects(company) -> str:
    """The command's loop, scoped to this company. Its summary line is
    '<n> unlinked releases scanned, linked <l> of <m> matched (...)'."""
    from core.models import Project
    if not Project.objects.filter(company=company, is_active=True).exists():
        return 'skipped: no projects'
    return _command('link_release_projects', '--company-id', company.id, '--apply')


def step_project_locations(company) -> str:
    """The command's gazetteer pass, scoped to this company and country
    only (`--no-province`): the evidence is the company's releases as a
    whole, so the province is the one the company mentions most. NevGold's
    Nutmeg Mountain (Idaho) came out Nevada on 2026-10-24. A wrong country
    is rare; a wrong state is likely for any company with projects in two
    of them. `pick` keeps the summary line and the per-project lines
    ('<company> — <project>: <country>  [gazetteer]'), not the dry-run or
    Claude cost lines."""
    from core.models import Project
    candidates = (Project.objects.filter(company=company, is_active=True)
                  .filter(Q(country='') | Q(country__iexact='unknown')))
    if not candidates.exists():
        return 'skipped: every project has a country'
    return _command('backfill_project_locations', '--company-id', company.id, '--no-province',
                    pick=r'projects without a country|\]$')


def step_duplicates(company) -> str:
    return _command('merge_duplicate_releases', '--company-id', company.id, '--apply')


def step_summaries(company) -> str:
    from core import news_summaries as ns
    from core.models import NewsSummaryBatch
    # candidates() excludes rows with a summary, not rows in a batch still
    # running (a batch can take hours and no row knows it is in one), so a
    # second run inside that window would bill the same releases twice.
    # The note submit() stores names the company; an unapplied batch for it
    # from the last day means the summaries are on their way.
    pending = NewsSummaryBatch.objects.filter(
        note=_SUMMARY_NOTE.format(company.id), applied_at__isnull=True,
        created_at__gte=timezone.now() - timedelta(hours=24),
    ).order_by('-created_at').first()
    if pending:
        return (f'skipped: batch {pending.batch_id} ({pending.request_count} releases, '
                f'{pending.status}) submitted {pending.created_at:%Y-%m-%d %H:%M} is not applied yet')
    rows = list(ns.candidates(company_id=company.id))
    if not rows:
        return 'skipped: every release with text has a summary'
    requests, skipped, chars = ns.prepare(rows)
    if not requests:
        return f'skipped: {skipped} release(s) too short to summarise'
    est = ns.estimate_cost(len(requests), chars)
    batches = ns.submit(requests, note=_SUMMARY_NOTE.format(company.id))
    return (f'{len(requests)} release(s) submitted in {len(batches)} batch(es), '
            f"~${est['usd']}; applied by the daily summary task")


def step_executives(company) -> str:
    from core.models import CompanyPerson
    people = list(CompanyPerson.objects.filter(
        company=company, is_current=True, last_seen_at__isnull=False,
    ).order_by('display_order', 'id').values_list('full_name', 'title'))
    fields = []
    if not company.ceo_name:
        for name, title in people:
            if CEO_RE.search(title or ''):
                company.ceo_name = name[:200]
                fields.append('ceo_name')
                break
    if not company.cfo_name:
        for name, title in people:
            if CFO_RE.search(title or ''):
                company.cfo_name = name[:200]
                fields.append('cfo_name')
                break
    if not fields:
        return 'skipped: ' + ('already on file' if company.ceo_name else f'no CEO/CFO title among {len(people)} people')
    company.save(update_fields=fields)
    return ', '.join(f'{f}={getattr(company, f)}' for f in fields)


def step_profile_vector(company) -> str:
    from core.tasks import store_company_profile_in_rag_task
    res = store_company_profile_in_rag_task.apply_async(args=[company.id])
    return f'queued on scrape ({res.id})'


def step_logo(company) -> str:
    """pick_logo reads an <img>; a header that draws its logo as an inline
    svg left the company with initials (core/company_logo_render.py,
    2026-12-07). The render needs a browser, so it runs on the scrape queue."""
    if company.logo_url:
        return 'skipped: a logo is on file'
    if not company.website:
        return 'skipped: no website'
    res = render_company_logo_task.apply_async(args=[company.id])
    return f'queued on scrape ({res.id})'


@shared_task(time_limit=180, soft_time_limit=150)
def render_company_logo_task(company_id: int) -> str:
    """The browser half of step_logo; never raises."""
    from core.company_logo_render import fill_missing_logo
    from core.models import Company
    company = Company.objects.filter(id=company_id).first()
    if company is None:
        return 'skipped: no such company'
    try:
        return fill_missing_logo(company)
    except SoftTimeLimitExceeded:
        return 'failed: timed out'
    except Exception as exc:  # noqa: BLE001 - a logo is not worth a retry
        logger.warning('[LOGO] company %s: %s', company_id, exc)
        return f'failed: {type(exc).__name__}'


# ---------------------------------------------------------------------------
# The task
# ---------------------------------------------------------------------------

def _news_crawl_done(company) -> bool:
    from core.models import NewsRelease
    return bool(company.last_working_news_url) or NewsRelease.objects.filter(company=company).exists()


def run_backfill(company_id: int, steps: Optional[List[str]] = None) -> Dict:
    """Run the steps inline (the task and the command both end up here)."""
    from core.models import Company

    # Pipeline order whatever order the caller named them in: today's quote
    # stamps the market cap from the share count, so share_count runs first.
    wanted = sorted({s for s in (steps or STEPS) if s in STEPS}, key=STEPS.index)
    if not cache.add(LOCK_KEY.format(company_id), timezone.now().isoformat(), LOCK_TTL):
        # Not saved: the running run owns the cached report.
        return {'company_id': company_id, 'status': 'locked', 'requested': wanted, 'steps': {},
                'error': f'another backfill for company {company_id} has run since '
                         f'{cache.get(LOCK_KEY.format(company_id))}'}
    # The queued mark ends here: from now the lock says the run is on.
    cache.delete(QUEUED_KEY.format(company_id))
    try:
        return _run_backfill_locked(company_id, wanted)
    finally:
        cache.delete(LOCK_KEY.format(company_id))


def _run_backfill_locked(company_id: int, wanted: List[str]) -> Dict:
    from core.models import Company

    report = {
        'company_id': company_id, 'started_at': timezone.now().isoformat(),
        'finished_at': None, 'status': 'running', 'requested': wanted, 'steps': {},
    }
    _save(report)
    try:
        company = Company.objects.get(id=company_id, is_deleted=False)
    except Company.DoesNotExist:
        report.update(status='failed', finished_at=timezone.now().isoformat(),
                      error=f'company {company_id} not found')
        _save(report)
        return report

    listed = bool(company.ticker_symbol and company.exchange)
    if 'listing' in wanted:
        if listed:
            _step(report, 'listing', 'ok', f'{company.exchange.upper()}: {company.ticker_symbol}')
        else:
            _step(report, 'listing', 'blocked',
                  'no ticker or exchange on the company; set them and run the backfill again '
                  '(prices, share count, insiders and the index all key on the symbol)')
    step_clear_bogus_market_cap(company)

    market_steps = {
        'share_count': step_share_count, 'price_history': step_price_history,
        'price_today': step_price_today, 'insiders': step_insiders,
    }
    other_steps = {
        'financing_flags': step_financing_flags, 'report_flags': step_report_flags,
        'technical_hunt': step_technical_hunt, 'financial_documents': step_financial_documents,
        'release_projects': step_release_projects, 'project_locations': step_project_locations,
        'duplicates': step_duplicates, 'summaries': step_summaries,
        'executives': step_executives, 'profile_vector': step_profile_vector,
        'logo': step_logo,
    }
    # Whatever happens below, the cached report leaves 'running': the
    # checklist disables "Run backfill" while a run is in progress, so a
    # soft time limit or a failure outside a step must not pin it there
    # for the week the cache lives.
    try:
        for name in wanted:
            if name in market_steps:
                if not listed:
                    _step(report, name, 'blocked', 'needs a ticker')
                    continue
                _run(report, name, lambda fn=market_steps[name]: fn(company))
            elif name in other_steps:
                _run(report, name, lambda fn=other_steps[name]: fn(company))
        report['status'] = 'done'
    except BaseException as exc:
        report['status'] = 'failed'
        report['error'] = f'{type(exc).__name__}: {exc}'[:500]
        raise
    finally:
        for step in report['steps'].values():
            if step['status'] == 'running':
                step['status'] = 'failed'
                step['detail'] = step['detail'] or 'interrupted'
        report['finished_at'] = timezone.now().isoformat()
        _save(report)
        logger.info('[BACKFILL] company %s %s: %s', company_id, report['status'],
                    {k: v['status'] for k, v in report['steps'].items()})
    return report


@shared_task(bind=True, max_retries=NEWS_WAIT_RETRIES, time_limit=1800, soft_time_limit=1740)
def backfill_company_task(self, company_id: int, steps: Optional[List[str]] = None,
                          wait_for_news: bool = True):
    """
    Fill in everything the platform can for one company.

    `wait_for_news`: the onboarding chain sets it; the flags, links and
    summaries read the releases, so the task re-queues itself every two
    minutes until the onboarding news crawl has written something, up to
    NEWS_WAIT_RETRIES times. A manual run passes False and runs at once.
    """
    from core.models import Company
    try:
        company = Company.objects.get(id=company_id)
    except Company.DoesNotExist:
        return {'status': 'failed', 'error': f'company {company_id} not found'}

    if wait_for_news and not _news_crawl_done(company) and self.request.retries < NEWS_WAIT_RETRIES:
        cache.set(CACHE_KEY.format(company_id), {
            'company_id': company_id, 'status': 'waiting', 'steps': {},
            'started_at': timezone.now().isoformat(), 'finished_at': None,
            'detail': f'waiting for the news crawl (check {self.request.retries + 1} of {NEWS_WAIT_RETRIES})',
        }, CACHE_TTL)
        raise self.retry(countdown=NEWS_WAIT_SECONDS)

    report = run_backfill(company_id, steps)
    if report['status'] == 'locked' and self.request.retries < NEWS_WAIT_RETRIES:
        # Another run holds the company (an admin click while this one was
        # waiting for the crawl, usually); come back when it is done.
        raise self.retry(countdown=60)
    return report

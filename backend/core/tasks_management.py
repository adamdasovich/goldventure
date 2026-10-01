"""
Management-tab tasks: who runs each company and who sits on its board.

  refresh_management_task          nightly, 1:30 AM ET, scrape queue. Visits
                                   the companies whose next check has come
                                   (about monthly each) plus never-checked
                                   ones, reads their team pages, and asks
                                   Claude for the people only when the page
                                   text changed since the last read.
  scrape_company_management_task   one company, now. Queued by onboarding a
                                   minute after the company is saved, and
                                   by `manage.py scrape_management`.

News trigger: before choosing companies, the nightly run sweeps the last two
weeks of NewsRelease rows for management changes (the classifier's
'management' type, or a title pairing an action such as "appoints" with a
role such as "CFO"; see is_management_news). A company with a new one is
read first that night and then every two days until its team page shows
someone joining or leaving, or two weeks pass. A sweep rather than a save
signal because the classifier often sets release_type later, in bulk
updates that send no signal.

Pages: mcp_servers/management_scraper.py. Claude, checks and saving:
core/management_extraction.py. Schedule and memory: ManagementScrapeState.
The nightly run samples free memory and load before every company
(core/resource_guard.py, the financial pipeline's thresholds) and leaves the
rest for the next night if the box is busy.

Everything here is imported by core/tasks.py so Celery's autodiscovery
registers it; the task names are core.tasks_management.*.
"""

import asyncio
import logging
import random
import re
from datetime import datetime, time as dtime, timedelta
from typing import Dict, List, Optional

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.db.models import Case, F, IntegerField, Q, Value, When
from django.utils import timezone

from .tasks import log_task_failure

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = {
    'ENABLED': True,
    # A first pass over ~400 companies drains in ten nights at 40; once
    # drained, a 30-day cycle is ~13 a night.
    'MAX_COMPANIES_PER_RUN': 40,
    # Teams change a few times a year. A month keeps a departure or an
    # appointment from showing for long, at one page fetch per company when
    # nothing changed (no Claude call).
    'RECHECK_DAYS': 30,
    # Spread the first pass's companies over the following month instead of
    # bringing all of them due on one night.
    'RECHECK_JITTER_DAYS': 6,
    'NO_PAGE_RECHECK_DAYS': 30,
    # Retry spacing after consecutive failures (unreachable site, API error).
    'FAILURE_BACKOFF_DAYS': [1, 3, 7, 14, 30],
    # Re-read soon after a read that found far fewer people than are shown.
    'SUSPICIOUS_RECHECK_DAYS': 3,
    # News trigger: releases this recent are swept nightly; a matching one
    # watches the company for WATCH_DAYS from its release date, re-reading
    # every WATCH_RECHECK_DAYS (a page load; Claude only if the text changed).
    'NEWS_LOOKBACK_DAYS': 14,
    'WATCH_DAYS': 14,
    'WATCH_RECHECK_DAYS': 2,
}

# A title announcing a change: an action NEAR a role, in the same clause. The
# action alone also matches "Appoints Market Maker"; the role alone matches
# every release quoting the CEO; both anywhere in the title matched "Strengthens
# Balance Sheet; CEO Comments" and "Joins Russell Microcap Index, says
# President". French titles are common (Midland, Sirios).
_CHANGE_ROLE = re.compile(
    r"\b(?:ceo|cfo|coo|cto|chief|president|vice[\s-]+president|vp|chair(?:man|woman|person)?|"
    r"directors?|board|officers?|corporate\s+secretary|general\s+manager|executive|management|"
    r"leadership|team|président|vice-président|administrat(?:eur|rice)s?|conseil)\b",
    re.IGNORECASE,
)
# Unambiguous on their own: the role may come before ("President and CEO to
# Retire") or after ("Appoints Jane Doe as CFO"), within a few words.
_STRONG_ACTION = re.compile(
    r"\b(?:appoint(?:s|ed|ment|ments)?|resign(?:s|ed|ation)?|steps?\s+down|stepping\s+down|"
    r"retire(?:s|d|ment)?|succession|successor|departure|"
    r"nomme|nommé|nommée|nomination\s+(?:de|d['’])|démission|demission)\b",
    re.IGNORECASE,
)
# Ordinary verbs that announce a change only when a role follows closely:
# "Strengthens Board", "Names Jane Doe CFO", "Election of Two New Directors".
_WEAK_ACTION = re.compile(
    r"\b(?:names?|named|elect(?:s|ed|ion)?|welcomes?|hires?|promot(?:es|ed|ion))\b", re.IGNORECASE)
_OBJECT_ACTION = re.compile(r"\b(?:joins?|strengthens?|adds?|expands?|bolsters?)\b", re.IGNORECASE)
# A role and a change noun side by side: "Board Changes", "Board of Directors
# Changes", "Chair Transition", "Change of CEO", "Changes to its Board",
# "Change in Leadership".
_CHANGE_PHRASE = re.compile(
    r"\b(?:management|board(?:\s+of\s+directors)?|leadership|executive|directors?|chair\w*|"
    r"ceo|cfo|president|team)\s+(?:changes?|transition|renewal|succession|appointments?)\b|"
    r"\bchanges?\s+(?:of|in|to)\s+(?:(?:the|its|our|their)\s+)?"
    r"(?:ceo|cfo|chair\w*|president|board|management|directors?|leadership|executive|team|officers?)\b",
    re.IGNORECASE,
)
# "Retirement of Convertible Debentures Held by Directors" retires a security,
# not a person. Struck from the title before any other test.
_SECURITY_RETIREMENT = re.compile(
    r"\bretire(?:s|d|ment)?\s+(?:of\s+)?(?:[\w$%.,-]+\s+){0,3}?"
    r"(?:debentures?|notes?|debt|loans?|bonds?|shares?|warrants?|options?|facilit(?:y|ies)|units?|"
    r"royalt(?:y|ies)|streams?)\b",
    re.IGNORECASE,
)
# A role and an action do not reach across these: '; CEO Comments',
# ', says President', ' - Q3 Results'.
_CLAUSE = re.compile(r"\s*(?:[;:|•]|\s[-–—]\s|,\s*(?:says|said|comments|commented)\b)\s*", re.IGNORECASE)
# Every company's AGM release names an "Election of Directors" of the same
# board; it is a change only when the title also says so.
_AGM = re.compile(r"\b(?:annual\s+(?:general\s+)?(?:and\s+special\s+)?meeting|agm|agsm)\b", re.IGNORECASE)
_NEW = re.compile(r"\bnew\b", re.IGNORECASE)


def _word_at(text: str, pos: int) -> int:
    return len(re.findall(r"\S+", text[:pos]))


def _role_near(clause: str, action_re, before: int, after: int) -> bool:
    """An action in `clause` with a role at most `before` words ahead of it
    or `after` words behind it."""
    roles = [_word_at(clause, m.start()) for m in _CHANGE_ROLE.finditer(clause)]
    if not roles:
        return False
    for m in action_re.finditer(clause):
        at = _word_at(clause, m.start())
        if any(-before <= r - at <= after for r in roles):
            return True
    return False


# ASX "Change of Director's Interest Notice" (Appendix 3Y) is a director's
# share dealing, not a change of director: 5 of the 10 title-only matches over
# the 90 days to 2026-10-01.
_NOT_CHANGE = re.compile(r"director[’']?s?[’']?\s+interest|interest\s+notice|appendix\s+3[xyz]",
                         re.IGNORECASE)


def is_management_news(title: str, release_type: str = '') -> bool:
    """A release announcing someone joining or leaving the team or board."""
    if release_type == 'management':
        return True
    title = title or ''
    if _NOT_CHANGE.search(title):
        return False
    title = _SECURITY_RETIREMENT.sub(' ', title)
    strong = weak = False
    for clause in _CLAUSE.split(title):
        if _role_near(clause, _STRONG_ACTION, before=8, after=10) or _CHANGE_PHRASE.search(clause):
            strong = True
            break
        # A comma ends a weak action's reach too: "Names New Drill Target,
        # CEO to Present at ..." is not a change.
        for part in clause.split(','):
            if (_role_near(part, _WEAK_ACTION, before=0, after=9)
                    or _role_near(part, _OBJECT_ACTION, before=0, after=3)):
                weak = True
    if strong:
        return True
    return weak and (not _AGM.search(title) or bool(_NEW.search(title)))


def pipeline_config() -> Dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(getattr(settings, 'MANAGEMENT_PIPELINE', {}) or {})
    return cfg


def eligible_companies():
    from .models import Company
    return Company.objects.filter(is_active=True, is_deleted=False).exclude(website='')


def due_states(now):
    """States the next run selects: companies watched after management news
    first, then earliest next_crawl_at. NULL next_crawl_at is due."""
    from .models import ManagementScrapeState
    return (
        ManagementScrapeState.objects
        .filter(Q(next_crawl_at__lte=now) | Q(next_crawl_at__isnull=True))
        .exclude(status='disabled')
        .filter(company__is_active=True, company__is_deleted=False)
        .exclude(company__website='')
        .annotate(watched=Case(When(watch_until__gt=now, then=Value(0)), default=Value(1),
                               output_field=IntegerField()))
        .order_by('watched', F('next_crawl_at').asc(nulls_first=True))
    )


def sweep_management_news(now=None, cfg: Optional[Dict] = None, dry_run: bool = False) -> List[Dict]:
    """
    Bring due every company with a management-change release newer than the
    one that last triggered it. Returns what was (or, on a dry run, would
    be) triggered.
    """
    from .models import ManagementScrapeState, NewsRelease

    cfg = cfg or pipeline_config()
    now = now or timezone.now()
    since = timezone.localdate(now) - timedelta(days=cfg['NEWS_LOOKBACK_DAYS'])
    rows = (NewsRelease.objects
            .filter(release_date__gte=since, company__is_active=True, company__is_deleted=False)
            .exclude(company__website='')
            .only('id', 'company_id', 'title', 'release_type', 'release_date')
            .order_by('company_id', '-release_date', '-id'))
    newest = {}
    for release in rows:
        if release.company_id not in newest and is_management_news(release.title, release.release_type):
            newest[release.company_id] = release

    states = {s.company_id: s for s in ManagementScrapeState.objects
              .filter(company_id__in=newest).select_related('trigger_release')}
    triggered = []
    for company_id, release in newest.items():
        state = states.get(company_id)
        if state and (state.status == 'disabled' or state.trigger_release_id == release.id):
            continue
        previous = state.trigger_release if state else None
        if previous and (previous.release_date, previous.id) >= (release.release_date, release.id):
            continue
        watch_end = timezone.make_aware(
            datetime.combine(release.release_date + timedelta(days=cfg['WATCH_DAYS']), dtime.max))
        if watch_end <= now:
            continue
        triggered.append({'company_id': company_id, 'release_id': release.id,
                          'release_date': release.release_date, 'title': release.title})
        if dry_run:
            continue
        # Only the trigger's own three columns, one company at a time: a full
        # save would overwrite whatever an interactive read or an admin wrote
        # since the states were loaded, and one failure must not cost the
        # rest of the night's triggers.
        try:
            obj, created = ManagementScrapeState.objects.get_or_create(
                company_id=company_id,
                defaults={'trigger_release': release, 'watch_until': watch_end, 'next_crawl_at': now})
            if not created:
                ManagementScrapeState.objects.filter(pk=obj.pk).update(
                    trigger_release=release,
                    watch_until=max(obj.watch_until or watch_end, watch_end),
                    next_crawl_at=now,
                )
        except Exception:
            logger.exception(f"[MGMT] Could not record management news for company {company_id}")
            triggered.pop()
    if triggered:
        logger.info(f"[MGMT] Management news {'would bring' if dry_run else 'brought'} "
                    f"{len(triggered)} company(ies) due: "
                    + '; '.join(f"{t['company_id']}: {t['title'][:60]}" for t in triggered[:10]))
    return triggered


def select_companies(now, company_ids: Optional[List[int]] = None, limit: int = 40) -> List:
    """Due states first, then companies never checked."""
    base = eligible_companies()
    if company_ids:
        return list(base.filter(id__in=company_ids).order_by('id'))
    ids = list(due_states(now).values_list('company_id', flat=True)[:limit])
    if len(ids) < limit:
        ids.extend(base.filter(management_scrape_state__isnull=True)
                   .order_by('id').values_list('id', flat=True)[:limit - len(ids)])
    by_id = {c.id: c for c in base.filter(id__in=ids)}
    return [by_id[i] for i in ids if i in by_id]


def _next_ok(now, cfg, state=None):
    """The next visit after a good read: soon while the company is watched
    after management news, else the monthly recheck."""
    if state is not None and state.watch_until:
        if state.watch_until > now:
            return now + timedelta(days=cfg['WATCH_RECHECK_DAYS'])
        state.watch_until = None
    return now + timedelta(days=cfg['RECHECK_DAYS'] + random.uniform(0, cfg['RECHECK_JITTER_DAYS']))


def _next_failure(now, cfg, failures: int):
    backoff = cfg['FAILURE_BACKOFF_DAYS']
    return now + timedelta(days=backoff[min(max(failures, 1), len(backoff)) - 1])


def _held_marker(digest: str) -> str:
    """content_hash for page text whose read was held as a suspicious drop.
    'h' plus 63 hex characters: never equal to a real 64-character digest,
    so the unchanged-page shortcut never skips the confirming read."""
    return 'h' + digest[:63]


# The ManagementScrapeState columns a read writes (watch_until only when the
# read changed it).
READ_FIELDS = ['status', 'last_result', 'last_crawl_at', 'consecutive_failures', 'next_crawl_at',
               'team_urls', 'content_hash', 'people_found', 'last_extracted_at', 'model',
               'input_tokens', 'output_tokens', 'updated_at']


def refresh_company(company, force: bool = False, dry_run: bool = False,
                    cfg: Optional[Dict] = None) -> Dict:
    """
    Read one company's team pages and update its people.

    force: call Claude even when the page text is unchanged.
    dry_run: crawl and extract, write nothing. The Claude call is still made
        (and billed) unless the pages are unchanged.

    Returns a result dict: outcome, people (as cleaned), dropped, pages,
    usage, save stats.
    """
    from mcp_servers.management_scraper import content_hash, gather_team_pages

    from .management_extraction import (
        ManagementExtractionError, apply_people, call_claude, clean_people,
        estimate_cost_usd, is_suspicious_drop, mark_seen,
    )
    from .models import CompanyPerson, ManagementScrapeState

    cfg = cfg or pipeline_config()
    now = timezone.now()
    state = (ManagementScrapeState.objects.filter(company=company).first()
             or ManagementScrapeState(company=company))
    loaded_watch = state.watch_until
    out = {'company_id': company.id, 'company': company.name, 'outcome': '', 'pages': [],
           'people': [], 'dropped': [], 'usage': None, 'cost_usd': 0.0, 'save': None}

    def finish(status: str, result: str, next_at, failed: bool = False):
        out['outcome'] = status
        out['result'] = result
        if dry_run:
            return out
        state.status = status
        state.last_result = result[:300]
        state.last_crawl_at = now
        state.consecutive_failures = (state.consecutive_failures + 1) if failed else 0
        state.next_crawl_at = next_at if not failed else _next_failure(now, cfg, state.consecutive_failures)
        if state.pk:
            # Not the admin's team_url_override or notes, nor the news
            # sweep's trigger_release / watch_until, any of which can change
            # during the minute this read takes.
            fields = READ_FIELDS + (['watch_until'] if state.watch_until != loaded_watch else [])
            state.save(update_fields=fields)
        else:
            state.save()
        return out

    if state.pk and state.status == 'disabled':
        # An admin's decision; no read of any kind (onboarding, the command,
        # the nightly run) may switch it back on.
        out['outcome'] = 'disabled'
        out['result'] = 'disabled in admin; not read'
        return out

    crawl = asyncio.run(gather_team_pages(company.website, state.team_url_override))
    out['pages'] = [{'url': p.url, 'chars': len(p.text), 'roles': p.role_hits} for p in crawl.pages]
    if not crawl.reached_site:
        return finish('unreachable', f'website did not load ({crawl.pages_fetched} attempts)', None, failed=True)
    if not crawl.pages:
        return finish('no_page', f'no team page in {crawl.pages_fetched} page(s)',
                      now + timedelta(days=cfg['NO_PAGE_RECHECK_DAYS']))

    digest = content_hash(crawl.pages)
    if not force and state.pk and state.status == 'ok' and digest == state.content_hash:
        if not dry_run:
            mark_seen(company, now)
            state.team_urls = [p.url for p in crawl.pages]
        return finish('ok', f'unchanged; {state.people_found} people', _next_ok(now, cfg, state))

    try:
        raw, usage = call_claude(company.name, company.website, crawl.pages)
    except ManagementExtractionError as exc:
        return finish('failed', f'extraction: {exc}', None, failed=True)
    out['usage'] = usage
    out['cost_usd'] = estimate_cost_usd(usage['model'], usage['input_tokens'], usage['output_tokens'])
    people, dropped = clean_people(raw, crawl.pages)
    out['people'], out['dropped'] = people, dropped
    if dropped:
        logger.info(f"[MGMT] {company.name}: dropped {len(dropped)}: {'; '.join(dropped[:8])}")

    if not dry_run:
        state.model = usage['model'][:60]
        state.input_tokens = usage['input_tokens']
        state.output_tokens = usage['output_tokens']
        state.last_extracted_at = now

    shown = CompanyPerson.displayed(company.id).count()
    if not people:
        if shown:
            # A page that read as a team page but gave nobody, where people
            # are shown: keep them and look again soon.
            return finish('no_people', f'nobody read from {len(crawl.pages)} page(s); {shown} kept',
                          now + timedelta(days=cfg['SUSPICIOUS_RECHECK_DAYS']))
        return finish('no_people', f'nobody read from {len(crawl.pages)} page(s)',
                      now + timedelta(days=cfg['NO_PAGE_RECHECK_DAYS']))

    # A drop held on the previous read, of this same page text: confirmed.
    confirming = state.content_hash == _held_marker(digest)
    if dry_run:
        out['save'] = {'would_hold': not confirming and is_suspicious_drop(shown, len(people))}
        return finish('ok', f'{len(people)} people (dry run)', None)

    saved = apply_people(company, people, now, allow_drop=confirming)
    out['save'] = saved
    state.team_urls = [p.url for p in crawl.pages]
    state.people_found = len(people)
    if saved['held']:
        # Remember the text as held, not read: the next visit re-reads it,
        # and if the page still says the same, the smaller team stands.
        state.content_hash = _held_marker(digest)
        return finish('ok', f'{len(people)} people, {shown} shown before: previous team kept '
                            f'until a re-read confirms', now + timedelta(days=cfg['SUSPICIOUS_RECHECK_DAYS']))
    state.content_hash = digest
    if state.watch_until and not saved['first_read'] and (saved['created'] or saved['retired']):
        # Someone joined or left against a team already on record: the change
        # the news announced has reached the page. A first read proves
        # nothing (everyone is new), so the watch runs on.
        state.watch_until = None
    return finish('ok', f"{len(people)} people ({saved['created']} new, {saved['retired']} left)",
                  _next_ok(now, cfg, state))


@shared_task(bind=True, time_limit=5400, soft_time_limit=5280, on_failure=log_task_failure)
def refresh_management_task(self, company_ids=None, limit=None, force=False, dry_run=False):
    """Nightly: read the team pages of the companies due a check."""
    from .resource_guard import RunMeter, wait_for_headroom

    cfg = pipeline_config()
    if not cfg['ENABLED'] and not company_ids:
        logger.info("[MGMT] Disabled by MANAGEMENT_PIPELINE['ENABLED']; nothing to do")
        return {'status': 'disabled'}

    now = timezone.now()
    triggered = []
    if not company_ids:
        try:
            triggered = sweep_management_news(now, cfg, dry_run=dry_run)
        except Exception:
            # The monthly schedule still runs without the news trigger.
            logger.exception("[MGMT] Management-news sweep failed")
    companies = select_companies(now, company_ids, limit or cfg['MAX_COMPANIES_PER_RUN'])
    meter = RunMeter()
    stats = {'selected': len(companies), 'ok': 0, 'unchanged': 0, 'no_page': 0, 'no_people': 0,
             'unreachable': 0, 'failed': 0, 'errors': 0, 'people': 0, 'claude_calls': 0,
             'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0.0, 'stopped_for_resources': False,
             'news_triggered': len(triggered)}
    logger.info(f"[MGMT] {len(companies)} company site(s) to read{' (dry run)' if dry_run else ''}")

    for position, company in enumerate(companies):
        ok, waited, snap = wait_for_headroom()
        meter.observe(snap, waited)
        if not ok:
            stats['stopped_for_resources'] = True
            logger.warning(f"[MGMT] Stopping for resource pressure; {len(companies) - position} "
                           f"company(ies) stay due for the next run")
            break
        try:
            result = refresh_company(company, force=force, dry_run=dry_run, cfg=cfg)
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:
            stats['errors'] += 1
            logger.exception(f"[MGMT] {company.name} failed: {e}")
            if not dry_run:
                from .models import ManagementScrapeState
                ManagementScrapeState.objects.update_or_create(
                    company=company,
                    defaults={'next_crawl_at': now + timedelta(days=1),
                              'last_result': f'error: {str(e)[:250]}'},
                )
            continue
        outcome = result['outcome']
        if outcome == 'ok' and result.get('usage') is None:
            stats['unchanged'] += 1
        elif outcome in stats:
            stats[outcome] += 1
        if result.get('usage'):
            stats['claude_calls'] += 1
            stats['input_tokens'] += result['usage']['input_tokens']
            stats['output_tokens'] += result['usage']['output_tokens']
            stats['cost_usd'] = round(stats['cost_usd'] + result['cost_usd'], 4)
        stats['people'] += len(result.get('people') or [])
        logger.info(f"[MGMT] {company.name}: {outcome}: {result.get('result', '')}")

    stats['resources'] = meter.as_dict()
    logger.info(f"[MGMT] Complete: {stats}")
    return stats


@shared_task(bind=True, time_limit=900, soft_time_limit=840, on_failure=log_task_failure)
def scrape_company_management_task(self, company_id: int, force: bool = True):
    """One company, now (onboarding, or by hand)."""
    if not pipeline_config()['ENABLED']:
        return {'status': 'skipped', 'reason': "MANAGEMENT_PIPELINE['ENABLED'] is off"}
    # Active, not deleted, with a website: an onboarding queued for a company
    # deactivated or deleted in the minute since must not be crawled.
    company = eligible_companies().filter(pk=company_id).first()
    if not company:
        return {'status': 'skipped', 'reason': 'no such active company with a website'}
    result = refresh_company(company, force=force)
    logger.info(f"[MGMT] {company.name}: {result['outcome']}: {result.get('result', '')}")
    return {k: result.get(k) for k in ('company_id', 'outcome', 'result', 'cost_usd')}

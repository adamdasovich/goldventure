"""
Management-tab tasks: who runs each company and who sits on its board.

  refresh_management_task          nightly, 1:30 AM ET, scrape queue. Visits
                                   the companies whose next check has come
                                   (about monthly each) plus never-checked
                                   ones, reads their team pages, and asks
                                   Claude for the people only when the page
                                   text changed since the last read.
  scrape_company_management_task   one company, now. Queued by onboarding a
                                   minute after the company is saved.

News trigger: before choosing companies, the nightly run sweeps the last two
weeks of NewsRelease rows for management changes (see is_management_news). A
company with a new one is read first that night and then every two days until
its team page shows someone joining or leaving, or two weeks pass. A sweep
rather than a save signal because the classifier often sets release_type
later, in bulk updates that send no signal.

Pages: mcp_servers/management_scraper.py. Claude, checks and saving:
core/management_extraction.py. Schedule and memory: ManagementScrapeState,
whose `status` is the last read's outcome and whose `enabled` is the admin's
switch (no read writes it); content_hash + content_outcome remember what
Claude answered for which text, and pending_change holds a team change one
read showed until the next confirms it (status 'held'). A read whose known
team page did not load is retried the next night ('partial') before the rest
is taken as the team. The nightly run samples free memory and load before
every company (core/resource_guard.py) and leaves the rest for the next night
if the box is busy or its time budget is spent. Next visits fall due at
midnight Eastern of their day.

Everything here is imported by core/tasks.py so Celery's autodiscovery
registers it; the task names are core.tasks_management.*.
"""

import asyncio
import copy
import logging
import random
import re
import time
from datetime import datetime, time as dtime, timedelta
from typing import Dict, List, Optional, Sequence

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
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
    # appointment from showing for long, at last time's team pages and no
    # Claude call when nothing changed.
    'RECHECK_DAYS': 30,
    # Spread the first pass's companies over the following month instead of
    # bringing all of them due on one night.
    'RECHECK_JITTER_DAYS': 6,
    'NO_PAGE_RECHECK_DAYS': 30,
    # Retry spacing after consecutive failures (unreachable site, API error).
    'FAILURE_BACKOFF_DAYS': [1, 3, 7, 14, 30],
    # The read that confirms a team change (status 'held'), or looks again
    # after a first read that found nobody.
    'CONFIRM_RECHECK_DAYS': 2,
    # A known team page did not load: read again before taking the rest.
    'PARTIAL_RECHECK_DAYS': 1,
    # News trigger: releases this recent are swept nightly; a matching one
    # watches the company for WATCH_DAYS from its release date, re-reading
    # every WATCH_RECHECK_DAYS (Claude only if the text changed).
    'NEWS_LOOKBACK_DAYS': 14,
    'WATCH_DAYS': 14,
    'WATCH_RECHECK_DAYS': 2,
}

# No two reads of one company at once (nightly vs onboarding vs command).
# Longer than the longest read: 8 page loads, every Claude attempt of a read
# (management_extraction.CALL_BUDGET_S, 12 minutes, the brief retry
# included) and a browser restart come to ~21 minutes. RunLock.TTL_S, renewed
# once per company, rests on the same bound.
READ_LOCK_S = 30 * 60
# The nightly task's soft limit, and the margin it stops short of it by: a
# company read can take 8 page loads and a Claude call.
RUN_SOFT_LIMIT_S = 5280
RUN_STOP_MARGIN_S = 420
# No page load or Claude call starts this close to a task's soft limit: a
# limit that lands inside a page load is swallowed by crawl4ai (it catches
# Exception), and the read would run on into the hard limit's kill.
WORK_STOP_MARGIN_S = 300
# A Claude attempt must end this long before the soft limit.
CALL_END_MARGIN_S = 20
# A confirming call that fails (or names nobody) on text already answered is
# tried this many times in all; then the change is dropped.
CONFIRM_ATTEMPTS = 2
# A company read without bios because its full answer was cut off is read
# that way at once next time (no doomed full call first), until a read names
# fewer people than this (~590 output tokens a person with a bio fits 16,000).
BRIEF_RECHECK_PEOPLE = 20
# The confirming read of a team change must come at least this long after
# the read that first saw it: a second look minutes later (an overlapping
# run, a re-onboard) is the same look.
MIN_CONFIRM_GAP = timedelta(hours=12)
# One nightly run (or bulk command) at a time.
RUN_LOCK = 'mgmt-run-lock'

# ---------------------------------------------------------------------------
# News matcher
# ---------------------------------------------------------------------------

# One role vocabulary for every rule below, English and French. A title
# announcing a change has an action NEAR a role, in the same clause: the
# action alone also matches "Appoints Market Maker", the role alone every
# release quoting the CEO. "Board Lot" is not the board; an advisory board,
# committee or council is (the tab lists advisors). A named adviser ("as
# Technical Advisor") is not: it matches every firm engaged as one.
_ROLE_ALT = (
    r"ceo|cfo|coo|cto|chief(?:\s+(?:executive|financial|operating|technical|geologist))?(?:\s+officer)?|"
    r"presidents?|vice[\s-]+presidents?|vps?|chair(?:man|woman|person)?|directors?|board(?!\s+lots?\b)|"
    r"officers?|corporate\s+secretary|general\s+manager|executive|management|leadership|team|"
    r"advisory\s+(?:board|committee|council)|"
    r"treasurer|tr[ée]sori(?:er|[èe]re)|"
    r"pr[ée]sidente?|vice-pr[ée]sidente?|chef\s+de\s+la\s+direction(?:\s+financi[èe]re)?|"
    r"chef\s+des\s+finances|chef\s+de\s+l['’]exploitation|g[ée]ologue\s+en\s+chef|"
    r"secr[ée]taire(?:\s+corporati(?:f|ve))?|directeur|directrice|administrat(?:eur|rice)s?|conseil"
)
_CHANGE_ROLE = re.compile(rf"\b(?:{_ROLE_ALT})\b", re.IGNORECASE)
# The roles that are people (or a team of them), for "New ..." / "Interim
# ...": "New Executive Offices", "New Board Lot Size" and "Interim
# Management's Discussion" are not. The same list answers whether a role is
# a person in a title: "Management's Discussion" and "Approved by Board" are
# not.
_PERSON_ROLE_ALT = (
    r"ceo|cfo|coo|cto|chief(?:\s+(?:executive|financial|operating|technical|geologist))?(?:\s+officer)?|"
    r"presidents?|vice[\s-]+presidents?|vps?|chair(?:man|woman|person)?|directors?|officers?|"
    r"corporate\s+secretary|general\s+manager|treasurer|board\s+members?|"
    r"(?:management|leadership|executive)\s+team|advisory\s+(?:board|committee|council)|"
    r"pr[ée]sidente?|vice-pr[ée]sidente?|chef\s+de\s+la\s+direction(?:\s+financi[èe]re)?|"
    r"chef\s+des\s+finances|chef\s+de\s+l['’]exploitation|directeur|directrice|administrat(?:eur|rice)s?"
)
_PERSON_ROLE = re.compile(rf"\b(?:{_PERSON_ROLE_ALT})\b", re.IGNORECASE)
# Unambiguous on their own: the role may come before ("President and CEO
# Retiring", "CFO Departs") or after ("Appoints Jane Doe as CFO"), within a
# few words. Stems, not a list of endings: é and s are word characters, so
# 'nommé\b' never matched 'nommés' nor 'démission\b' 'démissionne'. A
# re-appointment keeps whoever held the seat ("Re-Appointment of Auditors" is
# in every AGM release); not being re-elected is a departure.
_STRONG_ACTION = re.compile(
    r"\b(?:(?<!re-)appoint\w*|resign\w*|steps?\s+down|stepping\s+down|retir\w*|"
    r"not\s+(?:\w+\s+){0,2}re-?elect\w*|"
    r"succession|successor|succeed(?:s|ed|ing)?|depart(?:s|ed|ing|ure)|leav(?:es|ing)|"
    r"passing\s+of|passed\s+away|"
    r"nomm\w*|nominations?\s+(?:de|d['’]|au|aux|à)|d[ée]mission\w*|d[ée]c[èe]s)\b",
    re.IGNORECASE,
)
# Ordinary verbs that announce a change only when a role follows closely:
# "Names Jane Doe CFO", "Election of Two New Directors", "Joins Board". A
# re-election keeps whoever held the seat. "Elects to Accelerate Warrants" and
# "Has Elected to Pay Fees in Shares" decide: the verbs after "to" that are
# decisions, not a seat ("Elected to Serve as Chair", "Elected to Take Seat on
# Board").
_ELECT_DECISION = (r"accelerate|accelerates|accelerated|pay|pays|prepay|repay|extend|redeem|defer|convert|"
                   r"exercise|receive|settle|issue|waive|satisfy|forgo|cancel|terminate|amend|reduce|increase|"
                   r"continue|distribute|repurchase|purchase|buy|sell|apply|add|reprice|suspend|proceed|"
                   r"participate|raise|file|use|make|not|early")
_WEAK_ACTION = re.compile(
    r"\b(?:names?|named|(?<!re-)elect(?:s|ed)?(?!\w)(?!\s+to\s+(?:" + _ELECT_DECISION + r")\b)|"
    r"(?<!re-)election\b|welcomes?|hires?|promot(?:es|ed|ion)|joins?|joined)\b",
    re.IGNORECASE)
# A weak action does not reach past these: "Welcomes Shareholders to Site
# Visit with Management Team" is a visit.
_WEAK_STOP = re.compile(r",|\s(?:with|at)\s", re.IGNORECASE)
# ... and these only with the role as their object, at most three words on:
# "Strengthens Board", "Adds Seasoned Mining Executive", "Strengthens
# Technical Team". Not when a word between says the team is not the
# company's officers: "Expands Exploration Team", "Adds Drill Crew".
_NOT_PEOPLE_QUALIFIER = (r"exploration|drill(?:ing)?|field|geolog\w*|sales|marketing|site|projects?|land|"
                         r"sampling|crews?|programs?|operations?|production|construction|environmental|"
                         r"community|safety")
_OBJECT_ACTION = re.compile(
    r"\b(?:strengthens?|adds?|expands?|bolsters?)\s+"
    rf"(?:(?!(?:{_NOT_PEOPLE_QUALIFIER})\b)[\w'’&-]+\s+){{0,3}}"
    rf"(?:{_ROLE_ALT})\b",
    re.IGNORECASE,
)
# A role and a change noun side by side: "Board of Directors Changes", "COO
# Transition", "Change of Vice President", "Changes to its Board",
# "Management Update", "Transition of Aaron Schutt to CEO"; and an announced
# new person: "Announces New CEO", "Announces Interim CFO" (not "Jane Doe,
# Interim CEO of XYZ, Featured on ...", a podcast, nor "Interim Management's
# Discussion").
_CHANGE_PHRASE = re.compile(
    rf"\b(?:{_ROLE_ALT})(?:\s+of\s+directors)?\s+(?:changes?|transition|renewal|succession|appointments?)\b|"
    rf"\bchanges?\s+(?:of|in|to)\s+(?:(?:the|its|our|their)\s+)?(?:{_ROLE_ALT})\b|"
    r"\b(?:announc\w*|introduc\w*)\s+(?:(?:the|its|a|an|two|three)\s+)?"
    rf"(?:new|interim|incoming|acting)\s+(?:{_PERSON_ROLE_ALT})\b|"
    r"\b(?:management|leadership|board|executive)\s+(?:team\s+)?"
    r"(?:update|restructuring|reorgani[sz]ation)\b|"
    r"\btransition(?:s|ed|ing)?\s+(?:of\s+)?(?:[\w.'’-]+\s+){0,4}?(?:to|into)\s+(?:the\s+)?"
    rf"(?:(?:role|position|office)\s+of\s+)?(?:new\s+|interim\s+)?(?:{_PERSON_ROLE_ALT})\b",
    re.IGNORECASE,
)
# What is struck from a title before any other test, so that no action in it
# can fire on them:
# - "Retirement of Convertible Debentures Held by Directors" retires a
#   security, not a person.
# - "CEO Leaves for Site Visit", "Departs to Attend PDAC" is a trip. Only
#   these trip words and only "for" or "to attend": "Leaves for Summit
#   Royalties" and "Leaves to Attend to Family Matters" are departures.
_SECURITY_RETIREMENT = re.compile(
    r"\bretir\w*\s+(?:of\s+)?(?:[\w$%.,-]+\s+){0,3}?"
    r"(?:debentures?|notes?|debt|loans?|bonds?|shares?|warrants?|options?|facilit(?:y|ies)|units?|"
    r"royalt(?:y|ies)|streams?)\b",
    re.IGNORECASE,
)
_TRIP = re.compile(
    r"\b(?:leav(?:es|ing)|depart(?:s|ed|ing))\s+(?:for|to\s+attend)\s+(?:the\s+|a\s+|an\s+|its\s+)?"
    r"(?:[\w&'’-]+\s+){0,2}?"
    r"(?:site\s+visits?|pdac|roadshows?|conferences?|conventions?|expos?|(?:trade|mining)\s+shows?|tours?)\b",
    re.IGNORECASE,
)
# A role and an action do not reach across these: '; CEO Comments',
# ', says President', ' - Q3 Results'.
_CLAUSE = re.compile(r"\s*(?:[;:|•]|\s[-–—]\s|,\s*(?:says|said|comments|commented)\b)\s*", re.IGNORECASE)
# Every company's AGM release names an "Election of Directors" of the same
# board (and "Names of Director Nominees", "Welcomes ... to the AGM"); a weak
# action in an AGM title is a change only when it also names someone new ("Two
# New Directors"). The price: "Names Jane Doe CFO and Announces Voting
# Results" is missed. A special meeting is not an AGM.
_AGM = re.compile(
    r"\b(?:annual(?:\s+(?:and|&|general|special))*\s+(?:(?:share|stock)holders?['’]?\s+)?meeting|"
    r"general\s+meeting|agm|agsm|egm|voting\s+results)\b", re.IGNORECASE)
_NEW_PERSON = re.compile(rf"\b(?:new|additional)\s+(?:\w+\s+){{0,2}}?(?:{_PERSON_ROLE_ALT})\b", re.IGNORECASE)
# An appointment (or a resignation) whose object is a firm changes nobody:
# "Appointment of Auditors", "Appoints Red Cloud as Market Maker", "Resignation
# of Smythe LLP as Auditors". The firm must be the DIRECT object: it starts
# the words after the verb, up to seven words and no role among them. A
# resignation after a role ("CFO Resigns Following Auditor Change") and an
# appointment of anyone first ("Appointment of Chief Financial Officer and
# Change of Auditor") are not.
_FIRM_WORDS = r"(?:auditors?|accountants?|scrutineers?|transfer\s+agents?|registrars?|market\s+makers?)"
_FIRM_OBJECT = re.compile(
    r"^\s+(?:of\s+)?(?:(?:the|a|an|its|our|new|former|current)\s+)*"
    rf"(?:(?!(?:{_PERSON_ROLE_ALT})\b)[\w&.,'’-]+\s+){{0,7}}?{_FIRM_WORDS}\b",
    re.IGNORECASE,
)
# Where the object of an action ends: another action ("Appointment of
# Scrutineer and Election of Directors", "and Re-Election of Directors").
_ACTION_START = re.compile(r"(?:re-?)?(?:appoint|elect|resign|retir|nomm|nominat|welcom|promot|join|succe|"
                           r"depart|leav|hir(?:e|es|ed)\b|nam(?:e|es|ed)\b)", re.IGNORECASE)
# A role is NOT being filled when a preposition introduces it, alone or in a
# list ("Grants Stock Options to Officers, Directors and Consultants",
# "Held by Directors"). A role after "as", "new", "and", or none is.
_NOT_FILLED = re.compile(r"\b(?:to|by|for|with|from|among)\s+(?:(?:[\w'’-]+,?|and|&)\s+){0,3}$", re.IGNORECASE)
# ... except joining a body: "to the Board", "to its Advisory Committee".
_JOINS_BODY = re.compile(r"\b(?:to|onto)\s+(?:the\s+|its\s+|our\s+)?(?:advisory\s+)?(?:board|committee|council)\b",
                         re.IGNORECASE)


def _object_of(rest: str) -> str:
    """The words an action applies to, ending where another action starts:
    as far as _role_near reaches a role (ten words), plus two for a role
    that starts on the tenth ('Corporate Secretary')."""
    words = rest.split()[:12]
    for i, word in enumerate(words[1:], 1):
        if _ACTION_START.match(word.lstrip('(“"\'')):
            return ' '.join(words[:i])
    return ' '.join(words)


def _role_filled(words: str) -> bool:
    """A person's role is being filled in `words`."""
    if _JOINS_BODY.search(words):
        return True
    return any(not _NOT_FILLED.search(words[:r.start()]) for r in _PERSON_ROLE.finditer(words))


def _changes_nobody(clause: str, m) -> bool:
    action = m.group(0).lower()
    appoints = action.startswith(('appoint', 'nomm', 'nominat'))
    if not appoints and not action.startswith(('resign', 'retir')):
        return False
    # "CFO Resigns ...": the role before a resignation is who resigns.
    if not appoints and _PERSON_ROLE.search(' '.join(clause[:m.start()].split()[-8:])):
        return False
    rest = clause[m.end():]
    return bool(_FIRM_OBJECT.match(rest)) and not _role_filled(_object_of(rest))


# ASX "Change of Director's Interest Notice" (Appendix 3Y) is a director's
# share dealing, not a change of director: 5 of the 10 title-only matches over
# the 90 days to 2026-10-01. Never a change, whatever typed it.
_NOT_CHANGE = re.compile(r"director[’']?s?[’']?\s+interest|interest\s+notice|appendix\s+3[xyz]",
                         re.IGNORECASE)
# release_type 'management' is trusted only from these sources. The keyword
# fallback types "Appoints Market Maker", "Appoints Auditor" and every
# director's-interest notice as 'management'.
TRUSTED_TYPE_SOURCES = ('jev', 'manual')
# ... and not for someone engaged, retained or consulted, or a firm or person
# named a financial, legal, IR ... advisor, unless the title also names a
# person's role ('Engages Jane Doe as Interim CFO' is a hire; 'Engages Dino
# Ghoussias of Grade Resource Partners as Project Financing Advisor', which
# Jev typed 'management', is not): then the title test decides.
_OUTSIDE = re.compile(
    r"\b(?:engag(?:es|ed|ing)|retain(?:s|ed|ing)?)\b|\bconsult(?:ants?|ing|ancy)\b|"
    r"\b(?:financial|financing|legal|marketing|investor\s+relations|ir|communications?|m&a|"
    r"capital\s+markets?)\s+(?:advis[oe]rs?|counsel|consultants?)\b", re.IGNORECASE)
# A Postgres-side superset of every action is_management_news can match on,
# for pre-filtering (PostgreSQL reads \b as a backspace, so plain stems). Kept
# here, beside the action patterns; tests_management checks it covers them.
CHANGE_STEMS_SQL = (r'(appoint|resign|step|retir|succe|depart|leav|passing|passed|nomm|nomination|'
                    r'mission|d[ée]c[èe]s|name|elect|welcom|hire|promot|join|strengthen|add|expand|'
                    r'bolster|change|transition|renewal|new|interim|incoming|acting|update|restructur|'
                    r'reorgani)')


def _word_at(text: str, pos: int) -> int:
    return len(re.findall(r"\S+", text[:pos]))


def _role_near(clause: str, action_re, before: int, after: int) -> bool:
    """An action in `clause` with a role at most `before` words ahead of it
    or `after` words behind it, that does not change nobody."""
    roles = [_word_at(clause, m.start()) for m in _CHANGE_ROLE.finditer(clause)]
    if not roles:
        return False
    for m in action_re.finditer(clause):
        if _changes_nobody(clause, m):
            continue
        at = _word_at(clause, m.start())
        if any(-before <= r - at <= after for r in roles):
            return True
    return False


# A fixture file holds the titles every change to this matcher must keep:
# core/test_data/management_news_cases.json (see tests_management).
def is_management_news(title: str, release_type: str = '', release_type_source: str = '') -> bool:
    """A release announcing someone joining or leaving the team or board."""
    title = title or ''
    if _NOT_CHANGE.search(title):
        return False
    title = _TRIP.sub(' ', _SECURITY_RETIREMENT.sub(' ', title))
    if (release_type == 'management' and release_type_source in TRUSTED_TYPE_SOURCES
            and not (_OUTSIDE.search(title) and not _PERSON_ROLE.search(title))):
        return True
    strong = weak = False
    for clause in _CLAUSE.split(title):
        if _role_near(clause, _STRONG_ACTION, before=8, after=10) or _CHANGE_PHRASE.search(clause):
            strong = True
            break
        # A comma ends a weak action's reach too: "Names New Drill Target,
        # CEO to Present at ..." is not a change.
        for part in _WEAK_STOP.split(clause):
            if _role_near(part, _WEAK_ACTION, before=0, after=9) or _OBJECT_ACTION.search(part):
                weak = True
    if strong:
        return True
    return weak and (not _AGM.search(title) or bool(_NEW_PERSON.search(title)))


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------

def pipeline_config() -> Dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(getattr(settings, 'MANAGEMENT_PIPELINE', {}) or {})
    return cfg


def eligible_companies():
    """The companies the pipeline reads: the ones the profile shows (active,
    not deleted, approved), with a website."""
    from .models import Company
    return (Company.objects.filter(is_active=True, is_deleted=False, approval_status='approved')
            .exclude(website=''))


def due_states(now):
    """States the next run selects: companies watched after management news
    first, then earliest next_crawl_at. NULL next_crawl_at is due."""
    from .models import ManagementScrapeState
    return (
        ManagementScrapeState.objects
        .filter(Q(next_crawl_at__lte=now) | Q(next_crawl_at__isnull=True))
        .filter(enabled=True, company__in=eligible_companies())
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
            # Not after tomorrow: a release date parsed into the future would hold
            # the watch open and outrank every real later release.
            .filter(release_date__gte=since, release_date__lte=timezone.localdate(now) + timedelta(days=1),
                    company__in=eligible_companies())
            .filter(Q(release_type='management') | Q(title__iregex=CHANGE_STEMS_SQL))
            .only('id', 'company_id', 'title', 'release_type', 'release_type_source', 'release_date')
            .order_by('company_id', '-release_date', '-id'))
    newest = {}
    for release in rows:
        if release.company_id not in newest and is_management_news(
                release.title, release.release_type, release.release_type_source):
            newest[release.company_id] = release

    states = {s.company_id: s for s in ManagementScrapeState.objects
              .filter(company_id__in=newest).select_related('trigger_release')}
    triggered = []
    for company_id, release in newest.items():
        state = states.get(company_id)
        if state and not state.enabled:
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
        # save would overwrite whatever a read or an admin wrote since the
        # states were loaded, and one failure must not cost the rest.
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


def select_companies(now, limit: int, first_ids: Sequence[int] = ()) -> List:
    """`first_ids` (tonight's news triggers), then due states, then companies
    never checked; at most `limit`."""
    base = eligible_companies()
    ids = list(dict.fromkeys(first_ids))
    if len(ids) < limit:
        ids += [i for i in due_states(now).values_list('company_id', flat=True)[:limit] if i not in ids]
    if len(ids) < limit:
        ids += list(base.filter(management_scrape_state__isnull=True)
                    .exclude(id__in=ids).order_by('id').values_list('id', flat=True)[:limit - len(ids)])
    ids = ids[:limit]
    by_id = {c.id: c for c in base.filter(id__in=ids)}
    return [by_id[i] for i in ids if i in by_id]


def plan_run(now, cfg: Optional[Dict] = None, dry_run: bool = False):
    """The nightly run's plan: the news sweep (recorded unless dry_run), then
    the companies to read, news triggers first. One definition for the task
    and for `scrape_management --due`."""
    cfg = cfg or pipeline_config()
    triggered = []
    try:
        triggered = sweep_management_news(now, cfg, dry_run=dry_run)
    except Exception:
        # The monthly schedule still runs without the news trigger.
        logger.exception("[MGMT] Management-news sweep failed")
    companies = select_companies(now, cfg['MAX_COMPANIES_PER_RUN'],
                                 first_ids=[t['company_id'] for t in triggered])
    return triggered, companies


# ---------------------------------------------------------------------------
# One company
# ---------------------------------------------------------------------------

# The ManagementScrapeState columns a read writes. Never `enabled`,
# team_url_override or notes (the admin's), nor trigger_release (the sweep's).
READ_FIELDS = ['status', 'last_result', 'last_crawl_at', 'consecutive_failures', 'next_crawl_at',
               'team_urls', 'team_urls_website', 'content_hash', 'content_outcome', 'pending_change',
               'people_found', 'last_extracted_at', 'model', 'input_tokens', 'output_tokens',
               'watch_until', 'read_without_bios', 'updated_at']
# The message of a failure the same page text would repeat.
REPEATABLE_PREFIX = 'extraction (repeatable): '


def read_now_mark(now=None):
    """next_crawl_at for 'read on the next run' (the admin action): a century
    back, so due_states takes it before every company merely overdue, and the
    time of the press, so two presses differ and refresh_company's finish()
    sees one made while a read was in flight (NULL could not: a read that
    loaded NULL saw no change)."""
    return (now or timezone.now()) - timedelta(days=36525)


def _watched(state, at) -> bool:
    return bool(state.watch_until and state.watch_until > at)


def night_after(base, days: float):
    """Midnight Eastern of the day `days` after `base`: due for every run
    that night, whatever time `base` was (a late-starting run, an onboarding
    read at 3 PM), and the same night of the calendar across a DST change."""
    local = timezone.localtime(base)
    return timezone.make_aware(datetime.combine((local + timedelta(days=days)).date(), dtime.min))


def _next_visit(base, cfg, state, days: float):
    """`days` after `base`, but no later than the watch recheck while the
    company is watched after management news."""
    if _watched(state, base):
        days = min(days, cfg['WATCH_RECHECK_DAYS'])
    elif state.watch_until:
        state.watch_until = None
    return night_after(base, days)


def _next_ok(base, cfg, state):
    return _next_visit(base, cfg, state, cfg['RECHECK_DAYS'] + random.uniform(0, cfg['RECHECK_JITTER_DAYS']))


def _next_failure(base, cfg, state, failures: int):
    backoff = cfg['FAILURE_BACKOFF_DAYS']
    return _next_visit(base, cfg, state, backoff[min(max(failures, 1), len(backoff)) - 1])


def _parse_time(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def pending_map(pending: Optional[Dict], now) -> Dict[str, Dict[str, datetime]]:
    """pending_change as {'add': {name key: first seen}, 'remove': {...}}: each
    name carries the time a read first saw it change. Until 2026-10-02 the
    lists shared one 'since', or had none (taken as old enough to confirm)."""
    pending = pending or {}
    old = now - MIN_CONFIRM_GAP
    shared = _parse_time(pending.get('since')) or old
    out = {'add': {}, 'remove': {}}
    for side in out:
        value = pending.get(side) or {}
        if isinstance(value, dict):
            out[side] = {key: _parse_time(seen) or old for key, seen in value.items()}
        else:
            out[side] = {key: shared for key in value}
    return out


def confirmable(pmap: Dict, now) -> Dict[str, set]:
    """The pending names a read now may confirm: first seen at least
    MIN_CONFIRM_GAP ago. A read sooner (an overlapping run, a re-onboard, the
    command) is the same look as the one that saw them."""
    return {side: {key for key, seen in names.items() if now - seen >= MIN_CONFIRM_GAP}
            for side, names in pmap.items()}


def stored_pending(pmap: Dict, unconfirmed: Dict, now) -> Dict:
    """pending_change after a read that looked at the team (a team read, or
    a night that found no team): each name it saw change and did not apply,
    with the time it was first seen (kept when it was already pending). A
    pending name this read did not see change again drops out, whatever the
    reason (back on the page, its page not loaded, no team page found): the
    safe direction, as nobody is shown or retired on one sighting. A read
    that looked at nothing (unreachable, 'partial', a failed or deferred
    call) leaves pending_change as it was."""
    return {side: {key: (pmap[side].get(key) or now).isoformat() for key in sorted(unconfirmed.get(side) or [])}
            for side in ('add', 'remove')}


class CacheLock:
    """A lock in the cache that only its holder extends or releases. On
    Redis it is django-redis's lock (redis-py's Lock: token compare-and-set
    in Lua, so an expiry between a check and a write cannot hand one holder's
    lock to another); on a cache without one (the tests' local memory) a
    token compared before each write, which is atomic enough in one process."""

    def __init__(self, name: str, ttl_s: int, owner: str = ''):
        import uuid
        self.name = name
        self.ttl_s = ttl_s
        self.token = f'{owner}:{uuid.uuid4().hex}'
        make = getattr(cache, 'lock', None)
        self._lock = make(name, timeout=ttl_s, thread_local=False) if make else None

    def acquire(self) -> bool:
        if self._lock is not None:
            return bool(self._lock.acquire(blocking=False))
        return cache.add(self.name, self.token, self.ttl_s)

    def renew(self) -> bool:
        """Back to a full ttl_s; False when the lock is no longer ours."""
        if self._lock is not None:
            try:
                return bool(self._lock.reacquire())
            except Exception:  # redis.exceptions.LockError: expired or taken
                return False
        if cache.get(self.name) != self.token:
            return False
        cache.set(self.name, self.token, self.ttl_s)
        return True

    def release(self):
        if self._lock is not None:
            try:
                self._lock.release()
            except Exception:  # not ours any more: nothing to release
                pass
            return
        if cache.get(self.name) == self.token:
            cache.delete(self.name)


class RunLock(CacheLock):
    """mgmt-run-lock: one management run at a time, the nightly task or a
    bulk `scrape_management --apply`, which would otherwise read the same due
    companies together. The holder renews it before each company, so a run of
    any length keeps it; a run that finds it gone stops."""

    TTL_S = READ_LOCK_S      # renewed once per company: the longest read is its bound too

    def __init__(self, owner: str):
        super().__init__(RUN_LOCK, self.TTL_S, owner)


def _release_urls(company) -> List[str]:
    from .models import CompanyNews, NewsRelease
    urls = list(NewsRelease.objects.filter(company=company).exclude(url='').values_list('url', flat=True))
    urls += list(CompanyNews.objects.filter(company=company).exclude(source_url='')
                 .values_list('source_url', flat=True))
    return urls


def _keys_of(page) -> set:
    from mcp_servers.management_scraper import page_key
    return set(page.keys) or {page_key(page.url)}


def _repoint_sources(company, pages) -> None:
    """People read from a page served now from another URL (a redirect,
    http to https, a moved path) are from that page still: their source_url
    becomes the URL it is served at. Left on the old one, the next read's
    pages_read lacks it, and a person who left is never found gone (nor one
    past the page's cut found still listed) until the 75-day rule."""
    from mcp_servers.management_scraper import page_key

    from .models import CompanyPerson

    moved = {}
    for p in pages:
        for key in _keys_of(p) - {page_key(p.url)}:
            moved[key] = p.url
    if not moved:
        return
    by_target: Dict[str, List[int]] = {}
    for pk, url in CompanyPerson.objects.filter(company=company, last_seen_at__isnull=False).values_list(
            'id', 'source_url'):
        target = moved.get(page_key(url))
        if target:
            by_target.setdefault(target[:1000], []).append(pk)
    for target, ids in by_target.items():
        CompanyPerson.objects.filter(pk__in=ids).update(source_url=target)


def refresh_company(company, force: bool = False, dry_run: bool = False, preview: bool = False,
                    cfg: Optional[Dict] = None, schedule_from=None, crawler=None,
                    deadline: Optional[float] = None) -> Dict:
    """
    Read one company's team pages and update its people.

    force: call Claude even when the page text is unchanged, and take a read
    whose known page did not load at once.
    dry_run: crawl and estimate the Claude call; no call, nothing written.
    preview: crawl and call Claude (billed); nothing written.
    schedule_from: the nightly run's start, which next visits count from.
    crawler: a management_scraper.SharedCrawler (the nightly run's browser).
    deadline: a time.monotonic() after which no page load or Claude call
    starts; the company is then left as it was, still due ('deferred').

    A read that raises is recorded like any failure (status 'failed', the
    failure backoff), whoever ran it. Returns a result dict: outcome, people
    (as cleaned), dropped, pages, usage, save stats.
    """
    from mcp_servers.management_scraper import content_hash, gather_team_pages, release_keys

    from .management_extraction import (
        EXTRACTION_VERSION, STALE_DAYS, ManagementExtractionError, apply_people, names_text,
        call_claude, clean_people, estimate_cost_usd, estimate_usage, mark_seen,
    )
    from .models import CompanyPerson, ManagementScrapeState

    cfg = cfg or pipeline_config()
    writes = not (dry_run or preview)
    now = timezone.now()
    base = schedule_from or now
    out = {'company_id': company.id, 'company': company.name, 'outcome': '', 'result': '', 'pages': [],
           'people': [], 'dropped': [], 'usage': None, 'cost_usd': 0.0, 'save': None}

    read_lock = CacheLock(f'mgmt-read-lock:{company.id}', READ_LOCK_S, 'read')
    if writes and not read_lock.acquire():
        out.update(outcome='busy', result='another read of this company is running')
        return out
    # Loaded under the lock: a read that held it just before has saved.
    try:
        if writes:
            state, _ = ManagementScrapeState.objects.get_or_create(company=company)
        else:
            state = (ManagementScrapeState.objects.filter(company=company).first()
                     or ManagementScrapeState(company=company))
    except Exception:
        if writes:
            read_lock.release()
        raise
    if not state.enabled:
        if writes:
            read_lock.release()
        out.update(outcome='disabled', result='switched off in admin; not read')
        return out
    loaded_trigger = state.trigger_release_id
    loaded_next = state.next_crawl_at
    # What a read that raises puts back before recording its failure: the
    # state as loaded, not whatever this read had changed in memory.
    loaded_fields = {name: copy.deepcopy(getattr(state, name)) for name in READ_FIELDS}

    def finish(status: str, result: str, next_at, failed: bool = False):
        out['outcome'] = status
        out['result'] = result
        if not writes:
            return out
        state.status = status
        state.last_result = result[:300]
        state.last_crawl_at = now
        state.consecutive_failures = (state.consecutive_failures + 1) if failed else 0
        state.next_crawl_at = (_next_failure(base, cfg, state, state.consecutive_failures)
                               if failed else next_at)
        with transaction.atomic():
            current = ManagementScrapeState.objects.select_for_update().filter(pk=state.pk).first()
            if current:
                if current.trigger_release_id != loaded_trigger:
                    # The news sweep ran during this read: its watch stands.
                    state.watch_until = current.watch_until
                if current.next_crawl_at != loaded_next and (
                        current.next_crawl_at is None or state.next_crawl_at is None
                        or current.next_crawl_at < state.next_crawl_at):
                    # Brought due during this read (the sweep, or an admin's
                    # 'Read on the next run'): that stands.
                    state.next_crawl_at = current.next_crawl_at
            state.save(update_fields=READ_FIELDS)
        return out

    def deferred(why: str):
        out.update(outcome='deferred', result=why)
        return out

    try:
        override = state.team_url_override
        # The override replaces last time's pages, and a changed website
        # makes them another site's: discovery starts afresh.
        moved = (state.team_urls_website or '') != (company.website or '')
        known = [] if override or moved else list(state.team_urls or [])
        exclude = release_keys(_release_urls(company), company.website)
        if crawler is not None:
            crawl = crawler.gather(company.website, override, known, exclude=exclude, deadline=deadline)
        else:
            crawl = asyncio.run(gather_team_pages(company.website, override, known,
                                                  exclude=exclude, deadline=deadline))
        out['pages'] = [{'url': p.url, 'chars': len(p.text), 'roles': p.role_hits} for p in crawl.pages]
        if crawl.refused:
            logger.info(f"[MGMT] {company.name}: release page(s) dropped from the team pages: "
                        f"{', '.join(crawl.refused)}")
        if crawl.out_of_time:
            return deferred('out of time before the read finished; due on the next run')
        if not crawl.reached_site:
            return finish('unreachable', f'website did not load ({crawl.pages_fetched} attempts)',
                          None, failed=True)
        if crawl.failed and not force and state.status != 'partial':
            # A known team page (or the override) did not load, or no longer
            # reads as one. Once is a bad night more often than a change,
            # also when none of them loaded: look again tomorrow before taking
            # what did load (or nothing) as the team.
            return finish('partial', 'did not load: ' + ', '.join(crawl.failed),
                          _next_visit(base, cfg, state, cfg['PARTIAL_RECHECK_DAYS']))

        pmap = pending_map(state.pending_change, now)
        to_confirm = confirmable(pmap, now)
        has_change = bool(pmap['add'] or pmap['remove'])

        def without_team(status: str, result: str, days: float):
            """A night that loaded the site but read no team from it (no team
            page, or pages naming nobody). Nobody listed can be checked, so
            nobody is retired for missing from a page; but people unseen for
            STALE_DAYS, and people read from a release dropped from the team
            pages, are gone by the two-read rule, as on any read. The rest of
            a pending change drops out: this read did not see it again."""
            if writes:
                saved = apply_people(company, [], now, pages_read=crawl.refused_keys, pending=to_confirm)
                state.pending_change = stored_pending(pmap, saved['pending'], now)
                state.people_found = CompanyPerson.displayed(company.id).count()
                if saved['retired'] or saved['held']:
                    result += (f"; unseen {STALE_DAYS} days or read from a dropped release page: "
                               f"{saved['retired']} left, {len(saved['pending']['remove'])} to confirm")
                if saved['held']:
                    return finish('held', result, _next_visit(base, cfg, state, cfg['CONFIRM_RECHECK_DAYS']))
            return finish(status, result, _next_visit(base, cfg, state, days))

        if not crawl.pages:
            return without_team('no_page', f'no team page in {crawl.pages_fetched} page(s)',
                                cfg['NO_PAGE_RECHECK_DAYS'])

        if writes:
            _repoint_sources(company, crawl.pages + crawl.overflow)
        pages_read = set().union(*(_keys_of(p) for p in crawl.pages))
        # Team pages that loaded but did not fit the size budget: their text,
        # to tell who is still listed on them.
        listed = {key: names_text(f'{p.text}\n{p.cut_text}') for p in crawl.overflow for key in _keys_of(p)}
        team_urls = [p.url for p in crawl.pages + crawl.overflow]
        digest = content_hash(crawl.pages, salt=EXTRACTION_VERSION)
        # What Claude answered for exactly this text last time, if anything;
        # a read that failed to load in between does not erase it.
        settled = state.content_outcome if not force and digest == state.content_hash else ''
        # A pending change gets its confirming call once some of it is old
        # enough; the same text, sooner, would only see it again.
        confirming = bool(to_confirm['add'] or to_confirm['remove'])
        if settled == 'ok' and not confirming:
            retired = 0
            if writes:
                # Not those whose leaving is pending: the answer for this
                # text lacked them.
                retired = mark_seen(company, pages_read, now, listed=listed,
                                    not_seen=set(pmap['remove']))['retired']
                state.team_urls = team_urls
                state.team_urls_website = company.website
                state.people_found = CompanyPerson.displayed(company.id).count()
            gone = f', {retired} unseen for {STALE_DAYS} days retired' if retired else ''
            if has_change:
                first = min(list(pmap['add'].values()) + list(pmap['remove'].values()))
                return finish('held', f'unchanged; {state.people_found} people{gone}; the change first seen '
                                      f'{first:%Y-%m-%d %H:%M} UTC awaits its confirming read',
                              _next_visit(base, cfg, state, cfg['CONFIRM_RECHECK_DAYS']))
            return finish('ok', f'unchanged; {state.people_found} people{gone}', _next_ok(base, cfg, state))
        if settled == 'no_people':
            return without_team('no_people', 'unchanged; nobody read', cfg['NO_PAGE_RECHECK_DAYS'])
        if settled == 'repeatable':
            return finish('failed', f'{REPEATABLE_PREFIX}the page text that failed last time',
                          None, failed=True)

        # Called only to confirm a pending change on text already answered
        # 'ok': whatever this call gets, that answer stands for this text.
        confirming_only = settled == 'ok'

        def confirm_failed(why: str):
            """A confirming call the text itself defeated: it was cut off,
            declined or unreadable (deterministic), or it named nobody. The
            answer for this text stands; the change is tried once more on the
            failure backoff, then dropped (the same text would only fail
            again, a billed call per visit), and the cards are confirmed as
            they are. An API error, a rate limit, a stall or a bad key is not
            the text's: it backs off like any failure and the change waits."""
            attempts = int((state.pending_change or {}).get('failed_confirms') or 0) + 1
            if attempts < CONFIRM_ATTEMPTS:
                state.pending_change = dict(state.pending_change or {}, failed_confirms=attempts)
                return finish('failed', f'confirming read: {why}', None, failed=True)
            if writes:
                mark_seen(company, pages_read, now, listed=listed)
                state.pending_change = {}
                state.people_found = CompanyPerson.displayed(company.id).count()
            return finish('ok', f'unchanged; the change could not be confirmed ({why}) in {attempts} '
                                f'tries, so it is dropped', _next_ok(base, cfg, state))
        if dry_run:
            usage = estimate_usage(crawl.pages)
            out['usage'] = usage
            out['cost_usd'] = estimate_cost_usd(usage['model'], usage['input_tokens'], usage['output_tokens'])
            return finish('estimate', f"~${out['cost_usd']:.3f} to read {len(crawl.pages)} page(s)", None)
        if deadline is not None and time.monotonic() > deadline:
            return deferred('out of time before the Claude call; due on the next run')

        try:
            # Every attempt must end before the task's soft limit, or its
            # billed answer is lost to the limit.
            raw, usage = call_claude(company.name, company.website, crawl.pages,
                                     deadline=(deadline + WORK_STOP_MARGIN_S - CALL_END_MARGIN_S
                                               if deadline is not None else None),
                                     brief=state.read_without_bios)
        except ManagementExtractionError as exc:
            if exc.cut_off:
                # The full answer was cut off before this failure: the team
                # is too large for bios, and the next visit need not buy the
                # same cut-off again.
                state.read_without_bios = True
            if exc.usage:
                # Billed even when out of time: a cut-off answer, before the
                # brief one could be asked.
                out['usage'] = exc.usage
                out['cost_usd'] = estimate_cost_usd(exc.usage['model'], exc.usage['input_tokens'],
                                                    exc.usage['output_tokens'])
                state.input_tokens = exc.usage['input_tokens']
                state.output_tokens = exc.usage['output_tokens']
            if exc.out_of_time:
                if exc.cut_off and writes:
                    # A deferral saves nothing, but what it learned is not
                    # lost with it: the cut-off was billed (~$0.22), and
                    # tomorrow's read need not buy it again.
                    ManagementScrapeState.objects.filter(pk=state.pk).update(read_without_bios=True)
                return deferred(f'{exc}; due on the next run')
            if confirming_only and exc.deterministic:
                return confirm_failed(str(exc))
            if exc.deterministic:
                state.content_hash = digest
                state.content_outcome = 'repeatable'
                return finish('failed', f'{REPEATABLE_PREFIX}{exc}', None, failed=True)
            return finish('failed', f'extraction: {exc}', None, failed=True)
        out['usage'] = usage
        out['cost_usd'] = estimate_cost_usd(usage['model'], usage['input_tokens'], usage['output_tokens'])
        people, dropped = clean_people(raw, crawl.pages)
        out['people'], out['dropped'] = people, dropped
        if dropped:
            logger.info(f"[MGMT] {company.name}: dropped {len(dropped)}: {'; '.join(dropped[:8])}")

        # A team read without bios. After a cut-off the same team would be
        # cut off again: next time, no doomed full call first. After a
        # timeout nothing is known about its size.
        brief = bool(usage.get('brief'))
        timed_out = usage.get('brief_reason') == 'timeout'
        if usage.get('brief_reason') == 'max_tokens':
            state.read_without_bios = True
        state.model = usage['model'][:60]
        state.input_tokens = usage['input_tokens']
        state.output_tokens = usage['output_tokens']
        state.last_extracted_at = now
        state.team_urls = team_urls
        state.team_urls_website = company.website
        state.content_hash = digest

        shown = CompanyPerson.displayed(company.id).count()
        if not people and confirming_only:
            # The same text named a team before: a one-off empty answer, not
            # an empty page.
            return confirm_failed('it named nobody')
        if not people:
            # Nobody is retired for missing from a read that names nobody.
            # Look again soon once; after that, monthly (and free while the
            # text is the same).
            state.content_outcome = 'no_people'
            if timed_out:
                state.content_hash = state.content_outcome = ''
            soon = shown and state.status != 'no_people'
            days = cfg['CONFIRM_RECHECK_DAYS'] if soon else cfg['NO_PAGE_RECHECK_DAYS']
            kept = f'; {shown} kept' if shown else ''
            return without_team('no_people', f'nobody read from {len(crawl.pages)} page(s){kept}', days)

        if preview:
            out['save'] = {'pending_before': state.pending_change}
            return finish('ok', f'{len(people)} people (preview)', None)

        # Text Claude was not sent: past a page's cut, or a whole page over
        # the size budget. Someone named there is still listed.
        beyond_cut = dict(listed)
        for p in crawl.pages:
            if p.cut_text:
                for key in _keys_of(p):
                    beyond_cut[key] = names_text(p.cut_text)
        # A release dropped from the team pages counts as read for who is
        # gone (nobody is listed there any more), never for who is seen.
        # A team read without bios keeps the bios on record.
        saved = apply_people(company, people, now, pending=to_confirm, beyond_cut=beyond_cut,
                             pages_read=pages_read | set(listed) | crawl.refused_keys, keep_bios=brief)
        out['save'] = saved
        state.content_outcome = 'ok'
        # Read without bios, but not known to need it (a timeout, or a team
        # of fewer than BRIEF_RECHECK_PEOPLE): not memoised, so the next visit
        # (in CONFIRM_RECHECK_DAYS) asks for the bios. A confirming read keeps
        # its memo: the answer it confirms has them.
        small = len(people) < BRIEF_RECHECK_PEOPLE
        again = (brief and not confirming_only
                 and (timed_out or (small and usage.get('brief_reason') != 'max_tokens')))
        if brief and small and usage.get('brief_reason') != 'max_tokens':
            state.read_without_bios = False
        if again:
            state.content_hash = state.content_outcome = ''
        state.pending_change = stored_pending(pmap, saved['pending'], now)
        state.people_found = CompanyPerson.displayed(company.id).count()
        if state.watch_until and not saved['first_read'] and (saved['created'] or saved['retired']):
            # Someone joined or left against a team already on record: the
            # change the news announced has reached the page. A first read
            # proves nothing (everyone is new), so the watch runs on.
            state.watch_until = None
        done = f"{len(people)} people ({saved['created']} new, {saved['retired']} left)"
        if brief:
            done += (', read without bios (the full answer timed out)' if timed_out
                     else ', read without bios (too many people for one answer)')
        if saved['held']:
            change = saved['pending']
            return finish('held', f"{done}; to confirm on the next read: {len(change['add'])} joining, "
                                  f"{len(change['remove'])} leaving",
                          _next_visit(base, cfg, state, cfg['CONFIRM_RECHECK_DAYS']))
        if again:
            return finish('ok', done, _next_visit(base, cfg, state, cfg['CONFIRM_RECHECK_DAYS']))
        return finish('ok', done, _next_ok(base, cfg, state))
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        if not writes:
            raise
        logger.exception(f"[MGMT] {company.name}: read failed: {e}")
        # Back to the state as loaded (no database read: the database may be
        # what failed): this read's memo, pending change and failure count
        # were not saved. A known page still waiting stays 'partial'.
        for name, value in loaded_fields.items():
            setattr(state, name, copy.deepcopy(value))
        return finish('partial' if state.status == 'partial' else 'failed',
                      f'error: {str(e)[:250]}', None, failed=True)
    finally:
        if writes:
            read_lock.release()


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

@shared_task(bind=True, time_limit=5400, soft_time_limit=RUN_SOFT_LIMIT_S, on_failure=log_task_failure)
def refresh_management_task(self):
    """Nightly: read the team pages of the companies due a check."""
    cfg = pipeline_config()
    if not cfg['ENABLED']:
        logger.info("[MGMT] Disabled by MANAGEMENT_PIPELINE['ENABLED']; nothing to do")
        return {'status': 'disabled'}
    run_lock = RunLock('nightly')
    if not run_lock.acquire():
        logger.warning("[MGMT] Another management run is in progress; nothing to do")
        return {'status': 'already running'}
    try:
        return _run_due(cfg, run_lock)
    finally:
        run_lock.release()


def _run_due(cfg, run_lock: RunLock) -> Dict:
    from mcp_servers.management_scraper import SharedCrawler

    from .resource_guard import RunMeter, wait_for_headroom

    started = time.monotonic()
    deadline = started + RUN_SOFT_LIMIT_S - WORK_STOP_MARGIN_S
    now = timezone.now()
    triggered, companies = plan_run(now, cfg)
    meter = RunMeter()
    stats = {'selected': len(companies), 'ok': 0, 'unchanged': 0, 'held': 0, 'partial': 0, 'no_page': 0,
             'no_people': 0, 'unreachable': 0, 'failed': 0, 'busy': 0, 'deferred': 0, 'errors': 0,
             'people': 0, 'claude_calls': 0, 'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0.0,
             'stopped_for_resources': False, 'stopped_for_time': False, 'stopped_for_lock': False,
             'news_triggered': len(triggered)}
    logger.info(f"[MGMT] {len(companies)} company site(s) to read")

    crawler = SharedCrawler() if companies else None
    try:
        for position, company in enumerate(companies):
            if time.monotonic() - started > RUN_SOFT_LIMIT_S - RUN_STOP_MARGIN_S:
                stats['stopped_for_time'] = True
                logger.warning(f"[MGMT] Out of time; {len(companies) - position} company(ies) stay due")
                break
            if not run_lock.renew():
                stats['stopped_for_lock'] = True
                logger.warning("[MGMT] Lost the run lock to another run; stopping")
                break
            ok, waited, snap = wait_for_headroom()
            meter.observe(snap, waited)
            if not ok:
                stats['stopped_for_resources'] = True
                logger.warning(f"[MGMT] Stopping for resource pressure; {len(companies) - position} "
                               f"company(ies) stay due for the next run")
                break
            try:
                result = refresh_company(company, cfg=cfg, schedule_from=now, crawler=crawler,
                                         deadline=deadline)
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:
                # refresh_company records its own failures; this is one it
                # could not record (the database itself, say).
                stats['errors'] += 1
                logger.exception(f"[MGMT] {company.name} failed: {e}")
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
    finally:
        if crawler is not None:
            crawler.close()

    stats['resources'] = meter.as_dict()
    logger.info(f"[MGMT] Complete: {stats}")
    return stats


ONE_COMPANY_SOFT_LIMIT_S = 840


@shared_task(bind=True, time_limit=900, soft_time_limit=ONE_COMPANY_SOFT_LIMIT_S, on_failure=log_task_failure)
def scrape_company_management_task(self, company_id: int):
    """One company, now: queued by onboarding. A company already read with
    the same page text costs no Claude call."""
    if not pipeline_config()['ENABLED']:
        return {'status': 'skipped', 'reason': "MANAGEMENT_PIPELINE['ENABLED'] is off"}
    # Eligible only: an onboarding queued for a company deactivated, deleted
    # or still pending approval must not be crawled.
    company = eligible_companies().filter(pk=company_id).first()
    if not company:
        return {'status': 'skipped', 'reason': 'not an eligible company'}
    deadline = time.monotonic() + ONE_COMPANY_SOFT_LIMIT_S - WORK_STOP_MARGIN_S
    result = refresh_company(company, deadline=deadline)
    logger.info(f"[MGMT] {company.name}: {result['outcome']}: {result.get('result', '')}")
    return {k: result.get(k) for k in ('company_id', 'outcome', 'result', 'cost_usd')}

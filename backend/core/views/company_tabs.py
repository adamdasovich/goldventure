"""
Company profile tabs: Management and Financial Statements.

  company_management             GET /api/companies/<id>/management/
                                 The people core/tasks_management.py read
                                 off the company's website, grouped
                                 management / board / technical / advisor,
                                 and the company's recent management news.
  company_financial_statements   GET /api/companies/<id>/financial-statements/
                                 The filings the financial pipeline
                                 catalogued, newest period first, plus cash
                                 and working capital from the latest
                                 balance sheet it could read.

Prospector features, free for every signed-in user while BETA_FREE_ACCESS
is on (resolve_effective_tier short-circuits for authenticated users only;
anonymous visitors still get the teaser). Below Prospector:
  - Management keeps everyone's name, title and group, and the first
    FREE_PREVIEW_COUNT people in full;
  - Financial Statements keeps every filing (they are the company's own
    public PDFs, and /api/financial-documents/ lists them anyway) and nulls
    the balance-sheet figures, which are the platform's work.
"""

import logging
import re

from django.core.cache import cache
from django.db.models import F, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.entitlements import FREE_PREVIEW_COUNT, meets_tier
from core.models import Company, CompanyPerson, FinancialDocument, ManagementScrapeState

logger = logging.getLogger(__name__)

# Management first, then the board, as every team page orders them.
GROUP_ORDER = {'management': 0, 'board': 1, 'technical': 2, 'advisor': 3}
LOCKED_PERSON_FIELDS = ('credentials', 'biography', 'photo_url', 'linkedin_url')
FIGURE_FIELDS = ('cash', 'working_capital', 'total_current_assets', 'total_current_liabilities')


def _company_or_404(request, company_id):
    """The same companies the profile endpoint serves (CompanyViewSet):
    active, not deleted, and approved unless the caller is a superuser."""
    qs = Company.objects.filter(pk=company_id, is_active=True, is_deleted=False)
    if not (request.user and request.user.is_superuser):
        qs = qs.filter(approval_status='approved')
    company = qs.only('id', 'name', 'website').first()
    if not company:
        return None, Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
    return company, None


@api_view(['GET'])
@permission_classes([AllowAny])
def company_management(request, company_id):
    from core.management_extraction import group_of

    company, missing = _company_or_404(request, company_id)
    if missing:
        return missing

    rows = list(CompanyPerson.displayed(company.id).order_by('display_order', 'full_name'))
    people = [{
        'id': p.id,
        'name': p.full_name,
        'title': p.title,
        'credentials': p.credentials,
        'group': group_of(p),
        'is_director': p.is_director,
        'biography': p.biography,
        'photo_url': p.photo_url,
        'linkedin_url': p.linkedin_url,
        'is_locked': False,
    } for p in rows]
    people.sort(key=lambda p: GROUP_ORDER.get(p['group'], 9))

    locked = not meets_tier(request.user)
    if locked:
        for person in people[FREE_PREVIEW_COUNT:]:
            for field in LOCKED_PERSON_FIELDS:
                person[field] = None
            person['is_locked'] = True

    state = (ManagementScrapeState.objects.filter(company_id=company.id)
             .values('status', 'enabled', 'pending_change', 'last_extracted_at', 'watch_until',
                     'last_crawl_at').first()) or {}
    # When the cards were last confirmed against the site: the newest
    # last_seen_at among them (a read that failed confirms nothing). Reads
    # stamp locked rows too, and a row an admin adds or shows is dated like
    # the company's other cards. None until a read has answered at all: then
    # every card is an admin's, and nothing has been confirmed. Its Eastern
    # date is sent too, to compare with release dates (Eastern dates).
    checked = (max((p.last_seen_at for p in rows), default=None)
               if state.get('last_extracted_at') else None)
    # A read saw someone possibly join or leave, and the recheck that would
    # confirm it is due within days (status 'held'). Not after any other
    # outcome: a failed or empty recheck can put the next look weeks out.
    pending = state.get('pending_change') or {}
    change_pending = bool(state.get('enabled') and state.get('status') == 'held'
                          and (pending.get('add') or pending.get('remove')))
    return Response({
        'company': {'name': company.name, 'website': company.website},
        'people': people,
        'last_checked': checked,
        'last_checked_date': timezone.localdate(checked) if checked else None,
        'change_pending': change_pending,
        # Whether the site is still checked (off in admin: never again).
        'checks_enabled': bool(state.get('enabled', True)),
        # The news watch is running: the page is re-read every two days.
        'news_watch': bool(state.get('enabled') and state.get('watch_until')
                           and state['watch_until'] > timezone.now()),
        # What the last read found, for a tab with nobody on it: 'no_page',
        # 'no_people', 'failed' ... None before any read has run.
        'last_read_outcome': state['status'] if state.get('last_crawl_at') else None,
        'last_read_date': timezone.localdate(state['last_crawl_at']) if state.get('last_crawl_at') else None,
        'source_urls': _source_urls(rows),
        # Public news, so outside the gate.
        'recent_changes': _recent_management_news(company.id),
        'is_locked': locked,
        'locked_count': max(0, len(people) - FREE_PREVIEW_COUNT) if locked else 0,
    })


def _source_urls(rows):
    """The pages the displayed people were read from, in display order."""
    seen = []
    for p in rows:
        if p.source_url and p.source_url not in seen:
            seen.append(p.source_url)
    return seen


RECENT_CHANGES_DAYS = 180
RECENT_CHANGES_LIMIT = 3
RECENT_CHANGES_CACHE_S = 60 * 60


def _recent_management_news(company_id):
    """
    The company's latest releases announcing a management or board change
    (is_management_news, the nightly news trigger's test), newest first.
    Bilingual issuers publish the French and English release together; the
    French copy is dropped when an English one is within a day. Cached an
    hour per company and newest release, so a new release shows at once and
    a reclassified one within the hour.
    """
    from datetime import timedelta

    from core.models import NewsRelease
    from core.reports.scoring import looks_french
    from core.release_type_decisions import management_change_threshold
    from core.tasks_management import CHANGE_STEMS_SQL, is_management_news

    newest_id = (NewsRelease.objects.filter(company_id=company_id)
                 .order_by('-id').values_list('id', flat=True).first())
    if newest_id is None:
        return []
    key = f'company-management-news:{company_id}:{newest_id}'
    cached = cache.get(key)
    if cached is not None:
        return cached

    today = timezone.localdate()
    since = today - timedelta(days=RECENT_CHANGES_DAYS)
    # Not after tomorrow: a release date parsed into the future is not news.
    rows = (NewsRelease.objects.filter(company_id=company_id, release_date__gte=since,
                                       release_date__lte=today + timedelta(days=1))
            # Exactly the rows is_management_news can say yes to, so the cap
            # below holds matches, not every answered release.
            .filter(Q(release_type='management') | Q(jev_management_change__gte=management_change_threshold())
                    | Q(title__iregex=CHANGE_STEMS_SQL))
            .only('id', 'title', 'release_type', 'release_type_source', 'release_date', 'url',
                  'jev_management_change')
            .order_by('-release_date', '-id')[:300])

    def french(title):
        # looks_french needs two function words plus an accent, and an
        # appointment title has one: "Midland nomme ... au poste de
        # Vice-Président Exploration".
        return looks_french(title) or bool(_FRENCH_APPOINTMENT.search(title or ''))

    matches = [r for r in rows if is_management_news(r.title, r.release_type, r.release_type_source,
                                                      r.jev_management_change)]
    english_days = {r.release_date for r in matches if not french(r.title)}
    one_day = timedelta(days=1)
    # Only a French copy with an English management release within a day of
    # it goes; two different English announcements on one day both stay.
    picked = [r for r in matches
              if not (french(r.title) and ({r.release_date - one_day, r.release_date,
                                            r.release_date + one_day} & english_days))]
    result = [{'id': r.id, 'title': r.title, 'release_date': r.release_date, 'url': r.url}
              for r in picked[:RECENT_CHANGES_LIMIT]]
    cache.set(key, result, RECENT_CHANGES_CACHE_S)
    return result


# French appointment wording ('nommé' and 'nommée' included: é is a word
# character, so \bnomme\b alone never matched them).
_FRENCH_APPOINTMENT = re.compile(
    r"\b(?:nomm[eé]e?s?|au\s+poste\s+de|d[ée]mission(?:ne)?|conseil\s+d['’]administration)\b",
    re.IGNORECASE)


def _latest_balance_sheet(company_id):
    """
    Cash and working capital from the newest processed statement whose
    balance sheet reads; the next two are tried when it does not (a dash on
    the newest beats a stale figure only when nothing newer is readable).
    Cached per document version: the extraction reads chunks from Postgres.
    """
    from core.reports.financial_filings import extract_statement_metrics

    candidates = (FinancialDocument.objects
                  .filter(company_id=company_id, status='processed',
                          doc_kind__in=('annual_fs', 'interim_fs'),
                          sections__section_type='balance_sheet')
                  .distinct()
                  .order_by(F('period_end').desc(nulls_last=True), '-processed_at')[:3])
    for fd in candidates:
        key = f'company-balance-sheet:{fd.id}:{fd.updated_at.timestamp()}'
        figures = cache.get(key)
        if figures is None:
            try:
                m = extract_statement_metrics(fd)
                ttl = 60 * 60 * 24
            except Exception:
                # Not cached for the day: a passing database error must not
                # hide the newest balance sheet behind an older one until then.
                logger.exception('Balance-sheet figures failed for financial document %s', fd.id)
                m = {}
                ttl = 5 * 60
            figures = {k: m.get(k) for k in FIGURE_FIELDS + ('currency',)}
            cache.set(key, figures, ttl)
        if figures.get('cash') is None and figures.get('working_capital') is None:
            continue
        return {
            'period_end': fd.period_end,
            'period_label': fd.period_label,
            'doc_kind_label': fd.get_doc_kind_display(),
            'source_url': fd.source_url,
            **figures,
        }
    return None


def _quarter_rank(f) -> int:
    """Within a fiscal year, the annual filing last-in-time first."""
    if f['is_annual']:
        return 4
    return f['fiscal_quarter'] or 0


def _period_keys(filings):
    """
    One key per real period, shared by the statement and its MD&A:
      - the period end, when known (Heliostar's two "Q3 2025"s, Dec 31, 2024
        and Sep 30, 2025 after its year-end change, stay two periods);
      - an undated row takes the end of the dated rows with its fiscal year
        and quarter when there is exactly one;
      - else its fiscal year and quarter; else its label.
    A display name per key: the most specific label among its rows (an MD&A
    whose quarter is unresolved is labelled with the bare year).
    """
    ends_by_fq = {}
    for f in filings:
        if f['period_end'] and f['fiscal_year']:
            ends_by_fq.setdefault((f['fiscal_year'], _quarter_rank(f)), set()).add(f['period_end'])
    for f in filings:
        if f['period_end']:
            f['period_key'] = f"end:{f['period_end']}"
            continue
        fq = (f['fiscal_year'], _quarter_rank(f))
        ends = ends_by_fq.get(fq, set())
        if len(ends) == 1:
            f['period_key'] = f"end:{next(iter(ends))}"
        elif f['fiscal_year']:
            f['period_key'] = f"fq:{fq[0]}:{fq[1]}"
        else:
            f['period_key'] = f"label:{f['period_label']}"
    names = {}
    for f in filings:
        current = names.get(f['period_key'])
        specific = 2 if f['is_annual'] or f['fiscal_quarter'] else 1 if f['fiscal_year'] else 0
        if current is None or specific > current[0]:
            names[f['period_key']] = (specific, f)
    for f in filings:
        best = names[f['period_key']][1]
        f['period_name'] = (f"Annual · FY{best['fiscal_year']}" if best['is_annual'] and best['fiscal_year']
                            else 'Undated' if best['period_label'] == 'unknown period'
                            else best['period_label'])


def _one_per_kind(filings, rows):
    """One chip per kind in a period. Two 'Financial statements' for one
    quarter are a re-upload ('...-FS-1.pdf'), a copy in a second folder, or
    an old release dated into the period (182 period rows on 2026-10-02,
    nearly all archived rows past the backfill window). Kept: the row
    furthest along (processed first), then the first found."""
    from core.financial_quirks import _STATUS_RANK

    rank = {r.id: (_STATUS_RANK.get(r.status, 5), r.id) for r in rows}
    best = {}
    for f in filings:
        # Only a filing whose own period is known: an undated one (a year
        # with no quarter, no year at all, or an end borrowed from a dated
        # row) shares its row key with others that may be other periods.
        own = f['period_end'] or (f['fiscal_year'] and (f['fiscal_quarter'] or f['is_annual']))
        key = (f['period_key'], f['doc_kind'], f['includes_mda']) if own else ('id', f['id'])
        if key not in best or rank[f['id']] < rank[best[key]['id']]:
            best[key] = f
    return list(best.values())


@api_view(['GET'])
@permission_classes([AllowAny])
def company_financial_statements(request, company_id):
    company, missing = _company_or_404(request, company_id)
    if missing:
        return missing

    rows = list(FinancialDocument.public_filings(company.id).only(
        'id', 'doc_kind', 'fiscal_year', 'fiscal_quarter', 'period_end', 'includes_mda', 'source_url', 'status'))
    labels = dict(FinancialDocument.DOC_KIND_CHOICES)
    filings = [{
        'id': fd.id,
        'doc_kind': fd.doc_kind,
        'doc_kind_label': labels.get(fd.doc_kind, fd.doc_kind),
        'fiscal_year': fd.fiscal_year,
        'fiscal_quarter': fd.fiscal_quarter,
        'period_end': fd.period_end,
        'period_label': fd.period_label,
        'is_annual': fd.is_annual,
        'includes_mda': fd.includes_mda,
        'source_url': fd.source_url,
    } for fd in rows]
    _period_keys(filings)
    filings = _one_per_kind(filings, rows)
    # Newest first by fiscal year and quarter, then period end: an undated
    # newest quarter sorts with its year, not after every dated row.
    filings.sort(key=lambda f: (-(f['fiscal_year'] or (f['period_end'].year if f['period_end'] else 0)),
                                -_quarter_rank(f),
                                -(f['period_end'].toordinal() if f['period_end'] else 0),
                                f['doc_kind'], f['id']))
    for f in filings:
        del f['fiscal_quarter']

    latest = _latest_balance_sheet(company.id)
    locked = not meets_tier(request.user)
    if locked and latest:
        for k in FIGURE_FIELDS:
            latest[k] = None

    return Response({
        'filings': filings,
        'latest_balance_sheet': latest,
        'is_locked': locked,
    })

"""
Sector-wide figures for two per-company tools (2026-12-02): the Dilution
Tracker and the Resource Growth Tracker answer one company at a time, so a
visitor's response held only the company list and their pages could state
nothing from the data (the findings block, app/investor-tools/ToolFindings.tsx).
These read the same rows the tools read, the same way:

- dilution: the shares each company sold in rounds closed in the last
  WINDOW_DAYS, counted in today's shares across any consolidation
  (share_terms.current_counts, as the tracker), against the company's share
  count on file today (the tracker's "issued as a share of today's count").
- resource growth: per report date, Inferred + Indicated + Measured contained
  gold (the tracker's additive sum; M&I combined and reserves overlap them),
  first estimate on file against the latest, per project.

A figure that cannot be right is left out and counted, never shown: more
shares sold in a year than exist today (a share count on file is wrong), or
a resource that moved by more than RESOURCE_RATIO_LIMIT either way (a unit
slip between ounces and thousands of ounces). Cached per Toronto day.
"""
import statistics
from datetime import timedelta

from django.core.cache import cache

CACHE_SECONDS = 6 * 3600
WINDOW_DAYS = 365
# views/investor_tools.py _ADDITIVE_RESOURCE_CATEGORIES: summed without
# double-counting.
ADDITIVE_CATEGORIES = ('inferred', 'indicated', 'measured')
RESOURCE_RATIO_LIMIT = 20.0
# A change inside this band is "about the same", not growth or decline.
FLAT_BAND = 0.01


def _today():
    from core.trading_calendar import today_et
    return today_et()


def _cached(key, build):
    hit = cache.get(key)
    if hit is not None:
        return hit or None
    result = build()
    cache.set(key, result or {}, CACHE_SECONDS)
    return result


def dilution_summary(ratios):
    """The summary of per-company issued/outstanding ratios (0.12 = 12%)."""
    if not ratios:
        return None
    return {
        'companies': len(ratios),
        'median_pct': round(statistics.median(ratios) * 100, 1),
        'over_25_pct': sum(1 for r in ratios if r >= 0.25),
        'over_50_pct': sum(1 for r in ratios if r >= 0.5),
    }


def dilution_sector(today=None):
    """Sector line for the Dilution Tracker, or None when nothing qualifies."""
    today = today or _today()

    def build():
        from core.models import Financing
        from core.share_terms import current_counts

        since = today - timedelta(days=WINDOW_DAYS)
        rounds = (Financing.objects
                  .filter(is_deleted=False, is_closed=True, receipts_in_escrow=False,
                          closing_date__gt=since, closing_date__lte=today,
                          company__is_active=True, company__is_deleted=False)
                  .select_related('company').prefetch_related('structures'))
        by_company = {}
        for f in rounds:
            by_company.setdefault(f.company_id, []).append(f)

        ratios, rounds_counted, inconsistent = [], 0, 0
        for company_id, fins in by_company.items():
            outstanding = fins[0].company.shares_outstanding
            if not outstanding:
                continue
            counts, _known = current_counts(company_id, fins)
            issued = [c for c in counts.values() if c]
            if not issued:
                continue
            ratio = sum(issued) / float(outstanding)
            if ratio > 1:
                inconsistent += 1
                continue
            ratios.append(ratio)
            rounds_counted += len(issued)
        summary = dilution_summary(ratios)
        if summary:
            summary.update({'rounds': rounds_counted, 'window_days': WINDOW_DAYS,
                            'left_out_inconsistent': inconsistent})
        return summary

    return _cached(f'tool_sector_dilution_{today.isoformat()}', build)


def resource_changes(by_project):
    """{project: {report_date: contained gold}} -> (changes, years, inconsistent):
    the change from the first estimate on file to the latest, per project with
    two or more dated estimates holding gold."""
    changes, years, inconsistent = [], [], 0
    for dated in by_project.values():
        points = sorted((d, oz) for d, oz in dated.items() if oz and oz > 0)
        if len(points) < 2:
            continue
        (first_day, first), (last_day, last) = points[0], points[-1]
        ratio = last / first
        if ratio > RESOURCE_RATIO_LIMIT or ratio < 1 / RESOURCE_RATIO_LIMIT:
            inconsistent += 1
            continue
        changes.append(ratio - 1)
        years.append((last_day - first_day).days / 365.25)
    return changes, years, inconsistent


def resource_sector(today=None):
    """Sector line for the Resource Growth Tracker, or None."""
    today = today or _today()

    def build():
        from core.models import ResourceEstimate

        live = ResourceEstimate.objects.filter(project__company__is_active=True,
                                               project__company__is_deleted=False)
        projects = live.values('project_id').distinct().count()
        companies = live.values('project__company_id').distinct().count()
        by_project = {}
        for row in live.filter(category__in=ADDITIVE_CATEGORIES).values(
                'project_id', 'report_date', 'gold_ounces'):
            dated = by_project.setdefault(row['project_id'], {})
            dated[row['report_date']] = dated.get(row['report_date'], 0.0) + float(row['gold_ounces'] or 0)
        changes, years, inconsistent = resource_changes(by_project)
        if not projects:
            return None
        summary = {'projects': projects, 'companies': companies,
                   'gold_projects_compared': len(changes),
                   'left_out_inconsistent': inconsistent}
        if changes:
            summary.update({
                'grew': sum(1 for c in changes if c > FLAT_BAND),
                'shrank': sum(1 for c in changes if c < -FLAT_BAND),
                'median_change_pct': round(statistics.median(changes) * 100, 1),
                'median_years': round(statistics.median(years), 1),
            })
        return summary

    return _cached(f'tool_sector_resources_{today.isoformat()}', build)

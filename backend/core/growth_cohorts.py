"""
Sign-up cohorts and the weekly returning watchers (2026-12-04).

The growth plan of 2026-12-04 (claude.ai/artifact/F9d3GrXRVWqB5cJdZBp6hE)
judges the first-session changes of 2026-12-02 by cohort, not by A/B test:
about ten accounts open a week, and telling 40% from 60% takes about 97 an
arm. This module is the table that plan reads, printed in the Monday quality
mail (core/socrates_quality.py): per sign-up week, how many accounts asked
Socrates, watch five companies, said yes to an email and came back; and the
plan's one number, the accounts that watch five or more companies and were
seen in the past seven days.

Everything is read from the database, never GA4, whose counts carry crawler
traffic. Readers are active accounts that are neither staff nor superuser,
as in the baseline of 2026-11-26. What a reader of the table has to know:

- `User.last_seen_at` exists since 2026-12-02 and keeps the latest day only.
  "Back d7+" is therefore "last seen seven days or more after sign-up", and
  for an account opened before that day it knows only the visits made since.
  The returning-watchers count cannot be worked out afterwards: since
  2026-12-08 the Monday task stores each reading (`GrowthSnapshot`,
  `record`), and the mail prints the weeks before beside it.
- Both watchlist emails are on by default since 2026-12-08 and were switched
  on that day for every account that had not said no to email (CLAUDE.md,
  "Watchlist emails on by default"). From then "email yes" counts readers
  who have not switched them off, not a choice to opt in; `saturday_off` and
  `alerts_off` count the readers who switched each off.
- A first question is dated from the cost ledger (`SocratesSpend`, every
  answer since 2026-11-07) or a saved turn. An account known only from its
  lifetime counter counts as having asked, not as having asked within a day.
- A week of ten accounts moves ten points on one account.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from django.db.models import Count, Min
from django.utils import timezone

WATCH_TARGET = 5
RETURN_DAYS = (7, 30)
# The first-session changes went live on this day (CLAUDE.md, "Growth and
# retention changes"). The plan compares the accounts opened from the
# baseline's first day up to the day before with those opened since.
CHANGES_LIVE = date(2026, 12, 2)
BASELINE_START = date(2026, 11, 3)
EMAILS_ON_BY_DEFAULT = date(2026, 12, 8)
HISTORY_WEEKS = 8


def _readers():
    from django.contrib.auth import get_user_model
    return get_user_model().objects.filter(is_active=True, is_superuser=False, is_staff=False)


def _first_questions(user_ids: Iterable[int]) -> Dict[int, datetime]:
    """Each account's first dated question: the ledger's first chat row or its
    first saved turn, whichever is earlier. The Saturday re-ask is not a
    question the reader asked that day."""
    from core.models.socrates import SocratesSpend, SocratesTurn

    first: Dict[int, datetime] = {}
    ledger = (SocratesSpend.objects.filter(source='chat', user_id__in=user_ids)
              .order_by().values('user_id').annotate(at=Min('created_at'))
              .values_list('user_id', 'at'))
    turns = (SocratesTurn.objects.filter(role='user', dialogue__user_id__in=user_ids)
             .exclude(mode='recurring')
             .order_by().values('dialogue__user_id').annotate(at=Min('created_at'))
             .values_list('dialogue__user_id', 'at'))
    for uid, at in list(ledger) + list(turns):
        if at is not None and (uid not in first or at < first[uid]):
            first[uid] = at
    return first


def _watched(user_ids: Iterable[int]) -> Dict[int, int]:
    """Distinct companies on each account's watchlists."""
    from core.models import Watchlist

    through = Watchlist.companies.through
    return dict(through.objects.filter(watchlist__user_id__in=user_ids)
                .order_by().values('watchlist__user_id')
                .annotate(n=Count('company_id', distinct=True))
                .values_list('watchlist__user_id', 'n'))


def _accounts(now: datetime) -> List[Dict[str, Any]]:
    from core.models import UserAIUsage

    users = list(_readers().values('id', 'date_joined', 'last_seen_at',
                                   'email_briefing_enabled', 'email_alerts_enabled'))
    ids = [u['id'] for u in users]
    first = _first_questions(ids)
    counted = set(UserAIUsage.objects.filter(user_id__in=ids, total_messages__gt=0)
                  .values_list('user_id', flat=True))
    watched = _watched(ids)
    week_ago = now - timedelta(days=7)
    rows = []
    for u in users:
        joined, seen, asked_at = u['date_joined'], u['last_seen_at'], first.get(u['id'])
        row = {
            'joined': timezone.localtime(joined).date(),
            'asked': asked_at is not None or u['id'] in counted,
            'asked_24h': asked_at is not None and asked_at - joined <= timedelta(hours=24),
            'watching': watched.get(u['id'], 0),
            'consent': bool(u['email_briefing_enabled'] or u['email_alerts_enabled']),
            'seen_7d': bool(seen and seen >= week_ago),
        }
        for d in RETURN_DAYS:
            due = joined + timedelta(days=d)
            row[f'd{d}_due'] = due <= now
            row[f'd{d}_back'] = bool(seen and seen >= due)
        rows.append(row)
    return rows


def _tally(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    t = {
        'accounts': len(rows),
        'asked': sum(1 for r in rows if r['asked']),
        'asked_24h': sum(1 for r in rows if r['asked_24h']),
        'watching_any': sum(1 for r in rows if r['watching'] >= 1),
        'watching_5': sum(1 for r in rows if r['watching'] >= WATCH_TARGET),
        'consent': sum(1 for r in rows if r['consent']),
    }
    for d in RETURN_DAYS:
        t[f'd{d}_due'] = sum(1 for r in rows if r[f'd{d}_due'])
        t[f'd{d}_back'] = sum(1 for r in rows if r[f'd{d}_due'] and r[f'd{d}_back'])
    return t


def summary(weeks: int = 8, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The cohort table (newest sign-up week first, weeks start on Toronto
    Mondays), the before / since comparison and the returning watchers.
    Counts only, JSON-safe: `admin/socrates-quality/` returns it as it is."""
    now = now or timezone.now()
    today = timezone.localtime(now).date()
    this_monday = today - timedelta(days=today.weekday())
    rows = _accounts(now)
    by_week: Dict[date, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_week[r['joined'] - timedelta(days=r['joined'].weekday())].append(r)
    cohorts = []
    for i in range(weeks):
        start = this_monday - timedelta(weeks=i)
        cohorts.append({'week': start.isoformat(), **_tally(by_week.get(start, []))})
    watchers = [r for r in rows if r['watching'] >= WATCH_TARGET]
    readers = _readers()
    return {
        'as_of': today.isoformat(),
        'readers': len(rows),
        'saturday_off': readers.filter(email_briefing_enabled=False).count(),
        'alerts_off': readers.filter(email_alerts_enabled=False).count(),
        'history': _history(today),
        'seen_7d': sum(1 for r in rows if r['seen_7d']),
        'watching_5': len(watchers),
        'returning_watchers': sum(1 for r in watchers if r['seen_7d']),
        'cohorts': cohorts,
        'before': {'from': BASELINE_START.isoformat(),
                   'to': (CHANGES_LIVE - timedelta(days=1)).isoformat(),
                   **_tally([r for r in rows if BASELINE_START <= r['joined'] < CHANGES_LIVE])},
        'since': {'from': CHANGES_LIVE.isoformat(),
                  **_tally([r for r in rows if r['joined'] >= CHANGES_LIVE])},
    }


def _history(today: date) -> List[Dict[str, Any]]:
    """The stored readings before `today`, oldest first (HISTORY_WEEKS)."""
    from .models.users import GrowthSnapshot
    rows = (GrowthSnapshot.objects.filter(taken_on__lt=today).order_by('-taken_on')
            .values('taken_on', 'returning_watchers', 'watching_5', 'seen_7d', 'readers',
                    'saturday_off', 'alerts_off')[:HISTORY_WEEKS])
    return [{**r, 'taken_on': r['taken_on'].isoformat()} for r in reversed(list(rows))]


def record(data: Optional[Dict[str, Any]]):
    """Store `summary()` as the reading of its day (one row a day; a second
    write replaces it). Called by the Monday quality task. Never raises: the
    mail goes out without the row."""
    import logging
    if not data:
        return None
    try:
        from .models.users import GrowthSnapshot
        row, _ = GrowthSnapshot.objects.update_or_create(
            taken_on=date.fromisoformat(data['as_of']),
            defaults={
                'readers': data['readers'],
                'seen_7d': data['seen_7d'],
                'watching_5': data['watching_5'],
                'returning_watchers': data['returning_watchers'],
                'saturday_off': data.get('saturday_off', 0),
                'alerts_off': data.get('alerts_off', 0),
                'data': {k: v for k, v in data.items() if k != 'history'},
            },
        )
        return row
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception('[GROWTH] snapshot not stored')
        return None


def _cells(t: Dict[str, int]) -> str:
    def back(d: int) -> str:
        return f"{t[f'd{d}_back']}/{t[f'd{d}_due']}" if t[f'd{d}_due'] else '-'

    return (f"{t['accounts']:>8} {t['asked']:>6} {t['asked_24h']:>7} {t['watching_any']:>9} "
            f"{t['watching_5']:>9} {t['consent']:>10} {back(7):>9} {back(30):>10}")


def _share(t: Dict[str, int], key: str) -> str:
    if not t['accounts']:
        return 'no accounts'
    return f"{100 * t[key] / t['accounts']:.0f}% ({t[key]} of {t['accounts']})"


def render_lines(data: Optional[Dict[str, Any]]) -> List[str]:
    """The section of the Monday mail (monospace, as the rest of it)."""
    if not data:
        return []
    before, since = data['before'], data['since']
    lines = [
        '',
        f"Growth plan, as of {data['as_of']} (readers: active accounts, no staff)",
        f"Returning watchers: {data['returning_watchers']} "
        f"(watching {WATCH_TARGET}+ companies and seen in the past 7 days); "
        f"{data['watching_5']} watch {WATCH_TARGET}+; "
        f"{data['seen_7d']} of {data['readers']} readers seen in 7 days",
    ]
    history = data.get('history') or []
    if history:
        lines.append('  Returning watchers, weeks before: ' + ' · '.join(
            f"{h['taken_on'][5:]} {h['returning_watchers']}" for h in history))
    if 'saturday_off' in data:
        lines.append(f"  Watchlist emails switched off (both on by default since "
                     f"{EMAILS_ON_BY_DEFAULT.isoformat()}): Saturday {data['saturday_off']}, "
                     f"evening alerts {data['alerts_off']} of {data['readers']} readers")
    lines += [
        f"  {'signed up':<19}{'accounts':>8} {'asked':>6} {'in 24h':>7} {'watch 1+':>9} "
        f"{'watch ' + str(WATCH_TARGET) + '+':>9} {'email yes':>10} {'back d7+':>9} {'back d30+':>10}",
    ]
    for c in data['cohorts']:
        lines.append(f"  {'week of ' + c['week']:<19}{_cells(c)}")
    lines.append(f"  {before['from'][5:] + ' to ' + before['to'][5:]:<19}{_cells(before)}")
    lines.append(f"  {'from ' + since['from']:<19}{_cells(since)}")
    for label, key in (('Asked within a day', 'asked_24h'), (f'Watching {WATCH_TARGET}+', 'watching_5'),
                       ('Email yes', 'consent')):
        lines.append(f"  {label}: {_share(before, key)} before the first-session changes of "
                     f"{CHANGES_LIVE.isoformat()}, {_share(since, key)} since")
    lines.append(f"  Email yes: from {EMAILS_ON_BY_DEFAULT.isoformat()} both watchlist emails are on "
                 "unless switched off, so this counts readers who kept one on, not a choice to opt in.")
    lines.append("  back d7+ / d30+: last seen that many days or more after sign-up, of the accounts "
                 "that old; visits are recorded since 2026-12-02 only. "
                 "At ten accounts a week, one account is ten points.")
    return lines

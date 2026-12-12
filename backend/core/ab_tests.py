"""
The site's A/B tests, the backend's side (A/B testing roadmap of
2026-12-11; the owner approved it that evening with the hero as B′).

`frontend/lib/experiments.ts` is where a test lives: its id, what B changes,
its first day and its cap. TESTS below repeats the ids and dates, and
`tests_ab_tests.py` reads the TypeScript file and fails when the two differ.

What the backend does with them:

- At registration the visitor's `jmi_ab_<id>` cookies are copied onto the
  account (`User.ab_arms`, `arms_from_cookies`): ids of TESTS only, values
  "a" or "b" only. That is how sign-ups are counted per arm, from the
  database, which GA4 cannot do for an event it never saw.
- `manage.py ab_readout` reads GA4's exposure and goal events (the test and
  the arm are in the event NAME, `ab_exposure_prof1_b`: the GA4 service
  account is a viewer and cannot register custom dimensions, and event names
  are reported without any) and the sign-ups, and gives P(B > A) for each
  rate from Beta(1 + x, 1 + n - x) on each arm (a flat prior).

The decision rule, fixed before the first visitor: B ships at P(B > A) of
0.90 or more with the guardrails held, is dropped at 0.10 or less, and a tie
at the cap keeps A. About ten accounts open a week, so only a large swing
can show; nothing is read before ten trading days (`MIN_TRADING_DAYS`).
"""

from __future__ import annotations

import logging
import os
import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Dict, Mapping, Optional

logger = logging.getLogger(__name__)

COOKIE_PREFIX = 'jmi_ab_'
ARMS = ('a', 'b')
MIN_TRADING_DAYS = 10
SHIP_AT = 0.90
DROP_AT = 0.10


@dataclass(frozen=True)
class AbTest:
    id: str
    surface: str
    start: date  # first Toronto day a new visitor is assigned (inclusive)
    end: date  # first Toronto day nobody sees B: the cap (exclusive)
    goal: str = ''  # what the ab_goal_ event counts; '' when sign-ups are the only measure


TESTS: Dict[str, AbTest] = {
    'prof1': AbTest('prof1', 'Company profile: four-card catalyst strip above the tabs',
                    date(2026, 12, 21), date(2027, 2, 1),
                    goal='the first click on a tab, a strip card or a link in the page (ProfileAbTracker)'),
    'guide1': AbTest('guide1', "Guides (NI 43-101, LIFE, flow-through): the record's three newest rows "
                               'in the Socrates block', date(2026, 12, 21), date(2027, 2, 1),
                     goal='the first click from the guide into a tool, a company, an index, the '
                          'financings, the insider board or Socrates (GuideFeedSlot)'),
    'home1': AbTest('home1', "Homepage hero (B′): a signed-out visitor's dropdown pick opens the "
                             'published answer', date(2026, 12, 21), date(2027, 2, 1)),
}


def arms_from_cookies(cookies: Mapping[str, str]) -> Dict[str, str]:
    """{'prof1': 'b', ...} from a request's cookies: known tests and the two
    arms only, anything else left out."""
    out = {}
    for test_id in TESTS:
        value = cookies.get(COOKIE_PREFIX + test_id)
        if value in ARMS:
            out[test_id] = value
    return out


def exposure_event(test_id: str, arm: str) -> str:
    return f'ab_exposure_{test_id}_{arm}'


def goal_event(test_id: str, arm: str) -> str:
    return f'ab_goal_{test_id}_{arm}'


def p_b_beats_a(x_a: int, n_a: int, x_b: int, n_b: int, draws: int = 100_000, seed: int = 0) -> float:
    """P(rate B > rate A) with a flat prior, by Monte Carlo on
    Beta(1 + x, 1 + n - x). Seeded, so a readout prints the same figure
    twice. A count above its base is taken as the base (a visitor whose
    exposure GA4 never received can still sign up)."""
    x_a, x_b = min(max(x_a, 0), max(n_a, 0)), min(max(x_b, 0), max(n_b, 0))
    rng = random.Random(seed)
    a1, a2 = 1 + x_a, 1 + max(n_a, 0) - x_a
    b1, b2 = 1 + x_b, 1 + max(n_b, 0) - x_b
    wins = sum(1 for _ in range(draws) if rng.betavariate(b1, b2) > rng.betavariate(a1, a2))
    return wins / draws


def verdict(p: Optional[float]) -> str:
    if p is None:
        return 'no data'
    if p >= SHIP_AT:
        return f'B ahead (P >= {SHIP_AT:.2f})'
    if p <= DROP_AT:
        return f'A ahead (P <= {DROP_AT:.2f})'
    return 'no decision'


def window(test: AbTest, today: date) -> tuple:
    """(first day, last day read): from the start to yesterday, never past
    the day before the cap. last < first before the test has a full day."""
    last = min(today - timedelta(days=1), test.end - timedelta(days=1))
    return test.start, last


def signups(test: AbTest, today: date) -> Dict[str, int]:
    """Readers (active, not staff, not superuser) who opened an account from
    the test's start until its cap, by the arm their account recorded; 'none'
    for those with no arm of this test (no cookie: a visitor who never
    reached the surface, or a browser that refused it)."""
    from django.utils import timezone

    from .models import User

    tz = timezone.get_current_timezone()
    lo = timezone.make_aware(datetime.combine(test.start, time.min), tz)
    hi = timezone.make_aware(datetime.combine(min(today + timedelta(days=1), test.end), time.min), tz)
    counts = {'a': 0, 'b': 0, 'none': 0}
    rows = User.objects.filter(is_active=True, is_staff=False, is_superuser=False,
                               date_joined__gte=lo, date_joined__lt=hi).values_list('ab_arms', flat=True)
    for arms in rows:
        arm = arms.get(test.id) if isinstance(arms, dict) else None
        counts[arm if arm in ARMS else 'none'] += 1
    return counts


def ga4_events(start: date, end: date) -> Dict:
    """{'events': {name: {'users', 'events'}}, 'thresholded': bool} for every
    `ab_` event in the period, crawler countries and screens left out as on
    every audience figure; {'error': ...} when GA4 cannot be read."""
    from .advertising import _load_ga4_env, audience_filter

    _load_ga4_env()
    if not (os.environ.get('GA4_PROPERTY_ID') and os.environ.get('GA4_CREDENTIALS_PATH')):
        return {'error': 'GA4 is not configured (no GA4_PROPERTY_ID / GA4_CREDENTIALS_PATH)'}
    try:
        from google.analytics.data_v1beta import BetaAnalyticsDataClient
        from google.analytics.data_v1beta.types import (
            DateRange, Dimension, Filter, FilterExpression, FilterExpressionList, Metric, RunReportRequest,
        )
        from google.oauth2 import service_account

        creds = service_account.Credentials.from_service_account_file(
            os.environ['GA4_CREDENTIALS_PATH'], scopes=['https://www.googleapis.com/auth/analytics.readonly'])
        client = BetaAnalyticsDataClient(credentials=creds)
        ab_only = FilterExpression(filter=Filter(field_name='eventName', string_filter=Filter.StringFilter(
            value='ab_', match_type=Filter.StringFilter.MatchType.BEGINS_WITH)))
        req = RunReportRequest(
            property=f"properties/{os.environ['GA4_PROPERTY_ID']}",
            dimensions=[Dimension(name='eventName')],
            metrics=[Metric(name='totalUsers'), Metric(name='eventCount')],
            date_ranges=[DateRange(start_date=start.isoformat(), end_date=end.isoformat())],
            dimension_filter=FilterExpression(and_group=FilterExpressionList(
                expressions=[audience_filter(), ab_only])),
            limit=100,
        )
        resp = client.run_report(req)
        events = {r.dimension_values[0].value: {'users': int(float(r.metric_values[0].value)),
                                                'events': int(float(r.metric_values[1].value))}
                  for r in resp.rows}
        meta = getattr(resp, 'metadata', None)
        return {'events': events, 'thresholded': bool(getattr(meta, 'subject_to_thresholding', False))}
    except Exception as e:  # noqa: BLE001 - printed by the readout, never raised
        logger.warning(f'[AB READOUT] GA4 failed: {type(e).__name__}: {e}')
        return {'error': f'{type(e).__name__}: {e}'[:300]}


def readout(test: AbTest, today: date, ga4: Dict, signup_counts: Dict[str, int]) -> Dict:
    """Every figure the readout prints for one test, from GA4's answer and the
    sign-up counts (kept apart from the reads so the arithmetic is tested
    alone)."""
    from .trading_calendar import trading_days_since

    first, last = window(test, today)
    if today < test.start:
        status = 'not started'
    elif today >= test.end:
        status = 'ended (cap)'
    else:
        status = 'running'
    days = trading_days_since(test.start - timedelta(days=1), last) if last >= first else 0
    events = ga4.get('events') or {}
    arms = {}
    for arm in ARMS:
        exp = events.get(exposure_event(test.id, arm), {})
        goal = events.get(goal_event(test.id, arm), {})
        arms[arm] = {
            'exposed': exp.get('users', 0), 'exposure_events': exp.get('events', 0),
            'goal_users': goal.get('users', 0), 'goal_events': goal.get('events', 0),
            'signups': signup_counts.get(arm, 0),
        }
    a, b = arms['a'], arms['b']
    have = a['exposed'] > 0 and b['exposed'] > 0
    p_goal = (p_b_beats_a(a['goal_users'], a['exposed'], b['goal_users'], b['exposed'])
              if have and test.goal else None)
    p_signup = p_b_beats_a(a['signups'], a['exposed'], b['signups'], b['exposed']) if have else None
    return {
        'test': test.id, 'surface': test.surface, 'goal': test.goal, 'status': status,
        'start': test.start, 'end': test.end, 'read_from': first, 'read_to': last,
        'trading_days': days, 'readable': days >= MIN_TRADING_DAYS,
        'days_to_cap': max((test.end - today).days, 0),
        'arms': arms, 'signups_no_arm': signup_counts.get('none', 0),
        'p_goal': p_goal, 'p_signup': p_signup,
        'thresholded': ga4.get('thresholded', False), 'ga4_error': ga4.get('error'),
    }


def lines(r: Dict) -> list:
    """The readout as text."""
    def rate(x, n):
        return f'{x / n:.1%}' if n else '-'

    out = [
        f"{r['test']}: {r['surface']}",
        f"  {r['status']}; {r['start']} to {r['end']} (cap, exclusive); "
        + (f"read {r['read_from']} to {r['read_to']}" if r['read_to'] >= r['read_from'] else 'nothing to read yet'),
        f"  trading days elapsed: {r['trading_days']} of the {MIN_TRADING_DAYS} before a reading"
        + ('' if r['readable'] else ' (too early: figures are not a result)')
        + f"; {r['days_to_cap']} days to the cap",
    ]
    if r['ga4_error']:
        out.append(f"  GA4: {r['ga4_error']}")
    if r['thresholded']:
        out.append('  GA4 says this report is subject to thresholding: small counts may be withheld')
    for arm in ARMS:
        x = r['arms'][arm]
        out.append(
            f"  {arm.upper()}: exposed {x['exposed']} ({x['exposure_events']} events); "
            f"goal {x['goal_users']} ({rate(x['goal_users'], x['exposed'])}, {x['goal_events']} events); "
            f"sign-ups {x['signups']} ({rate(x['signups'], x['exposed'])})")
    out.append(f"  sign-ups in the window with no arm of this test: {r['signups_no_arm']}")
    out.append(f"  goal: {r['goal']}" if r['goal'] else '  goal: none sent; sign-ups are this test\'s measure')
    for label, key in (('goal', 'p_goal'), ('sign-up', 'p_signup')):
        if key == 'p_goal' and not r['goal']:
            continue
        p = r[key]
        out.append(f"  P(B > A), {label} rate: " + ('-' if p is None else f'{p:.3f}') + f'  [{verdict(p)}]')
    return out

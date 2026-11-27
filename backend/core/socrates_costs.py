"""
What Socrates costs, and the governor on its web tools (2026-11-07).

Until now a saved turn kept one summed prompt-token count, which mixes
uncached input ($2 per million on Sonnet 5) with cache reads ($0.20), so the
cost of an answer was uncertain by up to 10x; nothing counted web searches;
and an answer sent with save=false left no row at all. Now:

- ``SpendMeter`` adds up the API's own usage over every request of one
  answer (OptimizedClaudeClient feeds it each response), and
  ``record_answer`` writes one ``SocratesSpend`` row per answer, saved
  dialogue or not, priced from ``PRICES``.
- ``web_policy`` decides, before each answer, whether the web tools ride
  along and with how many uses, from the owner's controls
  (``SocratesCostSettings``, /admin/socrates-costs) and the day's and the
  month's web spend: full; reduced from ``step_down_pct`` of a budget; off
  at 100% until the Toronto day or month turns over. SOCRATES_WEB_TOOLS in
  .env stays the master switch above all of it.
- ``check_budget_alerts`` mails the superusers once per crossing.
- ``cost_summary`` is the admin page's and the Monday mail's numbers;
  core/anthropic_usage.py checks them against Anthropic's own bill.

The web budget counts the whole cost of every answer in which a web tool
ran (its tokens, not only the searches): what the reader's question cost
because Socrates went to the web, which is the figure to cap.

A preset check (core/socrates_presets.py, ``manage.py check_socrates_presets``)
is the owner asking every chip on the site to see that each still answers. Its
rows carry ``PRESET_SOURCE`` and are left out of the web budget and of the
per-answer averages: about 115 questions in one sitting would cross the daily
budget, switch the web off for every reader until midnight, and then be asked
without it themselves. They are still in the ledger, in the totals, and on
their own line of the admin page and the Monday mail; the run has a cap of
its own.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from django.db.models import Count, Q, Sum
from django.utils import timezone

logger = logging.getLogger(__name__)

MTOK = Decimal(1_000_000)
# USD per million tokens: (uncached input, 5-minute cache write, 1-hour
# cache write, cache read, output). platform.claude.com/docs/en/about-claude/
# pricing, read 2026-11-07, global routing (Socrates sets no inference_geo).
# Socrates runs on claude-sonnet-5 (client_optimized.ASSISTANT_MODEL); the
# other rows are there so a model switch is priced from its first answer.
PRICES: Dict[str, Tuple[Decimal, ...]] = {
    'claude-sonnet-5': (Decimal('2'), Decimal('2.50'), Decimal('4'), Decimal('0.20'), Decimal('10')),
    'claude-sonnet-5-5': (Decimal('2'), Decimal('2.50'), Decimal('4'), Decimal('0.10'), Decimal('10')),
    'claude-opus-5-5': (Decimal('4'), Decimal('5'), Decimal('8'), Decimal('0.20'), Decimal('20')),
}
# $10 per 1,000 searches; web fetch costs its tokens only.
WEB_SEARCH_USD = Decimal('0.01')

# SocratesSpend.source of a preset check's answers (see the module docstring).
PRESET_SOURCE = 'preset_check'

ALERT_KEY = 'socrates-web-budget:{period}:{stamp}:{level}'
ADMIN_PATH = '/admin/socrates-costs'


def _n(value) -> int:
    """An int usage field, else 0 (None, or a mock's attribute in tests)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _get(obj, key):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


class SpendMeter:
    """The usage of every request of one answer, summed field by field."""

    FIELDS = ('calls', 'uncached_input_tokens', 'cache_write_5m_tokens', 'cache_write_1h_tokens',
              'cache_read_tokens', 'output_tokens', 'web_searches', 'web_fetches')

    def __init__(self):
        for field in self.FIELDS:
            setattr(self, field, 0)

    def add(self, usage) -> None:
        if usage is None:
            return
        self.calls += 1
        self.uncached_input_tokens += _n(_get(usage, 'input_tokens'))
        writes = _n(_get(usage, 'cache_creation_input_tokens'))
        split = _get(usage, 'cache_creation')
        w1h = _n(_get(split, 'ephemeral_1h_input_tokens'))
        w5m = _n(_get(split, 'ephemeral_5m_input_tokens'))
        if w1h + w5m != writes:
            # No split reported: what is not a 1-hour write is a 5-minute one,
            # the default TTL and the only one Socrates asks for.
            w5m = max(writes - w1h, 0)
        self.cache_write_5m_tokens += w5m
        self.cache_write_1h_tokens += w1h
        self.cache_read_tokens += _n(_get(usage, 'cache_read_input_tokens'))
        self.output_tokens += _n(_get(usage, 'output_tokens'))
        server = _get(usage, 'server_tool_use')
        self.web_searches += _n(_get(server, 'web_search_requests'))
        self.web_fetches += _n(_get(server, 'web_fetch_requests'))

    @property
    def prompt_tokens(self) -> int:
        return (self.uncached_input_tokens + self.cache_write_5m_tokens + self.cache_write_1h_tokens
                + self.cache_read_tokens)

    def cost(self, model: str) -> Tuple[Decimal, Decimal, bool]:
        """(token cost, web search cost, priced). An unknown model is not
        guessed at: its token cost is 0 and priced False, and the admin page
        says the price table needs the model."""
        search = WEB_SEARCH_USD * self.web_searches
        prices = PRICES.get(model)
        if prices is None:
            return Decimal(0), search, False
        p_in, p_w5, p_w1, p_read, p_out = prices
        tokens = (p_in * self.uncached_input_tokens + p_w5 * self.cache_write_5m_tokens
                  + p_w1 * self.cache_write_1h_tokens + p_read * self.cache_read_tokens
                  + p_out * self.output_tokens) / MTOK
        return tokens.quantize(Decimal('0.000001')), search.quantize(Decimal('0.000001')), True


# ---------------------------------------------------------------------------
# Periods (Toronto days and months, like every other reader on the site)
# ---------------------------------------------------------------------------

def period_starts(now=None):
    """(start of today, start of this month), aware, in settings.TIME_ZONE."""
    local = timezone.localtime(now or timezone.now())
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return day, day.replace(day=1)


def web_spend(now=None) -> Dict[str, Decimal]:
    """USD spent on answers that used the web, today and this month: the
    figure the governor and its alerts act on. Readers' questions and the
    Saturday re-ask; a preset check's answers are not in it."""
    from core.models import SocratesSpend
    day, month = period_starts(now)
    agg = SocratesSpend.objects.filter(web_used=True, created_at__gte=month).exclude(
        source=PRESET_SOURCE).aggregate(
        month=Sum('cost_usd'), day=Sum('cost_usd', filter=Q(created_at__gte=day)))
    return {'day': agg['day'] or Decimal(0), 'month': agg['month'] or Decimal(0)}


def _pct(spent: Decimal, budget: Decimal) -> float:
    if budget is None or budget <= 0:
        return float('inf')
    return float(spent / budget * 100)


def budget_state(cfg, spend: Dict[str, Decimal]) -> Dict[str, Any]:
    """Where the budgets stand and what the governor does about it:
    level 'full', 'reduced' (from step_down_pct of either budget) or 'off'
    (either budget used up), with the sentence the admin page shows."""
    day_pct = _pct(spend['day'], cfg.daily_budget_usd)
    month_pct = _pct(spend['month'], cfg.monthly_budget_usd)
    if day_pct >= 100:
        level, reason = 'off', (f"Daily web budget of ${cfg.daily_budget_usd} reached (${spend['day']:.2f} "
                                f"today); back at midnight Toronto time.")
    elif month_pct >= 100:
        level, reason = 'off', (f"Monthly web budget of ${cfg.monthly_budget_usd} reached "
                                f"(${spend['month']:.2f} this month); back on the 1st.")
    elif day_pct >= cfg.step_down_pct or month_pct >= cfg.step_down_pct:
        which = 'daily' if day_pct >= cfg.step_down_pct else 'monthly'
        level, reason = 'reduced', (f"Past {cfg.step_down_pct}% of the {which} budget: {cfg.reduced_searches} "
                                    f"search{'' if cfg.reduced_searches == 1 else 'es'} and "
                                    f"{cfg.reduced_fetches} fetch{'' if cfg.reduced_fetches == 1 else 'es'} "
                                    f"an answer.")
    else:
        level, reason = 'full', ''
    return {
        'level': level, 'reason': reason,
        'day_spent': float(spend['day']), 'month_spent': float(spend['month']),
        'day_pct': None if day_pct == float('inf') else round(day_pct, 1),
        'month_pct': None if month_pct == float('inf') else round(month_pct, 1),
    }


# ---------------------------------------------------------------------------
# The governor
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WebPolicy:
    level: str  # 'full' | 'reduced' | 'off'
    searches: int
    fetches: int
    reason: str = ''

    @property
    def enabled(self) -> bool:
        return self.level != 'off' and (self.searches > 0 or self.fetches > 0)


def _off(reason: str) -> WebPolicy:
    return WebPolicy('off', 0, 0, reason)


def _is_staff(user) -> bool:
    return bool(user and (getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False)))


def pays(user) -> bool:
    """A paying subscriber (or staff). During the beta every account
    resolves to Prospector, so this reads the subscription itself, the way
    entitlements.chat_limit_for does: a live Stripe subscription."""
    from django.conf import settings

    from core.entitlements import PAID_TIERS
    from core.models import PlatformSubscription

    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if _is_staff(user):
        return True
    try:
        sub = user.platform_subscription
    except PlatformSubscription.DoesNotExist:
        return False
    # Stripe-backed in both modes: outside the beta effective_tier also
    # carries the 30-day Prospector comp every registration gets, which
    # would put the web tools on every new account under 'paid'.
    if not (sub.stripe_subscription_id and sub.is_active):
        return False
    if getattr(settings, 'BETA_FREE_ACCESS', False):
        return True
    return sub.effective_tier in PAID_TIERS


def web_policy(user, tier: Optional[str] = None, now=None) -> WebPolicy:
    """What this answer may do on the web. Called once per answer, after the
    .env master switch said yes. Fails closed: if the controls or the spend
    cannot be read, the answer goes without the web."""
    from core.models import SocratesCostSettings
    try:
        cfg = SocratesCostSettings.load()
        if cfg.web_access == 'off':
            return _off('Switched off on the cost page.')
        if cfg.web_access == 'staff' and not _is_staff(user):
            return _off('Staff only.')
        if cfg.web_access == 'paid' and not pays(user):
            return _off('Paying subscribers only.')
        state = budget_state(cfg, web_spend(now))
    except Exception:  # noqa: BLE001
        logger.exception('[SOCRATES COST] web policy unavailable; this answer goes without the web')
        return _off('Cost governor unavailable.')
    if state['level'] == 'off':
        return _off(state['reason'])
    if state['level'] == 'reduced':
        return WebPolicy('reduced', cfg.reduced_searches, cfg.reduced_fetches, state['reason'])
    return WebPolicy('full', cfg.max_searches, cfg.max_fetches)


# ---------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------

def record_answer(*, user, tier: str, source: str, company_id, question: str, model: str,
                  meter: SpendMeter, web_level: str, outcome: str, duration_ms: Optional[int],
                  tools_called: List[str]):
    """One SocratesSpend row for one answer; then, when the answer used the
    web, the budget alerts. The caller swallows any exception: a ledger
    failure must not turn a delivered answer into an error."""
    from core.models import SocratesSpend
    token_cost, search_cost, priced = meter.cost(model)
    row = SocratesSpend.objects.create(
        user=user if getattr(user, 'pk', None) else None,
        tier=tier or '', source=source or 'chat', company_id=company_id,
        question=(question or '')[:300], model=model, outcome=outcome,
        calls=meter.calls, uncached_input_tokens=meter.uncached_input_tokens,
        cache_write_5m_tokens=meter.cache_write_5m_tokens, cache_write_1h_tokens=meter.cache_write_1h_tokens,
        cache_read_tokens=meter.cache_read_tokens, output_tokens=meter.output_tokens,
        web_searches=meter.web_searches, web_fetches=meter.web_fetches,
        web_level=web_level or 'off', web_used=bool(meter.web_searches or meter.web_fetches),
        token_cost_usd=token_cost, search_cost_usd=search_cost, cost_usd=token_cost + search_cost,
        priced=priced, duration_ms=duration_ms, tools_called=[t for t in tools_called if t][:40],
    )
    if not priced:
        logger.warning('[SOCRATES COST] no price for model %s; add it to socrates_costs.PRICES', model)
    if row.web_used:
        try:
            check_budget_alerts()
        except Exception:  # noqa: BLE001
            logger.exception('[SOCRATES COST] budget alert check failed')
    return row


def check_budget_alerts(now=None) -> List[str]:
    """Mail the superusers the first time today's or this month's web spend
    crosses step_down_pct and 100% of its budget. One mail per crossing
    (core.notifications.mail_recipients_once); an answer that jumps past
    both thresholds sends the 100% one only. Returns the alerts sent."""
    from django.conf import settings
    from django.core.cache import cache

    from core.models import SocratesCostSettings
    from core.notifications import mail_recipients_once

    cfg = SocratesCostSettings.load()
    spend = web_spend(now)
    day, month = period_starts(now)
    page = getattr(settings, 'SITE_URL', 'https://juniorminingintelligence.com').rstrip('/') + ADMIN_PATH
    sent = []
    periods = (
        ('day', 'daily', spend['day'], cfg.daily_budget_usd, day.date().isoformat(), 26 * 3600,
         'until midnight Toronto time'),
        ('month', 'monthly', spend['month'], cfg.monthly_budget_usd, month.strftime('%Y-%m'), 32 * 86400,
         'until the 1st of next month'),
    )
    for period, label, spent, budget, stamp, ttl, until in periods:
        pct = _pct(spent, budget)
        if pct >= 100:
            level = 100
        elif pct >= cfg.step_down_pct:
            level = cfg.step_down_pct
        else:
            continue
        key = ALERT_KEY.format(period=period, stamp=stamp, level=level)
        if level == 100:
            subject = (f"Socrates web tools are off {until}: the {label} budget of "
                       f"${budget} is used up")
            effect = (f"Socrates now answers without web search and fetch {until}, "
                      "from the platform's own data only.")
        else:
            subject = (f"Socrates web tools: {level}% of the {label} budget used "
                       f"(${spent:.2f} of ${budget})")
            effect = (f"Each answer now gets {cfg.reduced_searches} web search(es) and "
                      f"{cfg.reduced_fetches} fetch(es) instead of {cfg.max_searches} and "
                      f"{cfg.max_fetches}. At 100% the web tools switch off {until}.")
        text = (
            f"{subject}.\n\n"
            f"{effect}\n\n"
            f"Web spend today: ${spend['day']:.2f} of ${cfg.daily_budget_usd} a day\n"
            f"Web spend this month: ${spend['month']:.2f} of ${cfg.monthly_budget_usd} a month\n\n"
            f"Raise the budget, limit who gets the web tools or turn them off at {page}\n"
            "(the change applies to the next question). SOCRATES_WEB_TOOLS=0 in the "
            "server .env plus a gunicorn reload turns them off outright."
        )
        if mail_recipients_once(key, ttl, subject, text, '[SOCRATES COST]'):
            sent.append(key)
        if level == 100:
            # The step-down mail would only repeat what this one said.
            cache.add(ALERT_KEY.format(period=period, stamp=stamp, level=cfg.step_down_pct), 1, ttl)
    return sent


# ---------------------------------------------------------------------------
# The numbers (admin page, Monday mail)
# ---------------------------------------------------------------------------

def _money(value) -> float:
    return round(float(value or 0), 4)


def _window(qs) -> Dict[str, Any]:
    agg = qs.aggregate(
        answers=Count('id'), cost=Sum('cost_usd'), search_cost=Sum('search_cost_usd'),
        web_answers=Count('id', filter=Q(web_used=True)), web_cost=Sum('cost_usd', filter=Q(web_used=True)),
        searches=Sum('web_searches'), fetches=Sum('web_fetches'),
    )
    return {
        'answers': agg['answers'] or 0, 'cost': _money(agg['cost']),
        'web_answers': agg['web_answers'] or 0, 'web_cost': _money(agg['web_cost']),
        'search_cost': _money(agg['search_cost']),
        'searches': agg['searches'] or 0, 'fetches': agg['fetches'] or 0,
    }


def cost_summary(now=None) -> Dict[str, Any]:
    """Today, the last 7 days and this month (Toronto), a month-end
    projection, per-answer averages with and without the web, the last 14
    days, and the 10 most expensive answers of the last 30 days."""
    import calendar
    from zoneinfo import ZoneInfo

    from django.conf import settings
    from django.db.models.functions import TruncDate

    from core.models import SocratesCostSettings, SocratesSpend

    now = now or timezone.now()
    day, month = period_starts(now)
    local = timezone.localtime(now)
    rows = SocratesSpend.objects.all()
    today = _window(rows.filter(created_at__gte=day))
    week = _window(rows.filter(created_at__gte=day - timedelta(days=6)))
    mtd = _window(rows.filter(created_at__gte=month))

    days_in_month = calendar.monthrange(local.year, local.month)[1]
    elapsed = (local - month).total_seconds() / 86400
    factor = days_in_month / elapsed if elapsed >= 1 else None  # one day of data at least

    thirty = rows.filter(created_at__gte=now - timedelta(days=30))
    # What a question costs: a preset check's hundred answers in one sitting
    # would otherwise be most of the sample.
    asked = thirty.exclude(source=PRESET_SOURCE)
    checks = rows.filter(source=PRESET_SOURCE)
    check_mtd = _window(checks.filter(created_at__gte=month))

    def avg(qs):
        agg = qs.aggregate(n=Count('id'), cost=Sum('cost_usd'), read=Sum('cache_read_tokens'),
                           fresh=Sum('uncached_input_tokens'), w5=Sum('cache_write_5m_tokens'),
                           w1=Sum('cache_write_1h_tokens'), out=Sum('output_tokens'))
        n = agg['n'] or 0
        prompt = sum(agg[k] or 0 for k in ('read', 'fresh', 'w5', 'w1'))
        return {
            'answers': n,
            'avg_cost': _money((agg['cost'] or 0) / n) if n else 0.0,
            'avg_prompt_tokens': round(prompt / n) if n else 0,
            'avg_output_tokens': round((agg['out'] or 0) / n) if n else 0,
            'cache_read_share': round(100 * (agg['read'] or 0) / prompt, 1) if prompt else None,
        }

    tz = ZoneInfo(settings.TIME_ZONE)
    by_day = {
        r['d'].isoformat(): r for r in
        rows.filter(created_at__gte=day - timedelta(days=13))
        .annotate(d=TruncDate('created_at', tzinfo=tz)).values('d')
        .annotate(answers=Count('id'), cost=Sum('cost_usd'), web_answers=Count('id', filter=Q(web_used=True)),
                  web_cost=Sum('cost_usd', filter=Q(web_used=True)), searches=Sum('web_searches'))
        .order_by('d')
    }
    series = []
    for i in range(13, -1, -1):
        d = (day - timedelta(days=i)).date().isoformat()
        r = by_day.get(d) or {}
        series.append({'date': d, 'answers': r.get('answers') or 0, 'cost': _money(r.get('cost')),
                       'web_answers': r.get('web_answers') or 0, 'web_cost': _money(r.get('web_cost')),
                       'searches': r.get('searches') or 0})

    top = [{
        'id': r.id, 'when': r.created_at.isoformat(), 'question': r.question,
        'user': (r.user.email or r.user.username) if r.user_id else '', 'tier': r.tier, 'source': r.source,
        'cost': _money(r.cost_usd), 'searches': r.web_searches, 'fetches': r.web_fetches,
        'calls': r.calls, 'outcome': r.outcome, 'priced': r.priced,
        'tools': list(dict.fromkeys(r.tools_called or [])),
    } for r in thirty.select_related('user').order_by('-cost_usd')[:10]]

    cfg = SocratesCostSettings.load()
    state = budget_state(cfg, web_spend(now))
    return {
        'generated_at': now.isoformat(),
        'today': today, 'last_7_days': week, 'month_to_date': mtd,
        # The pace of the questions, plus what a preset check has cost so far:
        # a one-off run multiplied by the days left would not be a projection.
        'projected_month': ({'cost': _money((mtd['cost'] - check_mtd['cost']) * factor + check_mtd['cost']),
                             'web_cost': _money((mtd['web_cost'] - check_mtd['web_cost']) * factor
                                                + check_mtd['web_cost'])}
                            if factor else None),
        'with_web': avg(asked.filter(web_used=True)),
        'without_web': avg(asked.filter(web_used=False)),
        # In the totals above; outside the web budget and the averages.
        'preset_checks': {'month_to_date': check_mtd,
                          'last_30_days': _window(checks.filter(created_at__gte=now - timedelta(days=30)))},
        'by_day': series,
        'most_expensive': top,
        'unpriced_answers': thirty.filter(priced=False).count(),
        'governor': state,
        'master_switch': _master_switch(),
    }


def _master_switch() -> bool:
    from claude_integration.client_optimized import web_tools_enabled
    return web_tools_enabled()


def settings_dict(cfg) -> Dict[str, Any]:
    return {
        'web_access': cfg.web_access,
        'web_access_choices': [{'value': v, 'label': lbl} for v, lbl in cfg.ACCESS_CHOICES],
        'max_searches': cfg.max_searches, 'max_fetches': cfg.max_fetches,
        'reduced_searches': cfg.reduced_searches, 'reduced_fetches': cfg.reduced_fetches,
        'daily_budget_usd': float(cfg.daily_budget_usd), 'monthly_budget_usd': float(cfg.monthly_budget_usd),
        'step_down_pct': cfg.step_down_pct,
        'updated_at': cfg.updated_at.isoformat() if cfg.updated_at else None,
        'updated_by': ((cfg.updated_by.email or cfg.updated_by.username) if cfg.updated_by_id else None),
    }


def render_cost_lines(summary: Optional[Dict[str, Any]], anthropic: Optional[Dict[str, Any]] = None) -> List[str]:
    """The Monday mail's cost section."""
    if not summary:
        return []
    w, m, g = summary['last_7_days'], summary['month_to_date'], summary['governor']
    lines = ['', 'Cost (USD, from the API usage of every answer):',
             f"  Last 7 days: ${w['cost']:.2f} over {w['answers']} answers; with the web "
             f"${w['web_cost']:.2f} over {w['web_answers']} ({w['searches']} searches, {w['fetches']} fetches)",
             f"  This month: ${m['cost']:.2f}, of which web ${m['web_cost']:.2f}"]
    if summary.get('projected_month'):
        p = summary['projected_month']
        lines.append(f"  Month-end at this pace: ${p['cost']:.2f}, of which web ${p['web_cost']:.2f}")
    ww, wo = summary['with_web'], summary['without_web']
    lines.append(f"  Average answer (30 days): ${ww['avg_cost']:.3f} with the web, ${wo['avg_cost']:.3f} without")
    pc = (summary.get('preset_checks') or {}).get('month_to_date') or {}
    if pc.get('answers'):
        lines.append(f"  Preset checks this month: ${pc['cost']:.2f} over {pc['answers']} answers "
                     f"(in the totals; not counted toward the web budget or the averages)")
    day_pct = '–' if g['day_pct'] is None else f"{g['day_pct']}%"
    month_pct = '–' if g['month_pct'] is None else f"{g['month_pct']}%"
    lines.append(f"  Web budget used: {day_pct} today, {month_pct} this month; "
                 f"governor {g['level']}{' (' + g['reason'] + ')' if g['reason'] else ''}")
    if not summary.get('master_switch'):
        lines.append('  SOCRATES_WEB_TOOLS is off in .env: no answer gets the web tools.')
    if anthropic:
        if anthropic.get('available') and not anthropic.get('compared_days'):
            lines.append("  Anthropic's bill: no complete UTC day with ledger rows to compare yet")
            lines.append(f"  Whole Anthropic account, last 30 days: ${anthropic['org_30d']:.2f}")
        elif anthropic.get('available'):
            lines.append(f"  Anthropic's bill, last {anthropic['compared_days']} complete UTC days: "
                         f"${anthropic['anthropic_socrates']:.2f} for {anthropic['model']} against "
                         f"${anthropic['ledger_socrates']:.2f} in our ledger"
                         + (f" ({anthropic['difference_pct']:+.1f}%)" if anthropic.get('difference_pct') is not None
                            else ''))
            lines.append(f"  Whole Anthropic account, last 30 days: ${anthropic['org_30d']:.2f}")
        else:
            lines.append(f"  Anthropic's bill: not checked ({anthropic.get('reason') or anthropic.get('error')})")
    return lines

"""A metal whose newest price is old (2026-12-06).

Nickel, lithium, cobalt, rare earths and uranium had no price for three weeks
after Trading Economics put its table behind a bot challenge on 2026-11-12:
the weekday task logged "row not found" every day, /metals and Socrates showed
November 12's prices, and nothing said so. This reads each tracked metal's
newest `MetalPrice` and names the ones more than `STALE_WEEKDAYS` weekdays
behind; the base-metals task mails the report recipients once a week per metal
while one stays stale.

A metal is tracked while it has had a price in the last `TRACKED_DAYS` days, so a
metal retired on purpose stops alarming, and a metal that went stale less than
that long ago still does.
"""
import logging
from datetime import date, timedelta
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

STALE_WEEKDAYS = 3          # newest price older than this many weekdays
TRACKED_DAYS = 120          # a metal with no price at all in this many days is retired
REMIND_DAYS = 7             # one mail a week per stale metal
CACHE_KEY = 'metal-stale-alert:{metal}'


def weekdays_between(start: date, end: date) -> int:
    """Weekdays after `start` up to and including `end` (0 when end <= start)."""
    n, day = 0, start
    while day < end:
        day += timedelta(days=1)
        if day.weekday() < 5:
            n += 1
    return n


def stale_metals(today: Optional[date] = None) -> List[Dict]:
    """[{'metal', 'name', 'last_date', 'weekdays', 'source'}], stalest first."""
    from django.db.models import Max
    from django.utils import timezone

    from core.models import MetalPrice
    from core.trading_calendar import today_et

    today = today or today_et()
    names = dict(MetalPrice.METAL_CHOICES)
    since = timezone.now() - timedelta(days=TRACKED_DAYS)
    out = []
    for row in (MetalPrice.objects.filter(scraped_at__gte=since).values('metal')
                .annotate(latest=Max('scraped_at')).order_by()):
        last = timezone.localtime(row['latest']).date()
        behind = weekdays_between(last, today)
        if behind > STALE_WEEKDAYS:
            source = (MetalPrice.objects.filter(metal=row['metal']).order_by('-scraped_at')
                      .values_list('source', flat=True).first())
            out.append({'metal': row['metal'], 'name': names.get(row['metal'], row['metal']),
                        'last_date': last, 'weekdays': behind, 'source': source or ''})
    return sorted(out, key=lambda r: -r['weekdays'])


def alert_stale_metals(today: Optional[date] = None, send=None) -> List[Dict]:
    """Mail the report recipients about the stale metals not mailed in the last
    `REMIND_DAYS` days; returns those mailed. Never raises: a check that fails
    must not fail the price task."""
    try:
        from django.core.cache import cache

        from core.email_service import EmailService
        send = send or EmailService.send_admin_notice
        stale = stale_metals(today)
        due = [r for r in stale if cache.get(CACHE_KEY.format(metal=r['metal'])) is None]
        if not due:
            return []
        lines = [f"- {r['name']} ({r['metal']}): newest price {r['last_date']}, {r['weekdays']} weekdays ago"
                 f"{' (' + r['source'] + ')' if r['source'] else ''}" for r in due]
        text = ("These metals have no recent price on file, so /metals, the weekly report and Socrates are "
                "showing an old figure:\n\n" + '\n'.join(lines) +
                "\n\nThe weekday task is fetch_base_metals_prices_task (copper from Yahoo, nickel from "
                "Westmetall, the rest from Trading Economics, whose table has been behind a bot challenge "
                "since 2026-11-12). One mail a week per metal while it stays stale.")
        if send(f"Metal prices are stale: {', '.join(r['name'] for r in due)}", text):
            for r in due:
                cache.set(CACHE_KEY.format(metal=r['metal']), 1, REMIND_DAYS * 86400)
            return due
        return []
    except Exception:  # noqa: BLE001
        logger.exception('[METALS] stale-metal check failed')
        return []

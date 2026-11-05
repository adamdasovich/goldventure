"""
The gate every export passes, the ExportLog rows it writes, and the abuse
alerts. Design: docs/DATA_EXPORTS.md §2.5; numbers: settings.EXPORT_LIMITS.

Order: suspended -> daily maximum -> monthly maximum -> full-text budget ->
burst (DRF throttle) -> one export in flight. The maximums come before the
throttle so a capped user's retries are told the maximum, not "too many a
minute", and do not spend the throttle's budget. Each refusal is a logged
ExportLog row with its status, so the counts, the alerts and the admin view
see refusals beside downloads. Staff and superusers are logged and never
limited.

The one-export lock holds the ExportLog id of the export that owns it
(hold()), and finish() deletes it only while it still holds that id: a
stream that outlived the lock's expiry must not free the next export's.

Counts come from ExportLog, not the cache, so a cache flush cannot reset
anyone's day. Days are Toronto days (settings.TIME_ZONE).

Alerts mail the superusers through core.notifications.mail_recipients_once,
at most once per rule per user (per IP for the shared-IP rule) per 24 hours,
from a Celery task (core/tasks_exports.py) so the mail never holds up the
request. An alert failing never fails the download.
"""

import ipaddress
import logging
import math
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from core.models import ExportLog, ExportSuspension
from core.security_utils import get_client_ip

logger = logging.getLogger(__name__)

ALERT_TTL = 24 * 3600
# A request counts toward the maximums from the moment it is admitted: an
# export still streaming ('running') as well as one served ('ok').
COUNTED = ('ok', 'running')
# A 'running' row this old lost its process (a worker recycled or killed
# mid-stream) and will never settle; cleanup_stuck_jobs_task closes it.
STALE_SECONDS = 3600
STALE_DETAIL = 'Stopped without finishing: the server process ended mid-export.'

RULES = {
    'maximum': 'Hit the download maximum',
    'hammering': 'Repeated burst refusals',
    'whole_database': 'Whole-database pull',
    'new_account': 'New account, heavy use',
    'shared_ip': 'Several accounts on one IP',
}


def limits():
    return settings.EXPORT_LIMITS


def exempt(user):
    return bool(user.is_staff or user.is_superuser)


class ExportBurstThrottle(UserRateThrottle):
    """Per-user exports a minute. Called by hand from admit(), not through
    throttle_classes, so a refusal is logged like the others."""
    scope = 'export_burst'

    def get_rate(self):
        return f"{limits()['burst_per_minute']}/min"


# --- time ---------------------------------------------------------------------

def day_start(now=None):
    local = timezone.localtime(now or timezone.now())
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def month_start(now=None):
    return day_start(now).replace(day=1)


def _seconds_until(moment, now=None):
    # Timestamps, not datetime subtraction: two datetimes sharing the Toronto
    # tzinfo subtract as wall clocks, an hour out across a DST change.
    return max(1, math.ceil(moment.timestamp() - (now or timezone.now()).timestamp()))


def _next_month(now=None):
    start = month_start(now)
    return (start + timedelta(days=32)).replace(day=1)


# --- usage ----------------------------------------------------------------------

def usage(user, now=None):
    """Served files today / this month / full-text today. Tool pings count."""
    d0, m0 = day_start(now), month_start(now)
    agg = (ExportLog.objects.filter(user=user, status__in=COUNTED, started_at__gte=min(d0, m0))
           .aggregate(month=Count('id', filter=Q(started_at__gte=m0)),
                      today=Count('id', filter=Q(started_at__gte=d0)),
                      fulltext_today=Count('id', filter=Q(started_at__gte=d0, full_text=True))))
    return {k: agg[k] or 0 for k in ('today', 'month', 'fulltext_today')}


def usage_json(user):
    cfg = limits()
    used = usage(user)
    suspension = ExportSuspension.objects.filter(user=user).first()
    active = bool(suspension and suspension.is_active())
    return {
        'today': used['today'], 'daily_max': cfg['daily_files'],
        'month': used['month'], 'monthly_max': cfg['monthly_files'],
        'fulltext_today': used['fulltext_today'], 'fulltext_daily_max': cfg['fulltext_daily'],
        'burst_per_minute': cfg['burst_per_minute'],
        'exempt': exempt(user),
        'suspended': active,
        'suspended_until': suspension.until if active else None,
    }


# --- log ------------------------------------------------------------------------

def _ip(request):
    try:
        return str(ipaddress.ip_address(get_client_ip(request)))
    except ValueError:
        return None


def _base(request, export_key, filters, filtered, full_text):
    return dict(user=request.user, export_key=export_key, filters=filters, filtered=filtered,
                full_text=full_text, ip=_ip(request),
                user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:300])


def record(request, export_key, filters=None, filtered=False, full_text=False, **fields):
    """An ExportLog row for a request that passed the gate, 'running' until
    finish() settles it."""
    fields.setdefault('status', 'running')
    return ExportLog.objects.create(**_base(request, export_key, filters or {}, filtered, full_text), **fields)


def settle_stale(now=None):
    """Close the 'running' rows whose process died, as errors (which count
    toward no maximum). Returns how many."""
    now = now or timezone.now()
    return (ExportLog.objects
            .filter(status='running', started_at__lt=now - timedelta(seconds=STALE_SECONDS))
            .update(status='error', detail=STALE_DETAIL, finished_at=now))


def lock_key(user):
    return f'export-busy:{user.pk}'


def hold(log):
    """Make the lock admit() took this export's: its value becomes the log id."""
    if not exempt(log.user):
        cache.set(lock_key(log.user), log.pk, limits()['lock_seconds'])


def release(log):
    """Free the lock if this export still owns it. After the lock expired a
    later export may hold it; deleting that one would admit a third."""
    key = lock_key(log.user)
    if cache.get(key) == log.pk:
        cache.delete(key)


def give_back(user):
    """Free the lock admit() took for an export that never got its row
    (record() or hold() raised), which would otherwise refuse the user's
    next export as busy until it expired. admit()'s value is 0; never
    raises, so the caller's own error is the one reported."""
    if exempt(user):
        return
    key = lock_key(user)
    try:
        if cache.get(key) == 0:
            cache.delete(key)
    except Exception:
        logger.exception('Could not free the export lock of user %s', user.pk)


def _refuse(base, status, code, message, http=429, retry_after=None):
    log = ExportLog.objects.create(**base, status=status, detail=message[:200], finished_at=timezone.now())
    after(log)
    response = Response({'error': message, 'code': code, 'retry_after': retry_after}, status=http)
    if retry_after:
        response['Retry-After'] = str(retry_after)
    return response


def admit(request, export_key, filters=None, filtered=False, full_text=False, lock=True):
    """None when the export may run (holding the user's lock when `lock`),
    else the refusal Response, already logged."""
    user = request.user
    if exempt(user):
        return None
    cfg = limits()
    base = _base(request, export_key, filters or {}, filtered, full_text)

    suspension = ExportSuspension.objects.filter(user=user).first()
    if suspension and suspension.is_active():
        until = (f' until {timezone.localtime(suspension.until):%Y-%m-%d %H:%M} ET'
                 if suspension.until else '')
        return _refuse(base, 'blocked', 'exports_suspended',
                       f'Exports are suspended on this account{until}. '
                       'Write to us if you think this is a mistake.', http=403)

    used = usage(user)
    if used['today'] >= cfg['daily_files']:
        return _refuse(base, 'capped', 'export_daily_max',
                       f"You have reached today's maximum of {cfg['daily_files']} exports. "
                       'It resets at midnight Eastern.',
                       retry_after=_seconds_until(day_start() + timedelta(days=1)))
    if used['month'] >= cfg['monthly_files']:
        return _refuse(base, 'capped', 'export_monthly_max',
                       f"You have reached this month's maximum of {cfg['monthly_files']} exports. "
                       'It resets on the 1st.',
                       retry_after=_seconds_until(_next_month()))
    if full_text and used['fulltext_today'] >= cfg['fulltext_daily']:
        return _refuse(base, 'capped', 'export_fulltext_max',
                       f"You have reached today's maximum of {cfg['fulltext_daily']} full-text "
                       'release files. Exports without full text are still available.',
                       retry_after=_seconds_until(day_start() + timedelta(days=1)))

    throttle = ExportBurstThrottle()
    if not throttle.allow_request(request, None):
        wait = math.ceil(throttle.wait() or 60)
        return _refuse(base, 'throttled', 'export_burst',
                       f'Too many exports in a minute. Try again in {wait} seconds.', retry_after=wait)

    if lock and not cache.add(lock_key(user), 0, cfg['lock_seconds']):
        return _refuse(base, 'busy', 'export_busy',
                       'Another export is still running on this account. Try again when it finishes.',
                       retry_after=30)
    return None


def finish(log, *, status, rows=0, nbytes=0, duration_ms=0, detail='', release_lock=True):
    """Settle a served export's row, release the lock, run the alerts. A tool
    ping holds no lock and must not free a server export's."""
    ExportLog.objects.filter(pk=log.pk).update(
        status=status, rows=rows, bytes=nbytes, duration_ms=duration_ms,
        detail=detail[:200], finished_at=timezone.now())
    log.status, log.rows, log.bytes = status, rows, nbytes
    if release_lock:
        release(log)
    after(log)


# --- alerts -------------------------------------------------------------------

def after(log):
    """Check the abuse rules for this row. Never raises."""
    try:
        _check(log)
    except Exception:
        logger.exception('Export abuse check failed for log %s', log.pk)


def _check(log):
    user = log.user
    if exempt(user):
        return
    cfg = limits()
    now = timezone.now()
    day_ago = now - timedelta(hours=24)
    fired = []
    if log.status == 'capped':
        fired.append(('maximum', f'user:{user.pk}'))
    elif log.status == 'throttled':
        recent = ExportLog.objects.filter(user=user, status='throttled',
                                          started_at__gte=now - timedelta(hours=1)).count()
        if recent >= cfg['alert_burst_refusals_per_hour']:
            fired.append(('hammering', f'user:{user.pk}'))
    elif log.status == 'ok':
        served = ExportLog.objects.filter(user=user, status__in=COUNTED, started_at__gte=day_ago)
        unfiltered = (served.filter(filtered=False).exclude(export_key__startswith='tool:')
                      .values('export_key').distinct().count())
        if unfiltered >= cfg['alert_unfiltered_exports_per_day']:
            fired.append(('whole_database', f'user:{user.pk}'))
        if (user.date_joined >= now - timedelta(hours=cfg['alert_new_account_hours'])
                and served.count() >= cfg['alert_new_account_files']):
            fired.append(('new_account', f'user:{user.pk}'))
        if log.ip:
            # Staff are left out, as in dashboard.flags(): the owner testing
            # from home is not a shared account.
            accounts = (ExportLog.objects.filter(ip=log.ip, status__in=COUNTED, started_at__gte=day_ago)
                        .exclude(user__is_staff=True).exclude(user__is_superuser=True)
                        .values('user').distinct().count())
            if accounts >= cfg['alert_shared_ip_accounts']:
                fired.append(('shared_ip', f'ip:{log.ip}'))
    for rule, who in fired:
        _mail(rule, who, log)


def _alert_text(rule, log):
    user = log.user
    now = timezone.now()
    day_ago = now - timedelta(hours=24)
    age = now - user.date_joined
    rows = (ExportLog.objects.filter(user=user, started_at__gte=day_ago).order_by()
            .values('export_key', 'status').annotate(n=Count('id'), rows=Sum('rows'), nbytes=Sum('bytes'))
            .order_by('export_key', 'status'))
    lines = [f'  {r["export_key"]:<28} {r["status"]:<10} {r["n"]:>4} file(s) '
             f'{r["rows"] or 0:>8} rows {(r["nbytes"] or 0) / 1048576:7.2f} MB' for r in rows]
    accounts_on_ip = ''
    if log.ip:
        others = (ExportLog.objects.filter(ip=log.ip, started_at__gte=day_ago)
                  .exclude(user=user).values_list('user__email', flat=True).distinct())
        accounts_on_ip = ', '.join(sorted(set(others))[:10]) or 'none'
    site = settings.SITE_URL.rstrip('/')
    return '\n'.join([
        f'Rule: {RULES[rule]}',
        '',
        f'User: {user.email} (id {user.pk})',
        f'Joined: {timezone.localtime(user.date_joined):%Y-%m-%d %H:%M} ET '
        f'({age.days} d {age.seconds // 3600} h ago)',
        f'IP: {log.ip or "unknown"}; other accounts exporting from it in 24 h: {accounts_on_ip or "n/a"}',
        f'User agent: {log.user_agent or "unknown"}',
        f'Latest request: {log.export_key} ({log.get_status_display()})',
        '',
        'Last 24 hours:',
        *(lines or ['  nothing logged']),
        '',
        f'Dashboard (logs, suspend): {site}/admin/data-exports?user={user.pk}',
        f'Django admin: {site}/admin/core/exportlog/?user__id__exact={user.pk}',
        '',
        f'Limits now: {limits()}',
        f'This alert is sent at most once every {ALERT_TTL // 3600} hours per rule and user.',
    ])


def alert_key(rule, who):
    return f'export-alert:{rule}:{who}'


def _mail(rule, who, log):
    """Queue the alert (core/tasks_exports.py). A rule already mailed in the
    last 24 h queues nothing: every capped retry would otherwise add a task."""
    if cache.get(alert_key(rule, who)) is not None:
        return
    from core.tasks_exports import send_export_alert_task

    send_export_alert_task.apply_async(args=[rule, who, log.pk], ignore_result=True)


def deliver(rule, who, log):
    """Send one alert (from the task). mail_recipients_once sends at most one
    per key per ALERT_TTL however many tasks were queued."""
    from core.notifications import mail_recipients_once

    mail_recipients_once(alert_key(rule, who), ALERT_TTL,
                         f'Data exports: {RULES[rule]} ({log.user.email})',
                         _alert_text(rule, log), f'Export alert {rule}:')

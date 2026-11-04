"""
The numbers behind the superuser exports dashboard (docs/DATA_EXPORTS.md §4).

Everything reads ExportLog; days and hours are Toronto's (settings.TIME_ZONE).
`flags()` re-evaluates the five alert rules of limits.py over the last 24
hours with the same thresholds, so the dashboard shows who would be (or was)
mailed about, whether or not the mail went: an alert mails once a day, the
dashboard shows the state now.
"""

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate, TruncHour
from django.utils import timezone

from core.models import ExportLog, ExportSuspension

from . import catalog
from .limits import RULES, day_start, limits

REFUSED = ('throttled', 'busy', 'capped', 'blocked')
TOP_USERS = 50


def _tz():
    return ZoneInfo(settings.TIME_ZONE)


def _pctl(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(p * (len(ordered) - 1))))]


def person(user):
    name = f'{user.first_name} {user.last_name}'.strip()
    return {'id': user.id, 'email': user.email, 'name': name or user.username,
            'joined': user.date_joined, 'is_staff': bool(user.is_staff or user.is_superuser)}


def _totals(qs):
    agg = qs.aggregate(
        served=Count('id', filter=Q(status='ok')),
        refused=Count('id', filter=Q(status__in=REFUSED)),
        errors=Count('id', filter=Q(status='error')),
        users=Count('user', distinct=True, filter=Q(status='ok')),
        rows=Sum('rows', filter=Q(status='ok')),
        bytes=Sum('bytes', filter=Q(status='ok')),
        busy_ms=Sum('duration_ms', filter=Q(status='ok')),
    )
    return {k: v or 0 for k, v in agg.items()}


def _active_suspensions(now):
    return {s.user_id: s for s in ExportSuspension.objects.select_related('user', 'created_by')
            if s.is_active(now)}


def suspension_json(s):
    return {'user': person(s.user), 'until': s.until, 'reason': s.reason,
            'created_by': s.created_by.email if s.created_by else None, 'created_at': s.created_at}


def summary(days):
    tz = _tz()
    now = timezone.now()
    today = day_start(now)
    since = today - timedelta(days=days - 1)
    window = ExportLog.objects.filter(started_at__gte=since)
    cfg = limits()

    totals = {
        'today': _totals(ExportLog.objects.filter(started_at__gte=today)),
        'last_7_days': _totals(ExportLog.objects.filter(started_at__gte=today - timedelta(days=6))),
        'window': _totals(window),
    }

    per_day = {r['day']: r for r in (
        window.annotate(day=TruncDate('started_at', tzinfo=tz)).order_by().values('day')
        .annotate(served=Count('id', filter=Q(status='ok')),
                  refused=Count('id', filter=Q(status__in=REFUSED)),
                  errors=Count('id', filter=Q(status='error')),
                  users=Count('user', distinct=True, filter=Q(status='ok')),
                  bytes=Sum('bytes', filter=Q(status='ok'))))}
    first_day = timezone.localtime(since).date()
    daily = []
    for i in range(days):
        d = first_day + timedelta(days=i)
        r = per_day.get(d, {})
        daily.append({'date': d, 'served': r.get('served', 0), 'refused': r.get('refused', 0),
                      'errors': r.get('errors', 0), 'users': r.get('users', 0), 'bytes': r.get('bytes') or 0})

    this_hour = timezone.localtime(now).replace(minute=0, second=0, microsecond=0)
    per_hour = {}
    for r in (ExportLog.objects.filter(started_at__gte=this_hour - timedelta(hours=23))
              .annotate(hour=TruncHour('started_at', tzinfo=tz)).order_by().values('hour')
              .annotate(served=Count('id', filter=Q(status='ok')),
                        refused=Count('id', filter=Q(status__in=REFUSED)))):
        per_hour[r['hour'].astimezone(tz).replace(tzinfo=None)] = r
    hourly = []
    for i in range(24):
        h = (this_hour - timedelta(hours=23 - i)).replace(tzinfo=None)
        r = per_hour.get(h, {})
        hourly.append({'hour': h.isoformat(timespec='minutes'), 'served': r.get('served', 0),
                       'refused': r.get('refused', 0)})

    in_flight = (ExportLog.objects
                 .filter(status='ok', finished_at__isnull=True,
                         started_at__gte=now - timedelta(seconds=cfg['lock_seconds']))
                 .select_related('user').order_by('started_at'))
    live = [{'id': log.id, 'user': person(log.user), 'export_key': log.export_key,
             'title': catalog.title_for(log.export_key), 'started_at': log.started_at,
             'running_s': int((now - log.started_at).total_seconds())} for log in in_flight]

    # One pass over the window for the per-export and per-user tables.
    keys = defaultdict(lambda: {'served': 0, 'users': set(), 'rows': 0, 'bytes': 0, 'ms': [],
                                'refused': 0, 'errors': 0})
    users = defaultdict(lambda: {'served': 0, 'today': 0, 'refused': 0, 'errors': 0, 'rows': 0,
                                 'bytes': 0, 'last_at': None, 'ips': set(), 'keys': Counter()})
    for key, status, uid, rows, nbytes, ms, at, ip in window.values_list(
            'export_key', 'status', 'user_id', 'rows', 'bytes', 'duration_ms', 'started_at', 'ip').iterator():
        k, u = keys[key], users[uid]
        if status == 'ok':
            k['served'] += 1
            k['users'].add(uid)
            k['rows'] += rows
            k['bytes'] += nbytes
            if not key.startswith('tool:'):
                k['ms'].append(ms)
            u['served'] += 1
            u['today'] += at >= today
            u['rows'] += rows
            u['bytes'] += nbytes
            u['keys'][key] += 1
        elif status == 'error':
            k['errors'] += 1
            u['errors'] += 1
        else:
            k['refused'] += 1
            u['refused'] += 1
        if ip:
            u['ips'].add(ip)
        if u['last_at'] is None or at > u['last_at']:
            u['last_at'] = at

    served_total = sum(k['served'] for k in keys.values()) or 1
    exports = sorted(({
        'export_key': key, 'title': catalog.title_for(key), 'served': k['served'], 'users': len(k['users']),
        'rows': k['rows'], 'bytes': k['bytes'], 'avg_ms': round(sum(k['ms']) / len(k['ms'])) if k['ms'] else None,
        'p95_ms': _pctl(k['ms'], 0.95), 'max_ms': max(k['ms']) if k['ms'] else None,
        'refused': k['refused'], 'errors': k['errors'], 'share': round(k['served'] / served_total, 4),
    } for key, k in keys.items()), key=lambda e: (-e['served'], e['export_key']))

    suspensions = _active_suspensions(now)
    ranked = sorted(users.items(), key=lambda kv: (-kv[1]['served'], -kv[1]['refused']))[:TOP_USERS]
    people = {u.id: u for u in get_user_model().objects.filter(id__in=[uid for uid, _ in ranked])}
    flagged = defaultdict(list)
    flag_rows = flags(now)
    for f in flag_rows:
        for uid in f['user_ids']:
            flagged[uid].append(f['rule'])
    user_rows = []
    for uid, u in ranked:
        if uid not in people:
            continue
        s = suspensions.get(uid)
        user_rows.append({
            **person(people[uid]), 'served': u['served'], 'today': u['today'], 'refused': u['refused'],
            'errors': u['errors'], 'rows': u['rows'], 'bytes': u['bytes'], 'last_at': u['last_at'],
            'ips': len(u['ips']), 'top_exports': [catalog.title_for(k) for k, _ in u['keys'].most_common(3)],
            'suspended_until': s.until if s else None, 'suspended': bool(s), 'flags': flagged.get(uid, []),
        })

    from core.resource_guard import snapshot
    slowest = (window.filter(status='ok').exclude(export_key__startswith='tool:')
               .select_related('user').order_by('-duration_ms')[:10])
    return {
        'now': now, 'days': days, 'since': since,
        'totals': totals, 'daily': daily, 'hourly': hourly,
        'live': live, 'last_15_min': ExportLog.objects.filter(started_at__gte=now - timedelta(minutes=15)).count(),
        'exports': exports, 'users': user_rows, 'flags': [{k: v for k, v in f.items() if k != 'user_ids'}
                                                          for f in flag_rows],
        'resources': {
            'host': snapshot(),
            'busy_ms_today': totals['today']['busy_ms'],
            'busy_ms_window': totals['window']['busy_ms'],
            'slowest': [{'id': log.id, 'export_key': log.export_key, 'title': catalog.title_for(log.export_key),
                         'user': log.user.email, 'rows': log.rows, 'bytes': log.bytes,
                         'duration_ms': log.duration_ms, 'started_at': log.started_at} for log in slowest],
            'in_flight': len(live),
        },
        'suspensions': [suspension_json(s) for s in suspensions.values()],
        'limits': cfg,
        'catalog': [{'key': e.key, 'title': e.title} for e in catalog.EXPORTS + catalog.STAFF_EXPORTS],
    }


def _max_in_window(times, seconds):
    """Most events inside any rolling window of `seconds`."""
    best = 0
    for i, t in enumerate(times):
        j = bisect_left(times, t - timedelta(seconds=seconds), 0, i)
        best = max(best, i - j + 1)
    return best


def flags(now=None):
    """The five alert rules over the last 24 hours, as rows for the dashboard."""
    now = now or timezone.now()
    cfg = limits()
    day_ago = now - timedelta(hours=24)
    logs = list(ExportLog.objects.filter(started_at__gte=day_ago)
                .values_list('user_id', 'status', 'export_key', 'filtered', 'ip', 'started_at')
                .order_by('started_at'))
    User = get_user_model()
    exempt = set(User.objects.filter(Q(is_staff=True) | Q(is_superuser=True)).values_list('id', flat=True))

    capped, throttled = Counter(), defaultdict(list)
    unfiltered, served = defaultdict(set), Counter()
    ip_users = defaultdict(set)
    for uid, status, key, filtered, ip, at in logs:
        if uid in exempt:
            continue
        if status == 'capped':
            capped[uid] += 1
        elif status == 'throttled':
            throttled[uid].append(at)
        elif status == 'ok':
            served[uid] += 1
            if not filtered and not key.startswith('tool:'):
                unfiltered[uid].add(key)
            if ip:
                ip_users[ip].add(uid)

    joined = dict(User.objects.filter(id__in=set(served) | set(capped) | set(throttled))
                  .values_list('id', 'date_joined'))
    emails = dict(User.objects.filter(id__in=set(served) | set(capped) | set(throttled))
                  .values_list('id', 'email'))
    rows = []

    def add(rule, uids, detail, ip=None):
        rows.append({'rule': rule, 'label': RULES[rule], 'detail': detail, 'ip': ip,
                     'users': [{'id': u, 'email': emails.get(u, '')} for u in sorted(uids)],
                     'user_ids': sorted(uids)})

    for uid, n in capped.items():
        add('maximum', [uid], f'{n} refusal(s) at the daily, monthly or full-text maximum')
    for uid, times in throttled.items():
        peak = _max_in_window(times, 3600)
        if peak >= cfg['alert_burst_refusals_per_hour']:
            add('hammering', [uid], f'{peak} burst refusals within an hour')
    for uid, keys in unfiltered.items():
        if len(keys) >= cfg['alert_unfiltered_exports_per_day']:
            add('whole_database', [uid], f'{len(keys)} different exports unfiltered')
    for uid, n in served.items():
        if (joined.get(uid) and joined[uid] >= now - timedelta(hours=cfg['alert_new_account_hours'])
                and n >= cfg['alert_new_account_files']):
            add('new_account', [uid], f'{n} files from an account under {cfg["alert_new_account_hours"]} h old')
    for ip, uids in ip_users.items():
        if len(uids) >= cfg['alert_shared_ip_accounts']:
            add('shared_ip', uids, f'{len(uids)} accounts exporting from {ip}', ip=ip)
    return rows


def search_logs(params):
    """The log, filtered: q (email / username / name contains), user (id),
    export (a key, 'tool' for every tool ping), status (comma list), ip,
    since / until (YYYY-MM-DD, Toronto days), filtered (1 / 0)."""
    from datetime import date as _date, datetime as _datetime

    qs = ExportLog.objects.select_related('user').order_by('-started_at')
    q = (params.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(user__email__icontains=q) | Q(user__username__icontains=q)
                       | Q(user__first_name__icontains=q) | Q(user__last_name__icontains=q))
    if (params.get('user') or '').isdigit():
        qs = qs.filter(user_id=int(params['user']))
    export = (params.get('export') or '').strip()
    if export == 'tool':
        qs = qs.filter(export_key__startswith='tool:')
    elif export:
        qs = qs.filter(Q(export_key=export) | Q(export_key__startswith=f'{export}:'))
    statuses = [s for s in (params.get('status') or '').split(',') if s]
    if statuses:
        qs = qs.filter(status__in=statuses)
    if (params.get('ip') or '').strip():
        qs = qs.filter(ip=params['ip'].strip())
    tz = _tz()
    for name, op in (('since', 'gte'), ('until', 'lt')):
        raw = (params.get(name) or '').strip()
        if raw:
            try:
                d = _date.fromisoformat(raw)
            except ValueError:
                raise ValueError(f'{name}: expected YYYY-MM-DD')
            if op == 'lt':
                d += timedelta(days=1)
            start = timezone.make_aware(_datetime(d.year, d.month, d.day), tz)
            qs = qs.filter(**{f'started_at__{op}': start})
    if params.get('filtered') in ('0', '1'):
        qs = qs.filter(filtered=params['filtered'] == '1')
    return qs


def log_json(log):
    return {
        'id': log.id, 'started_at': log.started_at, 'finished_at': log.finished_at,
        'user': person(log.user), 'export_key': log.export_key, 'title': catalog.title_for(log.export_key),
        'filters': log.filters, 'filtered': log.filtered, 'full_text': log.full_text,
        'rows': log.rows, 'bytes': log.bytes, 'duration_ms': log.duration_ms,
        'status': log.status, 'status_label': log.get_status_display(), 'detail': log.detail,
        'ip': log.ip, 'user_agent': log.user_agent,
    }

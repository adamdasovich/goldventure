"""What a Celery restart would land on, so a deploy can wait it out.

A restart of the workers kills what they are running: `CELERY_TASK_ACKS_LATE`
redelivers the message, but a job row the task had marked `running` is left
so (NewsScrapeJob 3789, 2026-11-29, killed 39 s after the 1 PM news scrape
fired), and countdown tasks a worker held sit in Redis `unacked` for the two
hours of the visibility timeout. On 2026-12-08 a restart meant to wait out
the 11:30 ET financial finalize ran at 11:30:23 because 16:30 UTC was read
as Eastern time. The rule had been in memory for nine days.

Two readings, both made here and named in the refusal:

- the beat schedule: every crontab entry that fires in the minutes around
  now (`BEFORE_MIN` back, since a task fired a moment ago may not have
  reached a worker yet; `AFTER_MIN` ahead), matched minute by minute on the
  Toronto wall clock, which is what `CELERY_TIMEZONE` makes every crontab
  mean. Celery matches month, day of month and day of week together (AND),
  not as cron's OR, which is what the quarterly "second Friday" entries rely
  on; so does `fires_at`.
- the workers: what each holds (`inspect active`, `reserved`, `scheduled`),
  and which expected worker did not answer.

`manage.py celery_restart_check` prints both; `deploy/safe_celery_restart.sh`
restarts only when it exits 0, or with `--force`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

from celery.schedules import crontab

TORONTO = ZoneInfo('America/Toronto')

# A task fired this many minutes ago may still be in the queue or starting.
BEFORE_MIN = 2
# The owner's rule (2026-12-08): nothing due within five minutes.
AFTER_MIN = 5

# The worker units' node names (`-n` in deploy/setup-celery-queues.sh), each
# followed by @<hostname>.
WORKER_NODES = ('default', 'scrape', 'interactive')


@dataclass(frozen=True)
class DueEntry:
    name: str            # the CELERY_BEAT_SCHEDULE key
    task: str
    at: datetime         # the minute it fires, Toronto time
    minutes_from_now: float

    def describe(self) -> str:
        when = self.at.strftime('%a %H:%M ET')
        if self.minutes_from_now < 0:
            rel = f'fired {abs(self.minutes_from_now):.1f} min ago'
        else:
            rel = f'due in {self.minutes_from_now:.1f} min'
        return f'{self.name} ({self.task}) at {when}: {rel}'


def toronto(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError('a naive datetime: give the time zone (the droplet is UTC)')
    return moment.astimezone(TORONTO)


def fires_at(schedule: crontab, moment: datetime) -> bool:
    """True when `schedule` fires in the minute of `moment`, read in Toronto."""
    local = toronto(moment)
    return (
        local.month in schedule.month_of_year
        and local.day in schedule.day_of_month
        and local.isoweekday() % 7 in schedule.day_of_week  # Sunday is 0
        and local.hour in schedule.hour
        and local.minute in schedule.minute
    )


def widest_gap(schedule: crontab) -> int:
    """The most minutes between two firings within the hours it runs."""
    minutes = sorted(schedule.minute)
    if len(minutes) == 1:
        return 60
    gaps = [b - a for a, b in zip(minutes, minutes[1:])] + [60 - minutes[-1] + minutes[0]]
    return max(gaps)


def due_entries(beat_schedule: dict, now: datetime,
                before: int = BEFORE_MIN, after: int = AFTER_MIN):
    """(due, unchecked, constant) for the minutes from `before` back to `after` ahead.

    `due` lists a DueEntry per firing, soonest first; `unchecked` names the
    entries whose schedule is not a crontab (none on 2026-12-08), which this
    cannot place in time and the caller should name. `constant` names, with
    their widest gap, the entries that fire at least once in every such
    window (the worker health check, every 5 minutes): they cannot be waited
    out, so they are not counted here; one that is running when the check is
    made shows in the workers' answer.
    """
    toronto(now)  # refuses a naive time
    # Walk in UTC and read each minute in Toronto, so a DST change is the
    # zone's business, not the arithmetic's.
    start = now.astimezone(dt_timezone.utc).replace(second=0, microsecond=0)
    due, unchecked, constant = [], [], []
    for name, entry in beat_schedule.items():
        sched = entry.get('schedule')
        if not isinstance(sched, crontab):
            unchecked.append(name)
            continue
        if widest_gap(sched) <= before + after:
            constant.append((name, widest_gap(sched)))
            continue
        for k in range(-before, after + 1):
            minute = start + timedelta(minutes=k)
            offset = (minute - now).total_seconds() / 60
            if offset < -before or offset > after:
                continue
            if fires_at(sched, minute):
                due.append(DueEntry(name, entry.get('task', '?'),
                                    toronto(minute), offset))
    due.sort(key=lambda d: (d.minutes_from_now, d.name))
    return due, unchecked, constant


def _short(task_name: str) -> str:
    return task_name.rsplit('.', 1)[-1] if task_name else '?'


def holdings_lines(expected: list[str], answered: list[str] | None,
                   active: dict | None, reserved: dict | None,
                   scheduled: dict | None, now: datetime | None = None):
    """Lines naming what stands in the way on the workers' side.

    `expected` are the node names that should answer; the three dicts are
    `inspect().active()` / `.reserved()` / `.scheduled()` as Celery returns
    them (node -> list of task dicts; `scheduled` wraps each task under
    'request' with an 'eta'). Empty when nothing is held.
    """
    lines = []
    answered = answered or []
    for node in expected:
        if node not in answered:
            lines.append(f'{node} did not answer: cannot tell what it is running')
    now_ts = (now or datetime.now(dt_timezone.utc)).timestamp()
    for node, tasks in sorted((active or {}).items()):
        for t in tasks or []:
            started = t.get('time_start')
            ran = f', running {int((now_ts - started) // 60)} min' if started else ''
            lines.append(f'{node} is running {_short(t.get("name"))}{ran}')
    for label, data in (('reserved (waiting for a slot)', reserved),
                        ('scheduled with a countdown', scheduled)):
        for node, tasks in sorted((data or {}).items()):
            counts = {}
            for t in tasks or []:
                req = t.get('request', t)
                key = _short(req.get('name'))
                counts[key] = counts.get(key, 0) + 1
            for key, n in sorted(counts.items()):
                lines.append(f'{node} holds {n} {key} {label}')
    return lines

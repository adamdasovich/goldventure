"""
Socrates quality: what the saved turns say about the assistant (2026-10-14).

Until now nothing measured an answer: no wall time, no record of which
tools returned nothing, and turns were saved only when the page asked.
The audit found six identical questions in five minutes, each a 6-12 call
answer saying "only the headline is indexed", by reading the gunicorn
journal. From now on every turn carries its duration, rounds, tokens and a
per-tool log (SocratesTurn.duration_ms, rounds, input_tokens,
output_tokens, tool_log, negative), this module summarises them, and a
weekly task mails the summary to the superusers.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import timedelta
from typing import Any, Dict, List, Optional

from django.db.models import Avg, Count, Q
from django.utils import timezone

logger = logging.getLogger(__name__)

# An answer that says the platform has nothing, or that a tool failed.
NEGATIVE_RE = re.compile(
    r"(no (sedi |insider )?(record|data|filings|results|information|news|releases)\b"
    r"|not (tracked|available|found|in the platform|covered|stored|indexed)"
    r"|doesn't (track|cover|have|hold)|does not (track|cover|have|hold|carry)"
    r"|isn't (tracked|available|covered|stored)|platform (has|holds) no"
    r"|unavailable|isn't responding|not responding|couldn't (find|retrieve|pull)|unable to"
    r"|only (the|its) (headline|title)|hasn't been (processed|ingested|indexed))",
    re.I,
)


def is_negative(answer: str) -> bool:
    return bool(NEGATIVE_RE.search(answer or ''))


# Jev's reading of an answer (2026-12-08). Replayed over the 121 answers
# Reader Needs (Claude Opus) had labelled: of the 23 it called not served,
# Jev read 10 as "nothing" and the phrase regex 5; of the 64 served, Jev
# read none as "nothing" and the regex 4 ("What changed at West Red Lake
# Gold in the past 7 days?", "What are your capabilities?"). The outcome
# decides `negative` when Jev answers at JEV_NEGATIVE_MIN; the regex stays
# the reading when it does not.
JEV_OUTCOMES = {
    'answered': "The answer gives what was asked, from the platform's data or sources.",
    'partly': 'The answer gives some of what was asked and says that another part is not on file or not found.',
    'nothing': 'The answer says the platform has nothing on what was asked: the company, the data or the '
               'document is not on file or was not found, and gives no substitute.',
    'declined': "The answer declines what was asked (a recommendation, a prediction, advice on the reader's "
                'own money) and explains why.',
}
JEV_NEGATIVE_MIN = 0.6


def jev_answer_labels(question: str, answer: str) -> Optional[Dict[str, Any]]:
    """{'outcome', 'confidence', 'stock_view', 'disputes'} from one Jev call,
    or None when Jev is off or gave no answer. Never raises."""
    try:
        from core import jev
        if not jev.is_enabled() or not (answer or '').strip():
            return None
        from typesafe_sdk import Choice, Noul
        response = jev.ask({'question': (question or '')[:1000], 'answer': answer[:6000]}, {
            'outcome': Choice(instructions='How does `answer` respond to `question`?', criteria=dict(JEV_OUTCOMES)),
            'stock_view': Noul(instructions='Does `answer` give a view on whether to buy, sell or hold a stock, or '
                                            'on what a stock is worth or will do (cheap, undervalued, a target)?'),
            'disputes': Noul(instructions='Does `question` say that a figure or fact given earlier by the '
                                          'assistant or shown on the site is wrong?'),
        }, purpose='socrates_labels')
        if response is None:
            return None
        outcome = response.answers['outcome']
        return {'outcome': str(outcome.choice), 'confidence': round(float(outcome.confidence), 4),
                'stock_view': round(float(response.answers['stock_view'].noul), 4),
                'disputes': round(float(response.answers['disputes'].noul), 4)}
    except Exception:  # noqa: BLE001 - a label must never cost an answer anything
        logger.warning('[SOCRATES QUALITY] Jev labels failed', exc_info=True)
        return None


def negative_from(labels: Optional[Dict[str, Any]], answer: str) -> bool:
    """`negative` from Jev's outcome at its gate, else the phrase regex."""
    if labels and float(labels.get('confidence') or 0) >= JEV_NEGATIVE_MIN:
        return labels.get('outcome') == 'nothing'
    return is_negative(answer)


def quality_stats(days: int = 7) -> Dict[str, Any]:
    from core.models.socrates import SocratesTurn
    since = timezone.now() - timedelta(days=days)
    turns = SocratesTurn.objects.filter(role='assistant', created_at__gte=since)
    n = turns.count()
    agg = turns.aggregate(duration=Avg('duration_ms'), rounds=Avg('rounds'),
                          tokens_in=Avg('input_tokens'), tokens_out=Avg('output_tokens'))
    tool_calls: Counter = Counter()
    tool_empty: Counter = Counter()
    tool_errors: Counter = Counter()
    tool_not_on_file: Counter = Counter()
    tool_ambiguous: Counter = Counter()
    tool_seconds: Dict[str, List[float]] = {}
    # A look-up of a company that is not on file ("No company matched 'X'")
    # is not a fault of the tool: it has its own column (2026-12-07; the
    # mail of that day read company_dossier 16 / 7 empty / 7 errors, all
    # seven companies not on file), and "Asked for, not on file" names them.
    # A name that matched several companies (the miss offered candidates)
    # is counted apart: on file, only ambiguous (2026-12-08).
    from core.company_requests import MISS_RE, offered_candidates
    for log in turns.values_list('tool_log', flat=True):
        for entry in log or []:
            name = entry.get('tool') or '?'
            tool_calls[name] += 1
            if entry.get('found') is False:
                tool_empty[name] += 1
            if entry.get('error'):
                if MISS_RE.search(str(entry['error'])) and offered_candidates(entry):
                    tool_ambiguous[name] += 1
                elif MISS_RE.search(str(entry['error'])):
                    tool_not_on_file[name] += 1
                else:
                    tool_errors[name] += 1
            if entry.get('seconds') is not None:
                tool_seconds.setdefault(name, []).append(float(entry['seconds']))
    negatives = []
    for t in turns.filter(negative=True).select_related('dialogue').order_by('-created_at')[:40]:
        q = (SocratesTurn.objects.filter(dialogue_id=t.dialogue_id, role='user', id__lt=t.id)
             .order_by('-id').values_list('content', flat=True).first())
        negatives.append({
            'when': t.created_at.isoformat(), 'question': (q or '')[:160],
            'tools': t.tools_called, 'answer': (t.content or '')[:240],
            'duration_ms': t.duration_ms, 'rounds': t.rounds,
        })
    # Saturday re-asks ("Ask this every Saturday", mode 'recurring') repeat by
    # design; counting them would bury the questions readers keep asking.
    questions = Counter(
        (c or '').strip().lower()[:120]
        for c in SocratesTurn.objects.filter(role='user', created_at__gte=since)
        .exclude(mode='recurring').values_list('content', flat=True)
    )
    repeats = [{'question': q, 'times': k} for q, k in questions.most_common(10) if k > 1]
    slow = list(turns.filter(duration_ms__isnull=False).order_by('-duration_ms')[:5]
                .values('id', 'duration_ms', 'rounds', 'tools_called'))
    # What it cost (core/socrates_costs.py) and Anthropic's own figure for it
    # (core/anthropic_usage.py, cached an hour). Neither may sink the report.
    try:
        from core.socrates_costs import cost_summary
        costs = cost_summary()
    except Exception:  # noqa: BLE001
        logger.exception('[SOCRATES QUALITY] cost summary failed')
        costs = None
    try:
        from core.anthropic_usage import reconcile
        anthropic = reconcile()
    except Exception:  # noqa: BLE001
        logger.exception('[SOCRATES QUALITY] Anthropic cost check failed')
        anthropic = None
    # Demand for more than three a day (the cap panel's "Tell me when
    # unlimited is available") and accounts seen signed in, both recorded
    # since 2026-12-02 (User.socrates_unlimited_interest_at, last_seen_at).
    from django.contrib.auth import get_user_model
    users = get_user_model().objects.filter(is_superuser=False)
    demand = {
        'unlimited_interest_period': users.filter(socrates_unlimited_interest_at__gte=since).count(),
        'unlimited_interest_total': users.filter(socrates_unlimited_interest_at__isnull=False).count(),
        'accounts_seen': users.filter(last_seen_at__gte=since).count(),
    }
    # Sign-up cohorts and the returning watchers (core/growth_cohorts.py,
    # 2026-12-04). The mail is the only record of the weekly count, and a
    # fault there must not sink the rest of the report.
    try:
        from core.growth_cohorts import summary as growth_summary
        growth = growth_summary()
    except Exception:  # noqa: BLE001
        logger.exception('[SOCRATES QUALITY] growth cohorts failed')
        growth = None
    # Bing's own numbers (core/bing_webmaster.py, 2026-12-08): three reads
    # of the Webmaster API, fenced like the cohorts. A refusal is printed in
    # the mail rather than dropped; no key set leaves the block out.
    try:
        from core import bing_webmaster
        bing = bing_webmaster.weekly_summary(days=days)
    except Exception as exc:  # noqa: BLE001
        logger.warning('[SOCRATES QUALITY] Bing numbers failed: %s', exc)
        bing = {'error': str(exc)[:200]}
    return {
        **demand,
        'bing': bing,
        'receipts': _receipt_stats(turns),
        'theses': _thesis_stats(since),
        'growth': growth,
        'costs': costs,
        'anthropic': anthropic,
        'days': days, 'since': since.isoformat(), 'answers': n,
        'users': SocratesTurn.objects.filter(created_at__gte=since).values('dialogue__user').distinct().count(),
        'negative_answers': turns.filter(negative=True).count(),
        'avg_duration_ms': round(agg['duration'] or 0), 'avg_rounds': round(agg['rounds'] or 0, 1),
        'avg_input_tokens': round(agg['tokens_in'] or 0), 'avg_output_tokens': round(agg['tokens_out'] or 0),
        'rounds_histogram': dict(Counter(r for r in turns.values_list('rounds', flat=True) if r is not None)),
        'tools': [{
            'tool': name, 'calls': calls, 'empty': tool_empty[name],
            'not_on_file': tool_not_on_file[name], 'ambiguous': tool_ambiguous[name],
            'errors': tool_errors[name],
            'avg_seconds': round(sum(tool_seconds.get(name, [])) / max(len(tool_seconds.get(name, [])), 1), 2),
        } for name, calls in tool_calls.most_common()],
        'negatives': negatives,
        'repeated_questions': repeats,
        'slowest': slow,
    }


def _receipt_stats(turns) -> Dict[str, Any]:
    """Show me the receipts (claude_integration/receipts.py, 2026-12-04):
    of the answers written with it on, how many carry a marker, the markers
    by kind, and the spans that hold a figure and carry none (the doc's "no
    passage on file": tables, and what a tool computed)."""
    answers = marked = markers = uncited = 0
    kinds: Counter = Counter()
    for data in turns.exclude(receipts__isnull=True).values_list('receipts', flat=True):
        answers += 1
        items = (data or {}).get('items') or []
        marked += bool(items)
        markers += len(items)
        uncited += int((data or {}).get('uncited') or 0)
        for item in items:
            for ref in item.get('refs') or []:
                kinds[ref.get('kind') or '?'] += 1
    return {'answers': answers, 'with_a_marker': marked, 'markers': markers,
            'kinds': dict(kinds), 'uncited_spans': uncited}


def _thesis_stats(since) -> Dict[str, Any]:
    """Cross-Examine My Thesis (core/socrates_thesis.py, 2026-12-05):
    questions answered as a thesis, the readers who asked them, and the
    dialogues opened with one that the publish screen keeps off the public
    page (an allegation, a personal amount, a named third party)."""
    from core.models.socrates import SocratesTurn
    from core.socrates_thesis import THESIS_MODE, privacy_flags
    rows = list(SocratesTurn.objects.filter(role='user', mode=THESIS_MODE, created_at__gte=since)
                .values_list('dialogue_id', 'dialogue__user_id', 'content'))
    flagged = {d for d, _u, text in rows if privacy_flags([text or ''])}
    return {'questions': len(rows), 'readers': len({u for _d, u, _t in rows}), 'flagged_dialogues': len(flagged)}


def render_thesis_lines(data) -> List[str]:
    if not data or not data.get('questions'):
        return []
    return [f"Theses cross-examined: {data['questions']} from {data['readers']} readers; "
            f"kept off the public page by the screen: {data['flagged_dialogues']} dialogues"]


def render_receipt_lines(data) -> List[str]:
    if not data or not data.get('answers'):
        return []
    kinds = ', '.join(f"{k} {v}" for k, v in sorted(data['kinds'].items(), key=lambda kv: -kv[1])) or 'none'
    return [
        f"Receipts: {data['with_a_marker']} of {data['answers']} answers carry a marker; "
        f"{data['markers']} markers ({kinds}); spans with a figure and no receipt: {data['uncited_spans']} "
        f"({data['uncited_spans'] / data['answers']:.1f} an answer)",
    ]


def render_report(stats: Dict[str, Any]) -> str:
    lines = [
        f"Ask Socrates, last {stats['days']} days",
        f"Answers: {stats['answers']} from {stats['users']} users; negative answers: {stats['negative_answers']}",
        f"Average: {stats['avg_duration_ms'] / 1000:.1f} s, {stats['avg_rounds']} tool rounds, "
        f"{stats['avg_input_tokens']:,} input / {stats['avg_output_tokens']:,} output tokens",
    ]
    if 'unlimited_interest_total' in stats:
        lines.append(
            f"Asked to be told when unlimited questions are available: "
            f"{stats['unlimited_interest_period']} in the period, {stats['unlimited_interest_total']} in all; "
            f"accounts seen signed in: {stats['accounts_seen']} (both recorded since 2026-12-02)")
    lines += render_receipt_lines(stats.get('receipts'))
    lines += render_thesis_lines(stats.get('theses'))
    from core.socrates_costs import render_cost_lines
    lines += render_cost_lines(stats.get('costs'), stats.get('anthropic'))
    from core.growth_cohorts import render_lines as render_growth_lines
    lines += render_growth_lines(stats.get('growth'))
    try:
        from core.bing_webmaster import render_lines as render_bing_lines
        lines += render_bing_lines(stats.get('bing'))
    except Exception:  # noqa: BLE001
        logger.exception('[SOCRATES QUALITY] Bing block failed')
    lines += [
        '',
        'Tools (calls / empty / company not on file / name matched several / errors / avg s):',
    ]
    for t in stats['tools'][:25]:
        lines.append(f"  {t['tool']:<32} {t['calls']:>4} {t['empty']:>4} {t.get('not_on_file', 0):>4} "
                     f"{t.get('ambiguous', 0):>4} {t['errors']:>4} {t['avg_seconds']:>6}")
    if stats['repeated_questions']:
        lines += ['', 'Questions asked more than once:']
        lines += [f"  {r['times']}x {r['question']}" for r in stats['repeated_questions']]
    if stats['negatives']:
        lines += ['', 'Answers that said the platform has nothing (newest first):']
        for x in stats['negatives'][:25]:
            lines.append(f"  {x['when'][:16]} Q: {x['question']}")
            lines.append(f"      tools: {', '.join(x['tools'] or []) or 'none'}")
            lines.append(f"      A: {x['answer']}")
    accounts = privileged_accounts()
    lines += ['', f"Privileged accounts: {len(accounts)}"]
    for a in accounts:
        lines.append(f"  {a['username']:<16} {a['email']:<40} su={int(a['is_superuser'])} staff={int(a['is_staff'])} "
                     f"last login {a['last_login'] or 'never'}" + (f"  <- {', '.join(a['flags'])}" if a['flags'] else ''))
    try:
        from core.tasks_financing_hygiene import LIFECYCLE_SINCE, rounds_with_gaps
        gaps = rounds_with_gaps()
        lines += ['', f"Financing rounds with gaps (closed since {LIFECYCLE_SINCE.isoformat()}): "
                      f"{len(gaps['no_close_amendment'])} tracked open and closed without a close amendment, "
                      f"{len(gaps['no_source_flag'])} without a source flag"]
    except Exception:  # noqa: BLE001
        pass
    try:
        from core.life_flags import mail_lines as life_mark_lines
        lines += life_mark_lines()
    except Exception:  # noqa: BLE001
        logger.exception('[SOCRATES QUALITY] LIFE marks line failed')
    lines += render_terms_mark_lines(stats.get('days') or 7)
    lines += render_reader_lines(stats.get('days') or 7)
    return '\n'.join(lines)


def render_reader_lines(days: int) -> List[str]:
    """What readers asked, the companies they asked for that are not on
    file, and Reader Needs' proposals (core/reader_questions.py,
    company_requests.py, reader_needs.py; 2026-12-07). Each section is
    fenced: a fault in one must not sink the mail."""
    lines: List[str] = []
    for label, load in (
        ('reader questions', lambda: __import__('core.reader_questions', fromlist=['x']).mail_lines(days)),
        ('company requests', lambda: __import__('core.company_requests', fromlist=['x']).mail_lines(days)),
        ('reader needs', lambda: __import__('core.reader_needs', fromlist=['x']).mail_lines()),
        ('jev review lists', lambda: __import__('core.release_signals', fromlist=['x']).mail_lines(days)),
    ):
        try:
            lines += load()
        except Exception:  # noqa: BLE001
            logger.exception('[SOCRATES QUALITY] %s failed', label)
    return lines


def render_terms_mark_lines(days: int) -> List[str]:
    """The Unimpressed marks first shown in the period (core/terms_mark.py),
    each to be read against its release: a mark repeats the round's row,
    and two of the first twelve rested on a row recorded wrong."""
    try:
        from core.models import Financing
        from core.terms_mark import VERSION, new_marks
        marks = new_marks(days=days)
        total = Financing.objects.filter(is_deleted=False, terms_mark__isnull=False,
                                         terms_mark_version=VERSION).count()
    except Exception:  # noqa: BLE001
        logger.exception('[SOCRATES QUALITY] terms marks failed')
        return []
    lines = ['', f"Unimpressed marks on financing terms: {total} on file, {len(marks)} new in the period"
                 + (" (read each against its release):" if marks else "")]
    for m in marks:
        lines.append(f"  #{m['financing_id']} {m['company']} (announced {m['announced']}): {m['tooltip']}")
    return lines


def privileged_accounts() -> List[Dict[str, Any]]:
    """Every superuser or staff account with the reasons it looks wrong.
    On 2026-10-14 production had three superusers: the owner, a placeholder
    'admin' at example.com, and a customer's CEO, superuser without staff
    and unused for ten months. Printed by `manage.py audit_superusers` and
    in the Monday quality mail so it cannot sit unnoticed again."""
    import os
    from django.contrib.auth import get_user_model
    from django.db.models import Q
    domains = [d.strip().lower() for d in os.getenv('OWNER_EMAIL_DOMAINS', '').split(',') if d.strip()]
    rows = []
    qs = get_user_model().objects.filter(Q(is_superuser=True) | Q(is_staff=True)).order_by('id')
    for u in qs:
        flags = []
        email = (u.email or '').lower()
        if not email or 'example.com' in email:
            flags.append('placeholder email')
        if u.last_login is None:
            flags.append('never logged in')
        if domains and email and email.split('@')[-1] not in domains:
            flags.append('outside owner domains')
        if u.is_superuser and not u.is_staff:
            flags.append('superuser without staff')
        if not u.is_active:
            flags.append('inactive')
        rows.append({
            'id': u.id, 'username': u.username, 'email': u.email,
            'is_superuser': u.is_superuser, 'is_staff': u.is_staff, 'is_active': u.is_active,
            'last_login': u.last_login.date().isoformat() if u.last_login else None,
            'flags': flags,
        })
    return rows


def report_recipients() -> List[str]:
    """Who gets the Monday mail: SOCRATES_REPORT_EMAILS (comma-separated) in
    the environment; else the editor notification address; else the active
    superusers minus placeholder addresses. Not every superuser as such:
    on 2026-10-14 production's superusers included admin@example.com and a
    customer's address."""
    import os
    from django.conf import settings
    env = [e.strip() for e in os.getenv('SOCRATES_REPORT_EMAILS', '').split(',') if e.strip()]
    if env:
        return env
    editor = getattr(settings, 'EDITOR_NOTIFICATION_EMAIL', '') or ''
    if editor and 'example.com' not in editor:
        return [editor]
    from django.contrib.auth import get_user_model
    return [e for e in get_user_model().objects.filter(is_superuser=True, is_active=True)
            .exclude(email='').values_list('email', flat=True) if 'example.com' not in e]

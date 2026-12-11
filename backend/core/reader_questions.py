"""
What readers ask Socrates, read off the stored turns (2026-12-07).

The owner asked where a superuser sees every question and answer: nowhere in
the site's admin. /admin/socrates-answers is the publishing queue, which
lists only what may be published (his own dialogues and the one a reader
offered); the Django admin has a raw list. This module is the read side of
/admin/socrates-questions: every reader question with what happened to it,
what readers are interested in, and where they were left empty-handed.

No model call here. Everything is a fact of the stored rows:

- ``origin``: 'chip' when the wording is one of the site's own (the presets
  manifest, core/test_data/socrates_presets.json), 'next' when it is the
  follow-up Socrates proposed under the answer before, else 'typed'.
  Measured 2026-12-07: 78% of 118 reader questions were typed.
- ``tags`` on the answer: not_on_file (a company look-up failed),
  nothing_found (the answer said the platform has nothing), cut_off, slow
  (45 s or more), no_source (nothing cited), web (he went to the web), and
  repeat (the same reader asked nearly the same words within 15 minutes:
  the first answer did not do).
- The company a question is about: the dialogue's scope, else the companies
  its words name (socrates_context.find_companies).

A reader is shown as "Reader <account id> · role · joined", never by name or
address (the owner's choice). Readers are active accounts that are neither
staff nor superuser, as in core/growth_cohorts.py; the owner's own questions
are left out everywhere.

Reader Needs (core/reader_needs.py) builds on ``facts_of``.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from django.utils import timezone

logger = logging.getLogger(__name__)

MANIFEST = Path(__file__).resolve().parent / 'test_data' / 'socrates_presets.json'
SLOW_MS = 45_000
REPEAT_WINDOW = timedelta(minutes=15)
REPEAT_OVERLAP = 0.5
PAGE_SIZE = 50
NOT_CITED = frozenset({'checked', 'action'})
WEB_TOOLS = frozenset({'web_search', 'web_fetch'})
ORIGINS = ('typed', 'chip', 'next')
TAGS = ('not_on_file', 'nothing_found', 'cut_off', 'slow', 'no_source', 'web', 'repeat', 'not_saved')

# What an answer drew on, by the tools it called: the "topics" of the
# Interests tab. First match wins.
TOOL_FAMILIES = [
    (re.compile(r'^company_dossier$|^mining_get_company'), 'Company dossier'),
    (re.compile(r'^screen_companies$|^mining_find_companies|^mining_list'), 'Screening'),
    (re.compile(r'^mining_'), 'Projects and resources'),
    (re.compile(r'^reports_weekly$'), 'Weekly snapshot'),
    (re.compile(r'^(news_|industry_news|get_news|search_news|get_latest_news)'), 'News and releases'),
    (re.compile(r'^(documents_|reports_|search_documents|get_document)'), 'Reports and filings'),
    (re.compile(r'^insiders_'), 'Insiders'),
    (re.compile(r'^(financial_list_financings|insights_dilution)'), 'Financings and dilution'),
    (re.compile(r'^(insights_peer|insights_compare|insights_economic|financial_)'), 'Valuation and performance'),
    (re.compile(r'^indexes_'), 'JMI indexes'),
    (re.compile(r'^people_'), 'People'),
    (re.compile(r'^(web_|company_web_read)'), 'The web'),
    (re.compile(r'^(guides_|glossary_)'), 'Guides and glossary'),
    (re.compile(r'^industry_'), 'Metals'),
    (re.compile(r'^insights_'), 'Investor tools'),
    (re.compile(r'^services_'), 'Service directory'),
    (re.compile(r'^(properties_|events_)'), 'Site content'),
]


def norm(text: str) -> str:
    return re.sub(r'\s+', ' ', (text or '').strip().lower()).rstrip('?.! ')


def _words(text: str) -> set:
    return set(re.findall(r'[a-z0-9]{3,}', (text or '').lower()))


def family_of(tool: str) -> str:
    for pattern, name in TOOL_FAMILIES:
        if pattern.search(tool or ''):
            return name
    return 'Other'


_ORIGIN_CACHE: Dict[str, Any] = {}


def _preset_matcher() -> Callable[[str], bool]:
    """True for a wording the site itself offers. Read once a process: the
    manifest ships with the code."""
    if 'match' in _ORIGIN_CACHE:
        return _ORIGIN_CACHE['match']
    fixed, templates = set(), []
    try:
        rows = list(json.loads(MANIFEST.read_text(encoding='utf-8')).get('presets') or [])
        try:
            from core import socrates_presets
            rows += [{'question': getattr(p, 'question', '')} for p in socrates_presets.email_presets()]
        except Exception:  # noqa: BLE001
            pass
        try:
            # "Socrates asks today" (the page's question of the day) is the
            # site's wording too, and is not in the manifest: ten of the
            # first 118 reader questions were one of its three templates.
            from core.views.socrates import _QOTD_TEMPLATES
            rows += [{'question': q} for q in _QOTD_TEMPLATES.values()]
        except Exception:  # noqa: BLE001
            pass
        for row in rows:
            q = row.get('question') or ''
            if not q:
                continue
            if '{' in q:
                pattern = re.sub(r'\\\{[a-z_]+\\\}', '.+?', re.escape(norm(q)))
                templates.append(re.compile('^' + pattern + '$'))
            else:
                fixed.add(norm(q))
    except Exception:  # noqa: BLE001
        logger.exception('[READER QUESTIONS] presets manifest not read; every question counts as typed')

    def match(question_norm: str) -> bool:
        return question_norm in fixed or any(p.match(question_norm) for p in templates)

    _ORIGIN_CACHE['match'] = match
    return match


def origin_of(question: str, previous_follow_up: str = '') -> str:
    q = norm(question)
    if _preset_matcher()(q):
        return 'chip'
    if previous_follow_up and norm(previous_follow_up) == q:
        return 'next'
    return 'typed'


def readers():
    from django.contrib.auth import get_user_model
    return get_user_model().objects.filter(is_active=True, is_superuser=False, is_staff=False)


def reader_brief(user) -> Dict[str, Any]:
    from .company_requests import reader_label
    return {'id': user.pk, 'role': getattr(user, 'user_type', '') or '',
            'joined': user.date_joined.isoformat() if getattr(user, 'date_joined', None) else None,
            'label': reader_label(user)}


def answer_facts(answer: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What a stored assistant turn says about how the question fared."""
    from .company_requests import missed_names
    if not answer:
        return {'answered': False, 'tags': [], 'tools': [], 'families': [], 'misses': [], 'empty_tools': [],
                'duration_ms': None, 'rounds': None, 'cited': 0}
    log = answer.get('tool_log') or []
    tools = list(dict.fromkeys(answer.get('tools_called') or []))
    misses = missed_names(log)
    empty = sorted({(e.get('tool') or '?') for e in log if e.get('found') is False and not e.get('error')})
    cited = sum(1 for s in (answer.get('sources') or [])
                if isinstance(s, dict) and s.get('kind') not in NOT_CITED)
    tags = []
    if misses:
        tags.append('not_on_file')
    if answer.get('negative'):
        tags.append('nothing_found')
    if answer.get('partial'):
        tags.append('cut_off')
    if (answer.get('duration_ms') or 0) >= SLOW_MS:
        tags.append('slow')
    if not cited:
        tags.append('no_source')
    if WEB_TOOLS & set(tools):
        tags.append('web')
    return {
        'answered': True, 'turn_id': answer.get('id'), 'tags': tags, 'tools': tools,
        'families': list(dict.fromkeys(family_of(t) for t in tools)),
        'misses': misses, 'empty_tools': empty,
        'duration_ms': answer.get('duration_ms'), 'rounds': answer.get('rounds'), 'cited': cited,
    }


TURN_FIELDS = ('id', 'dialogue_id', 'role', 'mode', 'content', 'follow_up', 'tools_called', 'tool_log',
               'negative', 'partial', 'duration_ms', 'rounds', 'created_at', 'sources')


def build_rows(since=None, until=None, with_answer_text: bool = False) -> List[Dict[str, Any]]:
    """Every reader question asked in the window, oldest first, with its
    facts. The whole of each reader's history is read for the two facts that
    need it (their first question ever; a repeat across dialogues)."""
    from core import socrates_context
    from .models import Company
    from .models.socrates import SocratesDialogue, SocratesTurn

    people = {u.pk: u for u in readers()}
    dialogues = {d.id: d for d in SocratesDialogue.objects.filter(user_id__in=people.keys())}
    turns = list(SocratesTurn.objects.filter(dialogue_id__in=dialogues.keys())
                 .order_by('dialogue_id', 'id').values(*TURN_FIELDS))
    by_dialogue = defaultdict(list)
    for t in turns:
        by_dialogue[t['dialogue_id']].append(t)

    rows = []
    for did, ts in by_dialogue.items():
        d = dialogues[did]
        previous_answer = None
        position = 0
        for i, t in enumerate(ts):
            if t['role'] == 'assistant':
                previous_answer = t
                continue
            if t['mode'] == 'recurring':
                continue  # the Saturday re-ask is the site asking, not the reader
            position += 1
            answer = next((x for x in ts[i + 1:] if x['role'] == 'assistant'), None)
            try:
                named = list(socrates_context.find_companies(t['content'] or ''))
            except Exception:  # noqa: BLE001
                named = []
            row = {
                'turn_id': t['id'], 'dialogue_id': did, 'user_id': d.user_id,
                'asked_at': t['created_at'], 'question': t['content'] or '', 'mode': t['mode'] or '',
                # The Cross-examine button sends its own words: a chip.
                'origin': ('chip' if t['mode'] == 'cross_examine'
                           else origin_of(t['content'], (previous_answer or {}).get('follow_up') or '')),
                'position': position,
                'scoped_company_id': d.company_id, 'named_company_ids': named,
                'consent': d.publish_consent, 'is_public': d.is_public,
                'answer': answer_facts(answer),
            }
            if with_answer_text:
                row['answer_text'] = (answer or {}).get('content') or ''
            rows.append(row)
    rows.sort(key=lambda r: (r['asked_at'], r['turn_id']))

    # Facts that need a reader's whole history.
    seen_first = set()
    last_by_user: Dict[int, Dict[str, Any]] = {}
    days_by_user = defaultdict(set)
    for r in rows:
        days_by_user[r['user_id']].add(timezone.localtime(r['asked_at']).date())
    for r in rows:
        uid = r['user_id']
        r['first_question'] = uid not in seen_first
        seen_first.add(uid)
        prev = last_by_user.get(uid)
        if prev is not None and r['asked_at'] - prev['asked_at'] <= REPEAT_WINDOW:
            a, b = _words(prev['question']), _words(r['question'])
            if a and b and len(a & b) / len(a | b) >= REPEAT_OVERLAP:
                r['answer']['tags'].append('repeat')
                r['repeat_of'] = prev['turn_id']
        last_by_user[uid] = r
        day = timezone.localtime(r['asked_at']).date()
        r['came_back'] = any(other > day for other in days_by_user[uid])

    if since is not None:
        rows = [r for r in rows if r['asked_at'] >= since]
    if until is not None:
        rows = [r for r in rows if r['asked_at'] < until]

    company_ids = {cid for r in rows for cid in ([r['scoped_company_id']] if r['scoped_company_id'] else [])
                   + r['named_company_ids']}
    companies = {c.id: c for c in Company.objects.filter(id__in=company_ids)}
    for r in rows:
        ids = list(dict.fromkeys(([r['scoped_company_id']] if r['scoped_company_id'] else [])
                                 + r['named_company_ids']))
        r['companies'] = [{'id': c.id, 'name': c.name, 'slug': c.slug, 'ticker': c.ticker_symbol}
                          for c in (companies.get(i) for i in ids) if c is not None]
        r['reader'] = reader_brief(people[r['user_id']])
    return rows


def facts_of(row: Dict[str, Any]) -> Dict[str, Any]:
    """The compact, stored form of a row's facts (ReaderCase.facts)."""
    a = row['answer']
    return {
        'origin': row['origin'], 'mode': row['mode'], 'position': row['position'],
        'first_question': row.get('first_question', False), 'came_back': row.get('came_back', False),
        'companies': [c['name'] for c in row.get('companies', [])],
        'tags': a['tags'], 'tools': a['tools'], 'misses': a['misses'], 'empty_tools': a['empty_tools'],
        'seconds': round((a['duration_ms'] or 0) / 1000) if a['duration_ms'] else None,
        'rounds': a['rounds'], 'cited': a['cited'],
    }


def public_row(row: Dict[str, Any], case: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A row as the admin page gets it."""
    a = row['answer']
    return {
        'turn_id': row['turn_id'], 'dialogue_id': row['dialogue_id'],
        'asked_at': row['asked_at'].isoformat(), 'question': row['question'], 'mode': row['mode'],
        'origin': row['origin'], 'position': row['position'],
        'first_question': row.get('first_question', False), 'came_back': row.get('came_back', False),
        'reader': row['reader'], 'companies': row['companies'],
        'consent': row['consent'], 'is_public': row['is_public'],
        'tags': a['tags'], 'tools': a['tools'], 'families': a['families'], 'misses': a['misses'],
        'seconds': round((a['duration_ms'] or 0) / 1000) if a['duration_ms'] else None,
        'cited': a['cited'], 'answered': a['answered'],
        'case': case,
    }


def unsaved_rows(since=None) -> List[Dict[str, Any]]:
    """Answers the cost ledger holds that never became a turn: the reader
    left mid-answer, or the answer failed. The question is the ledger's
    (300 characters)."""
    from .models.socrates import SocratesSpend
    people = {u.pk: u for u in readers()}
    qs = SocratesSpend.objects.filter(user_id__in=people.keys(), source='chat').exclude(outcome='ok')
    if since is not None:
        qs = qs.filter(created_at__gte=since)
    out = []
    for s in qs.order_by('-created_at')[:200]:
        out.append({
            'turn_id': None, 'dialogue_id': None, 'asked_at': s.created_at.isoformat(),
            'question': s.question, 'mode': '', 'origin': origin_of(s.question), 'position': None,
            'first_question': False, 'came_back': False, 'reader': reader_brief(people[s.user_id]),
            'companies': [], 'consent': False, 'is_public': False,
            'tags': ['not_saved'], 'tools': list(dict.fromkeys(s.tools_called or [])),
            'families': [], 'misses': [], 'seconds': round((s.duration_ms or 0) / 1000) or None,
            'cited': 0, 'answered': False, 'case': None,
            'outcome': s.outcome,
        })
    return out


def _since(days: Optional[int]):
    return timezone.now() - timedelta(days=days) if days else None


def _cases_for(turn_ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    """The model's reading of each question, where Reader Needs has one.
    Empty until migration 0173 is applied and a run has been made."""
    try:
        from .models import ReaderCase
        out = {}
        for c in ReaderCase.objects.filter(turn_id__in=list(turn_ids)).select_related('need'):
            out[c.turn_id] = {'want': c.want, 'intent': c.intent, 'served': c.served, 'reason': c.reason,
                              'disputes_data': c.disputes_data,
                              'need': {'id': c.need_id, 'phrase': c.need.phrase} if c.need_id else None}
        return out
    except Exception:  # noqa: BLE001
        return {}


def list_questions(days: Optional[int] = 30, origin: str = '', role: str = '', tag: str = '',
                   company_id: Optional[int] = None, reader_id: Optional[int] = None,
                   words: str = '', need_id: Optional[int] = None, page: int = 1) -> Dict[str, Any]:
    rows = build_rows(since=_since(days))
    cases = _cases_for(r['turn_id'] for r in rows)
    out = [public_row(r, cases.get(r['turn_id'])) for r in rows]
    if not tag or tag == 'not_saved':
        out += unsaved_rows(since=_since(days))
    if origin in ORIGINS:
        out = [r for r in out if r['origin'] == origin]
    if role:
        out = [r for r in out if r['reader']['role'] == role]
    if tag in TAGS:
        out = [r for r in out if tag in r['tags']]
    if company_id:
        out = [r for r in out if any(c['id'] == company_id for c in r['companies'])]
    if reader_id:
        out = [r for r in out if r['reader']['id'] == reader_id]
    if need_id:
        out = [r for r in out if (r.get('case') or {}).get('need') and r['case']['need']['id'] == need_id]
    needle = norm(words)
    if needle:
        out = [r for r in out if needle in norm(r['question'])]
    out.sort(key=lambda r: r['asked_at'], reverse=True)
    total = len(out)
    page = max(1, page)
    start = (page - 1) * PAGE_SIZE
    return {
        'total': total, 'page': page, 'page_size': PAGE_SIZE,
        'readers': len({r['reader']['id'] for r in out}),
        'results': out[start:start + PAGE_SIZE],
        'groups': same_question_groups(out),
    }


def same_question_groups(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The same words asked by more than one reader."""
    by_key = defaultdict(list)
    for r in rows:
        by_key[norm(r['question'])[:160]].append(r)
    groups = []
    for key, items in by_key.items():
        people = {r['reader']['id'] for r in items}
        if len(people) < 2:
            continue
        groups.append({'question': items[0]['question'], 'readers': len(people), 'times': len(items),
                       'origin': Counter(r['origin'] for r in items).most_common(1)[0][0],
                       'last_asked_at': max(r['asked_at'] for r in items)})
    groups.sort(key=lambda g: (-g['readers'], -g['times']))
    return groups[:20]


def transcript(turn_id: int) -> Optional[Dict[str, Any]]:
    """The dialogue a question belongs to, for the owner to read. A reader's
    dialogue only (never staff's), named by number."""
    from .models.socrates import SocratesTurn
    from .views.socrates import _company_brief, _turn_row
    turn = (SocratesTurn.objects.select_related('dialogue__user', 'dialogue__company')
            .filter(pk=turn_id, role='user').first())
    if turn is None:
        return None
    d = turn.dialogue
    if d.user.is_superuser or d.user.is_staff:
        return None
    turns = list(d.turns.all())
    return {
        'dialogue_id': d.id, 'turn_id': turn.id, 'title': d.title,
        'company': _company_brief(d.company), 'reader': reader_brief(d.user),
        'consent': d.publish_consent, 'is_public': d.is_public,
        'publish_requested_at': (d.publish_requested_at.isoformat()
                                 if getattr(d, 'publish_requested_at', None) else None),
        'publish_request_declined_at': (d.publish_request_declined_at.isoformat()
                                        if getattr(d, 'publish_request_declined_at', None) else None),
        'asked_at': d.created_at.isoformat(),
        'turns': [dict(_turn_row(t), negative=t.negative, duration_ms=t.duration_ms, rounds=t.rounds,
                       tool_log=t.tool_log or []) for t in turns],
    }


def interests(days: Optional[int] = 90) -> Dict[str, Any]:
    from .models import Watchlist
    rows = build_rows(since=_since(days))
    n = len(rows)
    people = {r['user_id'] for r in rows}

    by_company: Dict[int, Dict[str, Any]] = {}
    for r in rows:
        for c in r['companies']:
            row = by_company.setdefault(c['id'], {**c, 'questions': 0, 'typed': 0, 'readers': set()})
            row['questions'] += 1
            row['typed'] += r['origin'] == 'typed'
            row['readers'].add(r['user_id'])
    watchers = Counter()
    try:
        for cid in (Watchlist.objects.filter(companies__id__in=list(by_company.keys()))
                    .values_list('companies__id', flat=True)):
            watchers[cid] += 1
    except Exception:  # noqa: BLE001
        logger.exception('[READER QUESTIONS] watcher counts failed')
    companies = [{**{k: v for k, v in c.items() if k != 'readers'}, 'readers': len(c['readers']),
                  'watchers': watchers.get(c['id'], 0)} for c in by_company.values()]
    companies.sort(key=lambda c: (-c['readers'], -c['questions'], c['name']))

    topics = Counter()
    for r in rows:
        for fam in r['answer']['families']:
            topics[fam] += 1
    metals = Counter()
    try:
        from core import socrates_context
        for r in rows:
            text = r['question'].lower()
            for m in socrates_context._METALS:
                if re.search(r'\b' + re.escape(m) + r'\b', text):
                    metals[m] += 1
    except Exception:  # noqa: BLE001
        pass

    local = timezone.localtime(timezone.now())
    monday = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    weeks = []
    for w in range(11, -1, -1):
        a, b = monday - timedelta(weeks=w), monday - timedelta(weeks=w - 1)
        chunk = [r for r in rows if a <= r['asked_at'] < b]
        weeks.append({'week': a.date().isoformat(), 'questions': len(chunk),
                      'readers': len({r['user_id'] for r in chunk}),
                      'typed': sum(1 for r in chunk if r['origin'] == 'typed')})

    roles = defaultdict(lambda: {'readers': set(), 'questions': 0})
    for r in rows:
        key = r['reader']['role'] or '(none)'
        roles[key]['questions'] += 1
        roles[key]['readers'].add(r['user_id'])
    name_only = [r for r in rows if r['companies'] and len(r['question'].split()) <= 4]
    return {
        'days': days, 'questions': n, 'readers': len(people),
        'reader_accounts': readers().count(),
        'origin': dict(Counter(r['origin'] for r in rows)),
        'about_a_company': sum(1 for r in rows if r['companies']),
        'name_only': len(name_only),
        'companies': companies[:60],
        'topics': [{'topic': t, 'answers': k, 'share': round(100 * k / n) if n else 0}
                   for t, k in topics.most_common()],
        'metals': [{'metal': m, 'questions': k} for m, k in metals.most_common()],
        'weeks': weeks,
        'roles': sorted(({'role': k, 'readers': len(v['readers']), 'questions': v['questions']}
                         for k, v in roles.items()), key=lambda x: -x['questions']),
        'came_back': len({r['user_id'] for r in rows if r.get('came_back')}),
        'groups': same_question_groups([public_row(r) for r in rows]),
    }


def gaps(days: Optional[int] = 90) -> Dict[str, Any]:
    from .company_requests import list_requests
    rows = build_rows(since=_since(days))
    dead = [public_row(r) for r in rows
            if {'nothing_found', 'cut_off', 'not_on_file', 'repeat'} & set(r['answer']['tags'])]
    dead.sort(key=lambda r: r['asked_at'], reverse=True)
    per_dialogue = Counter(r['dialogue_id'] for r in rows)
    try:
        requests = list_requests()
    except Exception:  # noqa: BLE001 (before migration 0173)
        logger.exception('[READER QUESTIONS] company requests not read')
        requests = []
    tag_counts = Counter(t for r in rows for t in r['answer']['tags'])
    return {
        'days': days, 'questions': len(rows),
        'tags': dict(tag_counts),
        'dead_ends': dead[:100],
        'one_question_dialogues': sum(1 for k in per_dialogue.values() if k == 1),
        'dialogues': len(per_dialogue),
        'requests': requests,
        'requests_open': sum(1 for r in requests if r['status'] == 'new'),
    }


def mail_lines(days: int = 7) -> List[str]:
    """The Monday mail's "What readers asked": the period's questions in
    full, by reader number."""
    try:
        rows = build_rows(since=_since(days))
    except Exception:  # noqa: BLE001
        logger.exception('[READER QUESTIONS] mail lines failed')
        return []
    if not rows:
        return ['', f"What readers asked, last {days} days: nothing."]
    typed = sum(1 for r in rows if r['origin'] == 'typed')
    # A reader telling Socrates a figure is wrong (Reader Needs' label, read
    # nightly): Pacific Empire's market cap, 2026-11-26, was the first, and it
    # was right. Marked on its row and counted, so none goes unread.
    cases = _cases_for(r['turn_id'] for r in rows)
    disputed = {r['turn_id'] for r in rows if (cases.get(r['turn_id']) or {}).get('disputes_data')}
    lines = ['', f"What readers asked, last {days} days: {len(rows)} questions from "
                 f"{len({r['user_id'] for r in rows})} readers, {typed} typed "
                 f"(the rest a chip or Socrates' own follow-up). Yours are left out."]
    if disputed:
        lines.append(f"  {len(disputed)} said a figure was wrong: check each one marked 'disputes a figure' "
                     f"against the rows on file.")
    for r in rows[-60:]:
        marks = [r['origin']] if r['origin'] != 'typed' else []
        if r['turn_id'] in disputed:
            marks.append('disputes a figure')
        marks += [t.replace('_', ' ') for t in r['answer']['tags'] if t in ('not_on_file', 'nothing_found',
                                                                           'cut_off', 'repeat')]
        tail = f"  [{', '.join(marks)}]" if marks else ''
        text = re.sub(r'\s+', ' ', r['question']).strip()
        lines.append(f"  {timezone.localtime(r['asked_at']):%a %H:%M} R{r['user_id']:<4} {text[:150]}{tail}")
    return lines


# ---------------------------------------------------------------- related

RELATED_MIN_SCORE = 0.6
# Words that say nothing about which question it is. The metals are here
# because most questions name one: in the replay of 2026-12-07 "AMEX Gold"
# matched "How many gold projects are in Saskatchewan" on "gold" alone.
_STOP = frozenset('''the a an of and or for to in on at by with from is are was were be been do does did what which
who whom how why when where it its this that these those their there about into over under than then them they
you your our can could would should will has have had not just me my give tell show list any all most more less
junior juniors mining miners miner company companies corp inc ltd holdings resources metals minerals
gold silver copper uranium lithium nickel zinc'''.split())


def _content_words(text: str, drop: frozenset = frozenset()) -> set:
    return {w for w in re.findall(r'[a-z0-9]{3,}', (text or '').lower()) if w not in _STOP and w not in drop}


def related_score(question: str, heading: str, same_company: bool, drop: frozenset = frozenset()) -> float:
    """How close a typed question is to a published answer's heading: the
    share of the shorter side's content words the two have in common, two
    words at least on each side. ``drop`` is the words of the companies'
    own names: two questions about Aston Bay are not the same question
    (the first replay matched "How is aston bay doing" to an answer about
    one of its releases, on the name)."""
    a, b = _content_words(question, drop), _content_words(heading, drop)
    if len(a) < 2 or len(b) < 2:
        return 0.0
    score = len(a & b) / min(len(a), len(b))
    return score + (0.15 if same_company and score else 0.0)


def _company_words() -> Dict[int, frozenset]:
    """The words of each company's name, to leave out of a comparison."""
    from django.core.cache import cache
    from .models import Company
    key = 'reader_questions:company_words'
    words = cache.get(key)
    if words is None:
        words = {cid: frozenset(re.findall(r'[a-z0-9]{3,}', (name or '').lower()))
                 for cid, name in Company.objects.filter(is_deleted=False).values_list('id', 'name')}
        cache.set(key, words, 600)
    return words


def _companies_asked_about(question: str) -> Optional[set]:
    """The companies a question names (socrates_context.find_companies), or
    None when the look-up failed."""
    from core import socrates_context
    try:
        return set(socrates_context.find_companies(question or ''))
    except Exception:  # noqa: BLE001
        return None


def related_answers(question: str, company_id: Optional[int] = None, limit: int = 1,
                    published: Optional[List[Dict[str, Any]]] = None,
                    asked_ids: Optional[set] = None) -> List[Dict[str, Any]]:
    """Published answers on the subject of a question being typed: "He has
    answered this", shown under the box, costing no question. ``published``
    is for a replay; the page's own call reads the public list. ``asked_ids``
    are the companies the question names when the caller has looked them up
    (cached_related_answers); a failed look-up reads as none."""
    if published is None:
        published = published_index()
    if asked_ids is None:
        asked_ids = _companies_asked_about(question) or set()
    asked_ids = set(asked_ids)
    if company_id:
        asked_ids.add(int(company_id))
    names = _company_words()
    out = []
    for p in published:
        theirs = set(p.get('company_ids') or [])
        if asked_ids and theirs and not (asked_ids & theirs):
            continue  # about another company
        if bool(asked_ids) != bool(theirs):
            continue  # one names a company, the other is about the sector
        drop = frozenset().union(*(names.get(i, frozenset()) for i in asked_ids | theirs))
        score = related_score(question, p['heading'], bool(asked_ids & theirs), drop)
        if score >= RELATED_MIN_SCORE:
            out.append({'slug': p['slug'], 'title': p['heading'], 'asked_at': p['asked_at'],
                        'score': round(score, 2)})
    out.sort(key=lambda r: -r['score'])
    return out[:limit]


def answers_related_to(slug: str, limit: int = 3,
                       published: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Other published answers to list under a published answer's page
    (2026-12-11): those about the same company first, newest question first,
    then those whose headings share its subject by `related_score` (the
    company names left out, RELATED_MIN_SCORE), best first. Each row is
    {slug, title, asked_at}. None when the answer is not in the index."""
    if published is None:
        published = published_index()
    me = next((p for p in published if p['slug'] == slug), None)
    if me is None:
        return []
    mine = set(me.get('company_ids') or [])
    others = [p for p in published if p['slug'] != slug]
    same = sorted((p for p in others if mine & set(p.get('company_ids') or [])),
                  key=lambda p: p.get('asked_at') or '', reverse=True)
    taken = {p['slug'] for p in same}
    names = _company_words()
    topic = []
    for p in others:
        if p['slug'] in taken:
            continue
        theirs = set(p.get('company_ids') or [])
        drop = frozenset().union(*(names.get(i, frozenset()) for i in mine | theirs))
        score = related_score(me.get('heading') or '', p.get('heading') or '', False, drop)
        if score >= RELATED_MIN_SCORE:
            topic.append((score, p))
    topic.sort(key=lambda sp: -sp[0])
    rows = same + [p for _, p in topic]
    return [{'slug': p['slug'], 'title': p.get('heading') or '', 'asked_at': p.get('asked_at')}
            for p in rows[:limit]]


RELATED_RESULT_KEY = 'socrates:related:v1'
RELATED_RESULT_TTL = 300


def cached_related_answers(question: str, company_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """`related_answers` for the page, each result kept five minutes
    (2026-12-08: the endpoint is public and asked at every pause in typing).
    The key carries a digest of the published index it was worked out from
    (each answer's slug, heading and companies: a heading retyped or a
    company added changes the match), so a result never outlives the index:
    an answer taken down leaves the results when it leaves the index. A
    result worked out while the company look-up failed is not kept (it reads
    the question as naming no company)."""
    import hashlib
    from django.core.cache import cache
    published = published_index()
    index_digest = hashlib.sha1(json.dumps(
        sorted((p['slug'], p.get('heading') or '', sorted(p.get('company_ids') or [])) for p in published)
    ).encode('utf-8')).hexdigest()[:12]
    digest = hashlib.sha1((question or '').encode('utf-8')).hexdigest()
    key = f'{RELATED_RESULT_KEY}:{index_digest}:{int(company_id or 0)}:{digest}'
    try:
        hit = cache.get(key)
    except Exception:  # noqa: BLE001
        hit = None
    if hit is not None:
        return hit
    asked = _companies_asked_about(question)
    rows = related_answers(question, company_id, published=published, asked_ids=asked or set())
    if asked is None:
        return rows
    try:
        cache.set(key, rows, RELATED_RESULT_TTL)
    except Exception:  # noqa: BLE001
        pass
    return rows


def published_index() -> List[Dict[str, Any]]:
    """Heading, slug, day asked and companies of every published answer,
    cached five minutes (a publish clears the public list, not this)."""
    from django.core.cache import cache
    from . import socrates_publishing as publishing
    from .models.socrates import SocratesDialogue
    key = 'socrates:related_index'
    rows = cache.get(key)
    if rows is None:
        rows = []
        for d in SocratesDialogue.objects.filter(is_public=True).exclude(public_slug=''):
            try:
                ids = publishing.about_company_ids(d)
            except Exception:  # noqa: BLE001
                ids = [d.company_id] if d.company_id else []
            rows.append({'slug': d.public_slug, 'heading': publishing.heading(d) or d.title,
                         'asked_at': d.created_at.isoformat(), 'company_ids': ids})
        cache.set(key, rows, 300)
    return rows

"""
A company a reader asked Socrates for that no tool could resolve (2026-12-07).

Measured that day: 29 names had failed since October, 37 look-ups in all.
Thirteen were companies not on file that readers wanted (Thesis Gold, Aris
Mining, Collective Mining, NexGen Energy ...); three were on file ("LAM.TO"
for Laramide, "Lucas Mining" for Luca Mining, "Mineral Road Discoveries
Inc"). The reader was told "no company by that name" and nobody else was told
anything. For December's new readers the look-up was usually their second
question of three.

What happens now:

- ``record_from_answer`` is called once per answer (the client's
  ``_finish_spend``) with its tool calls. Every "No company matched 'X'"
  becomes a ``CompanyLookupMiss`` under a ``CompanyRequest``; a name and a
  ticker missed in the same answer ("Collective Mining", "CNL") are one
  request. Never raises: an answer must not fail because of its bookkeeping.
- The first miss of a new name by a reader mails the report recipients once
  (``notify``, on the default queue). Later misses raise the count, shown on
  /admin/socrates-questions and in the Monday mail, and mail nothing. The
  owner's own questions are recorded and never mailed.
- The owner settles a request on the page: ``settle_as_company`` ("Same
  as…", or found on file after onboarding) or ``decline``. From then on
  ``company_for`` answers every spelling of it, which is what
  rag_utils.resolve_company asks before giving up.
- ``closest_on_file`` is a hint only. Nothing is corrected by spelling
  alone: the closest name on file to "Aris Mining" is Karus Mining.
- ``refresh_open`` settles requests whose company is on file under the name
  asked (it was onboarded), and ``notify_watchers`` then mails the readers
  who asked to be told ("Email me when it is added"), once each. What the
  look-up finds for any other request today is only a hint for the owner.
- ``merge`` makes two waiting requests one when they are one company asked
  under spellings no rule joins ("Barrick Gold", "American Barrick").
"""

from __future__ import annotations

import difflib
import logging
import os
import re
from datetime import timedelta
from html import escape
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

# "No company matched 'X'." (socrates_tools, ni43101_reports, the news
# processor) and 'No company matches "X"' (indexes, insiders).
MISS_RE = re.compile(r"No company match(?:ed|es) ['\"](.+?)['\"](?:[.\s]|$)")
# A look-up that matched several companies names them after the miss ("No
# company matched 'Silver'. Did you mean: A; B?"; the news processor writes
# "Did you mean one of:"): the company is on file under a fuller name. Not a
# request, not "Email me when it is added", not a question given back
# (2026-12-08; none of the 45 misses on file that day had offered any).
CANDIDATES_RE = re.compile(r"\bDid you mean\b", re.I)
# An exchange suffix on a ticker: "LAM.TO", "WGX.TO", "ABC.V", "XYZ:CNX".
TICKER_SUFFIX_RE = re.compile(r'^([A-Za-z][A-Za-z0-9]{0,5})[.\-:](TO|V|VN|CN|CNX|NE|T|TSX|TSXV|CSE|AX)$', re.I)
_LEGAL = re.compile(r'\b(incorporated|inc|ltd|limited|corp|corporation|plc|llc|co|company|nl|sa|ag)\b\.?', re.I)
_BRACKETS = re.compile(r'\([^)]*\)')
HINT_CUTOFF = 0.82
CAMPAIGN_ADDED = 'company_added'
LABEL_MAX = 200
QUESTION_MAX = 300
# A model sometimes passes a sentence where a name belongs; not a request.
MAX_WORDS = 8


def name_key(name: str) -> str:
    """One key per company however it is typed: case, punctuation, legal
    forms and a bracketed ticker aside. '' for nothing usable."""
    text = _BRACKETS.sub(' ', (name or '').lower())
    text = _LEGAL.sub(' ', text)
    text = re.sub(r'[^a-z0-9]+', ' ', text).strip()
    return text[:160]


# Where each suffix or exchange word lists: the ticker is looked for there
# only. Canada's three as one (readers write ".V" for a TSX name and the
# reverse), every other country apart: "SXG.AX" is an ASX code, and a
# TSXV junior with the same letters is another issuer (code review of
# f9efefc4). None: any exchange; (): none on file can match (a Frankfurt
# code is not the issuer's own ticker).
CANADIAN = ('tsx', 'tsxv', 'cse')
_SUFFIX_EXCHANGES = {**{s: CANADIAN for s in ('TO', 'V', 'VN', 'CN', 'CNX', 'NE', 'T', 'TSX', 'TSXV', 'CSE')},
                     'AX': ('asx',)}
_WORD_EXCHANGES = {'TSX': CANADIAN, 'TSXV': CANADIAN, 'CSE': CANADIAN, 'NEO': CANADIAN, 'ASX': ('asx',),
                   'AIM': ('aim',), 'NYSE': ('nyse', 'nyse_american'), 'NYSEAMERICAN': ('nyse_american', 'nyse'),
                   'NASDAQ': ('nasdaq',), 'OTC': ('otc',), 'OTCQB': ('otc',), 'OTCQX': ('otc',), 'FSE': ()}


def ticker_listing(term: str) -> Optional[Tuple[str, Tuple[str, ...]]]:
    """('LAM', the Canadian exchanges) for 'LAM.TO', ('SXG', ('asx',)) for
    'SXG.AX'; None when the term is not a ticker with an exchange suffix."""
    m = TICKER_SUFFIX_RE.match((term or '').strip())
    return (m.group(1).upper(), _SUFFIX_EXCHANGES[m.group(2).upper()]) if m else None


def bare_ticker(term: str) -> Optional[str]:
    """'LAM' for 'LAM.TO'; None when the term is not a ticker with an
    exchange suffix."""
    listing = ticker_listing(term)
    return listing[0] if listing else None


def one_listed(ticker: str, exchanges: Optional[Tuple[str, ...]] = None, queryset=None):
    """The one company on file with this ticker, on one of ``exchanges``
    when they are known; None when there is none or more than one."""
    from .models import Company
    if exchanges == ():
        return None
    qs = (queryset if queryset is not None else Company.objects.filter(is_deleted=False)).filter(
        ticker_symbol__iexact=ticker)
    if exchanges:
        qs = qs.filter(exchange__in=exchanges)
    rows = list(qs[:2])
    return rows[0] if len(rows) == 1 else None


# A name typed with its listing in brackets: "Aston Bay Holdings (BAY)",
# "Collective Mining (TSXV: CNL)", "Laramide (LAM.TO)". On 2026-12-07, after
# the deploy, "Aston Bay Holdings (BAY)" resolved to nothing while "Aston Bay
# Holdings" and "BAY" each found the company on file.
_BRACKETED = re.compile(r'^(?P<name>[^()]+?)\s*\((?P<inside>[^()]*)\)\s*$')
# An exchange before the ticker needs a colon, a dash or a space after it,
# so "TSXV" alone is not read as the exchange "TSX" and the ticker "V".
_EXCHANGE = r'(?:TSX-?V|TSX|CSE|NEO|NYSE(?:\s+AMERICAN)?|NASDAQ|ASX|AIM|OTC(?:QB|QX)?|FSE)'
_LISTED = re.compile(
    rf'^(?:(?P<exch>{_EXCHANGE})\s*[:\-]\s*|(?P<exch_sp>{_EXCHANGE})\s+)?'
    r'(?P<ticker>[A-Za-z][A-Za-z0-9]{0,5}(?:[.\-:][A-Za-z]{1,4})?)$', re.I)
# A bracket that names only an exchange or a market tier, letters alone
# compared: "(TSXV)", "(TSX-V)", "(OTC Pink)", "(OTC-QB)", "(NYSE American)".
_EXCHANGE_ONLY = frozenset({'TSX', 'TSXV', 'CSE', 'NEO', 'NYSE', 'NYSEAMERICAN', 'NASDAQ', 'ASX', 'AIM', 'OTC',
                            'OTCQB', 'OTCQX', 'OTCPINK', 'PINK', 'FSE'})


class Bracket(NamedTuple):
    name: str
    # None when the bracket holds no listing.
    ticker: Optional[str]
    # Where the ticker lists, from an exchange word or suffix; None: not said.
    exchanges: Optional[Tuple[str, ...]]


def bracket_parts(term: str) -> Optional[Bracket]:
    """(name, ticker, exchanges) for a name typed with a bracket after it;
    the ticker is None when the bracket holds no listing ("(the uranium
    one)") or only an exchange ("(TSX-V)"). An exchange suffix comes off the
    ticker and says where it lists ("(WGX.AX)" is WGX on the ASX); a share
    class does not ("(TECK.B)" stays TECK.B). None when the term has no such
    bracket."""
    m = _BRACKETED.match((term or '').strip())
    if not m:
        return None
    name = m.group('name').strip()
    if not name_key(name):
        return None
    inside = m.group('inside').strip()
    if re.sub(r'[^A-Z]', '', inside.upper()) in _EXCHANGE_ONLY:
        return Bracket(name, None, None)
    listed = _LISTED.match(inside)
    if not listed:
        return Bracket(name, None, None)
    raw = listed.group('ticker')
    word = listed.group('exch') or listed.group('exch_sp')
    exchanges = _WORD_EXCHANGES.get(re.sub(r'[^A-Z]', '', word.upper())) if word else None
    suffixed = ticker_listing(raw)
    if suffixed:
        return Bracket(name, suffixed[0], suffixed[1] if exchanges is None else exchanges)
    return Bracket(name, raw.upper(), exchanges)


def listing_agrees(name: str, company) -> bool:
    """Whether a typed name and a company on file are the same issuer, by the
    share-count check's rule (a distinctive word in common): a ticker in
    brackets is taken only beside a name that agrees, since a listing written
    after another issuer's name is how Karus Mining was filed as Vizsla
    Copper (2026-12-03). A name with no word of two letters or more cannot be
    judged and does not agree (``names_agree`` lets such a name pass)."""
    from .tasks_share_counts import company_names, names_agree
    if not re.search(r'[A-Za-z0-9]{2,}', name or ''):
        return False
    return any(names_agree(name, known) for known in company_names(company))


def offered_candidates(entry: Any) -> bool:
    """Whether a tool call's miss named the companies the name could be."""
    return isinstance(entry, dict) and bool(
        entry.get('candidates') or CANDIDATES_RE.search(str(entry.get('error') or '')))


def missed_label(entry: Any) -> Optional[str]:
    """The name a tool call could not resolve, as asked; None when the call
    did not miss, or missed with candidates (an ambiguous name, on file)."""
    if not isinstance(entry, dict) or offered_candidates(entry):
        return None
    m = MISS_RE.search(str(entry.get('error') or ''))
    return m.group(1) if m else None


def missed_names(tool_log: Iterable[Dict[str, Any]]) -> List[str]:
    """The company names the tool calls of one answer could not resolve, in
    the order asked, each once (by key). A name that matched several
    companies is not one of them."""
    seen, out = set(), []
    for entry in tool_log or []:
        found = missed_label(entry)
        if not found:
            continue
        label = found.strip()[:LABEL_MAX]
        key = name_key(label)
        if not key or key in seen or len(label.split()) > MAX_WORDS:
            continue
        seen.add(key)
        out.append(label)
    return out


def _primary(labels: List[str]) -> str:
    """The spelling a request is shown under: the longest, a name before a
    ticker."""
    return max(labels, key=lambda s: (len(s.split()) > 1, len(s)))


def _ticker_like(label: str) -> bool:
    """A ticker as the model writes one: up to six letters and digits in
    capitals ("CNL", "DMET"), lower case, or with an exchange suffix. A word
    written as a name, a capital then small letters ("Kobo", "Sitka",
    "McEwen"), is a name: until 2026-12-07 it joined another company's
    request when both were missed in one answer."""
    text = (label or '').strip()
    if bare_ticker(text):
        return True
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9]{0,5}', text):
        return False
    return not (text[0].isupper() and any(ch.islower() for ch in text))


def group_names(labels: List[str]) -> List[List[str]]:
    """The spellings of one answer, one group per company. A ticker joins the
    name asked before it ("Collective Mining", then "CNL"), and a name whose
    words are all in another's joins that one ("Denarius", "Denarius
    Metals"). Two names with words of their own are two companies: an answer
    that compares Thesis Gold with Aris Mining misses both, separately."""
    # Names first, in the order asked; then each ticker to the name nearest
    # before it, or after it when it was asked first ("DMET", then "Denarius
    # Metals"). A ticker with no name in the answer stands alone.
    placed: List[Tuple[int, List[str]]] = []   # (position of the group's first name, its spellings)
    for position, label in enumerate(labels):
        if _ticker_like(label):
            continue
        words = set(name_key(label).split())
        home = None
        for _first, group in placed:
            if any(words and (words <= set(name_key(other).split()) or set(name_key(other).split()) <= words)
                   for other in group):
                home = group
                break
        if home is None:
            placed.append((position, [label]))
        else:
            home.append(label)
    alone: List[Tuple[int, List[str]]] = []
    for position, label in enumerate(labels):
        if not _ticker_like(label):
            continue
        before = [g for first, g in placed if first < position]
        after = [g for first, g in placed if first > position]
        if before:
            before[-1].append(label)
        elif after:
            after[0].append(label)
        else:
            alone.append((position, [label]))
    return [group for _first, group in sorted(placed + alone, key=lambda item: item[0])]


def missed_companies(tool_log: Iterable[Dict[str, Any]]) -> List[str]:
    """One name per company the answer could not find, for the page's
    "Email me when it is added": the name, not also its ticker."""
    return [_primary(group) for group in group_names(missed_names(tool_log))]


# A search the model runs to find a missed company under another name. Its
# rows are candidates, which the answers of 2026-11 set aside each time
# ("the nearest match, Eminent Gold, isn't a real match"): not a finding.
LOOKUP_AIDS = frozenset({'mining_find_companies_by_description'})


def only_not_on_file(tool_log: Iterable[Dict[str, Any]]) -> bool:
    """True when an answer's only finding is that a company is not on file:
    at least one company look-up missed, and no tool call found anything
    but a look-up aid's candidates. Such an answer gives the reader's
    question back (the owner's decision of 2026-12-08; core/views/ai_chat.py).

    Replayed over the 26 stored answers with a missed look-up that day: 9
    readers' answers qualify (Thesis Gold, Westgold, NexGen, Coeur, Denison
    twice ...), each one "not on file" and nothing else. An answer that
    read web results, news or another company's data still counts, as does
    one that found the company on a second try ("lucas mining", "LAM.TO")."""
    entries = [e for e in tool_log or [] if isinstance(e, dict)]
    if not any(missed_label(e) for e in entries):
        return False
    # Candidates offered for an ambiguous name are a finding: the answer
    # could say which companies on file the name might be.
    if any(offered_candidates(e) for e in entries):
        return False
    return not any(e.get('found') is True and e.get('tool') not in LOOKUP_AIDS for e in entries)


def company_for(term: str):
    """The company the owner said this spelling is, or None. Read by
    rag_utils.resolve_company before it gives up; never raises."""
    try:
        from .models import CompanyRequestSpelling
        key = name_key(term)
        if not key:
            return None
        row = (CompanyRequestSpelling.objects
               .filter(key=key, request__status__in=('alias', 'onboarded'), request__company__isnull=False)
               .select_related('request__company').first())
        company = row.request.company if row else None
        return company if company is not None and not company.is_deleted else None
    except Exception:  # noqa: BLE001
        logger.exception('[COMPANY REQUEST] alias look-up failed')
        return None


def closest_on_file(label: str) -> Tuple[Optional[Any], str]:
    """(company, kind) for the owner to look at, never applied: a ticker that
    carries an exchange suffix, else the closest name by spelling."""
    from .models import Company
    qs = Company.objects.filter(is_deleted=False)
    listing = ticker_listing(label)
    if listing:
        company = one_listed(*listing, queryset=qs)
        if company is not None:
            return company, 'ticker_suffix'
    key = name_key(label)
    if not key or len(key) < 4:
        return None, ''
    names = {}
    for cid, name in qs.values_list('id', 'name'):
        names.setdefault(name_key(name), cid)
    close = difflib.get_close_matches(key, list(names.keys()), n=1, cutoff=HINT_CUTOFF)
    if close:
        return qs.filter(pk=names[close[0]]).first(), 'close_spelling'
    return None, ''


def record_from_answer(*, user, source: str, question: str, tool_calls: Iterable[Dict[str, Any]]) -> List[int]:
    """Record the failed company look-ups of one answer. Returns the ids of
    the requests touched. Never raises."""
    try:
        if source not in ('chat', '', None):
            return []  # a preset check or the Saturday re-ask is not a reader asking
        calls = [c for c in (tool_calls or []) if isinstance(c, dict)]
        touched: List[int] = []
        for labels in group_names(missed_names(calls)):
            touched += _record(user, question, labels, calls)
        return touched
    except Exception:  # noqa: BLE001
        logger.exception('[COMPANY REQUEST] could not record a failed look-up')
        return []


def _lock_keys(keys: Iterable[str]) -> None:
    """A transaction-scoped Postgres advisory lock per name key, in a fixed
    order so two transactions never wait on each other in a ring. Nothing on
    another database (the tests run on Postgres, as production does)."""
    from django.db import connection
    if connection.vendor != 'postgresql':
        return
    with connection.cursor() as cursor:
        for key in sorted({k for k in keys if k}):
            cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'company_request:{key}'])


def _record(user, question: str, labels: List[str], tool_calls: List[Dict[str, Any]],
            when=None, notify: bool = True) -> List[int]:
    """One company's spellings from one answer. ``when`` and ``notify=False``
    are the backfill's: the look-up's own time, and no mail about a name the
    owner is being shown in a list."""
    from .models import CompanyLookupMiss, CompanyRequest, CompanyRequestSpelling

    by_staff = bool(user is not None and (getattr(user, 'is_superuser', False) or getattr(user, 'is_staff', False)))
    tool_of = {}
    for entry in tool_calls:
        missed = missed_label(entry)
        if missed:
            tool_of.setdefault(name_key(missed), (entry.get('tool') or '')[:60])
    now = when or timezone.now()
    new_request = None
    with transaction.atomic():
        keys = [name_key(s) for s in labels]
        # Two answers missing the same new name at once would each find no
        # spelling and each open a request (two notices, one request with no
        # spelling): a lock per name key, held to the end of the transaction,
        # puts the second after the first, which then finds its spelling.
        _lock_keys(keys)
        # The spelling row is locked, and its request read after the lock: a
        # merge moves spellings under their lock and then deletes the source,
        # so a look-up recorded meanwhile waits and lands on the request the
        # spelling belongs to once the merge is done (``merge``).
        found = (CompanyRequestSpelling.objects.select_for_update()
                 .filter(key__in=keys).order_by('id').first())
        if found is not None:
            request = CompanyRequest.objects.get(pk=found.request_id)
        else:
            request = CompanyRequest.objects.create(
                label=_primary(labels), first_asked_at=now, last_asked_at=now,
                notified_at=None if notify else now)
            new_request = request
        for label, key in zip(labels, keys):
            CompanyRequestSpelling.objects.get_or_create(key=key, defaults={'request': request, 'label': label})
            event = CompanyLookupMiss.objects.create(
                request=request, asked_as=label, tool=tool_of.get(key, ''),
                user=user if getattr(user, 'pk', None) else None, by_staff=by_staff,
                question=(question or '')[:QUESTION_MAX])
            if when is not None:
                CompanyLookupMiss.objects.filter(pk=event.pk).update(created_at=when)
        CompanyRequest.objects.filter(pk=request.pk).update(last_asked_at=now)
        if new_request is not None:
            company, kind = closest_on_file(new_request.label)
            if company is not None:
                CompanyRequest.objects.filter(pk=request.pk).update(hint_company=company, hint_kind=kind)
    # One mail per name, for a reader's miss: the first reader to ask for a
    # name the owner's own question opened still mails it.
    if notify and not by_staff and request.status == 'new' and request.notified_at is None:
        request_id = request.pk
        transaction.on_commit(lambda: _queue_notice(request_id))
    return [request.pk]


def backfill(apply: bool = False, report=None) -> Dict[str, int]:
    """Rebuild the requests from the stored answers: every look-up that
    failed before this module existed (29 names on 2026-12-07). Nothing is
    mailed: the names are for the page's list. A dry run by default; refused
    with ``apply`` once any request is on file, so it cannot double them."""
    from .models import CompanyRequest
    from .models.socrates import SocratesTurn

    say = report or (lambda line: logger.info('[COMPANY REQUEST] %s', line))
    counts = {'answers': 0, 'look_ups': 0, 'companies': 0}
    if apply and CompanyRequest.objects.exists():
        say('Requests are already on file: nothing done.')
        return counts
    seen = set()
    turns = (SocratesTurn.objects.filter(role='assistant').select_related('dialogue__user')
             .order_by('id'))
    for turn in turns.iterator(chunk_size=500):
        names = missed_names(turn.tool_log)
        if not names:
            continue
        counts['answers'] += 1
        question = (SocratesTurn.objects.filter(dialogue_id=turn.dialogue_id, role='user', id__lt=turn.id)
                    .order_by('-id').values_list('content', flat=True).first()) or ''
        for labels in group_names(names):
            counts['look_ups'] += len(labels)
            key = name_key(_primary(labels))
            if key not in seen:
                seen.add(key)
                say(f"{timezone.localtime(turn.created_at):%Y-%m-%d}  {'; '.join(labels)}")
            if apply:
                _record(turn.dialogue.user, question, labels, list(turn.tool_log or []),
                        when=turn.created_at, notify=False)
    counts['companies'] = CompanyRequest.objects.count() if apply else len(seen)
    return counts


def _queue_notice(request_id: int) -> None:
    try:
        from .tasks_reader_questions import notify_company_request_task
        notify_company_request_task.delay(request_id)
    except Exception:  # noqa: BLE001
        logger.exception('[COMPANY REQUEST] could not queue the notice for request %s', request_id)


def reader_label(user) -> str:
    """How a reader is named to the owner: a number and a role, never a name
    or an address (the owner's choice, 2026-12-07)."""
    if user is None:
        return 'A reader'
    role = (getattr(user, 'user_type', '') or '').replace('_', ' ') or 'reader'
    joined = getattr(user, 'date_joined', None)
    when = ''
    if joined:
        day = timezone.localtime(joined)
        when = f", joined {day:%b} {day.day}"
    return f"Reader {user.pk} · {role}{when}"


def request_stats(request) -> Dict[str, int]:
    events = request.events.all()
    readers = {e.user_id for e in events if not e.by_staff and e.user_id}
    return {'misses': len(events), 'readers': len(readers),
            'by_staff': sum(1 for e in events if e.by_staff)}


def notice_text(request) -> Tuple[str, str]:
    """(subject, body) of the one mail about a new name."""
    from .socrates_emails import SITE_URL
    spellings = [s.label for s in request.spellings.all()]
    first = request.events.filter(by_staff=False).select_related('user').order_by('created_at').first()
    lines = [
        f"A reader asked Socrates about a company he could not find: {request.label}",
        '',
    ]
    if len(spellings) > 1:
        lines.append('Asked as: ' + '; '.join(spellings))
    if first is not None:
        lines.append(f"Who: {reader_label(first.user)}")
        if first.question:
            lines.append(f"Their question: {first.question}")
    if request.hint_company_id:
        kind = {
            'ticker_suffix': 'the same ticker without its exchange suffix',
            RESOLVES_NOW: 'what Socrates finds for it now; confirm it on the page, nothing was changed',
        }.get(request.hint_kind, 'the closest name on file by spelling; a hint only, nothing was changed')
        lines += ['', f"On file: {request.hint_company.name} ({kind})."]
    else:
        lines += ['', 'Nothing on file is close to that name.']
    lines += [
        '',
        'Onboard it, say which company on file it is, or mark it "Not for us":',
        f"{SITE_URL}/admin/socrates-questions?tab=gaps",
        '',
        'One mail per name: if it is asked for again the count goes up on that page '
        'and in the Monday mail.',
    ]
    return f"Asked for, not on file: {request.label}", '\n'.join(lines)


def notify(request_id: int) -> bool:
    """Mail the report recipients about a new request, once. The claim is a
    conditional UPDATE, so a redelivered task mails nothing."""
    from .models import CompanyRequest
    from .notifications import _deliver
    from .socrates_quality import report_recipients

    now = timezone.now()
    if not CompanyRequest.objects.filter(pk=request_id, notified_at__isnull=True, status='new').update(notified_at=now):
        return False
    request = CompanyRequest.objects.select_related('hint_company').get(pk=request_id)
    subject, text = notice_text(request)
    html = '<pre style="font: 14px/1.5 sans-serif; white-space: pre-wrap">' + escape(text) + '</pre>'
    sent = False
    for email in report_recipients():
        try:
            _deliver(f"[JMI] {subject}", text, html, email)
            sent = True
        except Exception:  # noqa: BLE001
            logger.exception('[COMPANY REQUEST] could not mail the notice for request %s', request_id)
    if not sent:
        # Nothing went out: leave it to be mailed by the next miss or run.
        CompanyRequest.objects.filter(pk=request_id, notified_at=now).update(notified_at=None)
    return sent


# ---------------------------------------------------------------- deciding

def settle_as_company(request, company, *, status: str, by=None, note: str = '',
                      only_if_open: bool = False) -> bool:
    """The request is this company on file: 'alias' (another spelling) or
    'onboarded' (added since it was asked for). Every spelling of the request
    resolves to it from now on, and the readers waiting on it are mailed.

    ``only_if_open`` is the refresh's: the request is settled only if it is
    still waiting and the owner has not reopened it, judged in the UPDATE
    itself, so a decision the owner makes while a refresh runs is never
    overwritten. Returns whether the request was settled."""
    from .models import CompanyRequest
    assert status in ('alias', 'onboarded')
    rows = CompanyRequest.objects.filter(pk=request.pk)
    if only_if_open:
        rows = rows.filter(status='new', decided_at__isnull=True)
    if not rows.update(status=status, company=company, decided_at=timezone.now(), decided_by=by,
                       note=(note or '')[:300]):
        return False
    request.refresh_from_db()
    request_id = request.pk
    transaction.on_commit(lambda: _queue_watchers(request_id))
    return True


def decline(request, *, by=None, note: str = '') -> None:
    from .models import CompanyRequest
    CompanyRequest.objects.filter(pk=request.pk).update(
        status='declined', company=None, decided_at=timezone.now(), decided_by=by, note=(note or '')[:300])
    request.refresh_from_db()


def reopen(request, *, by=None) -> None:
    """Back to Waiting, and kept there: a request the owner reopened has a
    ``decided_at`` while it is new, and ``refresh_open`` leaves it alone, or
    the next load of the page would settle it again."""
    from .models import CompanyRequest
    CompanyRequest.objects.filter(pk=request.pk).update(
        status='new', company=None, decided_at=timezone.now(), decided_by=by, note='Reopened')
    request.refresh_from_db()


def merge(source, into) -> None:
    """Two requests that are one company, split by spelling across answers
    ("Barrick Gold" beside "American Barrick; Barrick", 2026-12-07). The
    source's spellings, look-ups and readers waiting move to ``into`` and the
    source is deleted; ``into`` keeps its status and its decision. Into a
    request settled as a company, the moved spellings resolve to it from then
    on and anyone waiting who has not been mailed is mailed once. A reader
    waiting on both keeps one row, the one already on ``into``.

    Only a waiting request is merged: a settled one carries a decision, and
    moving its spellings would drop it without a word (ValueError). The
    spellings are locked before the requests, as ``_record`` locks them, so a
    look-up recorded meanwhile waits and lands on ``into``. Raises
    CompanyRequest.DoesNotExist when either request is gone."""
    from .models import CompanyLookupMiss, CompanyRequest, CompanyRequestSpelling, CompanyRequestWatcher
    if source.pk == into.pk:
        raise ValueError('A request cannot be merged into itself.')
    with transaction.atomic():
        list(CompanyRequestSpelling.objects.select_for_update()
             .filter(request_id__in=[source.pk, into.pk]).only('id'))
        source = CompanyRequest.objects.select_for_update().get(pk=source.pk)
        into = CompanyRequest.objects.select_for_update().get(pk=into.pk)
        if source.status != 'new':
            raise ValueError('Only a waiting request can join another: this one is already decided. '
                             'Reopen it first.')
        CompanyRequestSpelling.objects.filter(request=source).update(request=into)
        CompanyLookupMiss.objects.filter(request=source).update(request=into)
        waiting = CompanyRequestWatcher.objects.filter(request=into).values_list('user_id', flat=True)
        CompanyRequestWatcher.objects.filter(request=source, user_id__in=list(waiting)).delete()
        CompanyRequestWatcher.objects.filter(request=source).update(request=into)
        updates = {'first_asked_at': min(source.first_asked_at, into.first_asked_at),
                   'last_asked_at': max(source.last_asked_at, into.last_asked_at)}
        # The owner was mailed about this company under the other spelling:
        # a later reader miss of it is a repeat, not a new name.
        if into.notified_at is None and source.notified_at is not None:
            updates['notified_at'] = source.notified_at
        if into.hint_company_id is None and source.hint_company_id is not None:
            updates.update(hint_company_id=source.hint_company_id, hint_kind=source.hint_kind)
        # A source the owner reopened keeps the target waiting for the owner
        # too: its spellings would otherwise be settled by the next refresh on
        # the very name the owner reopened it to stop.
        if source.decided_at is not None and into.status == 'new' and into.decided_at is None:
            updates.update(decided_at=source.decided_at, decided_by_id=source.decided_by_id, note=source.note)
        CompanyRequest.objects.filter(pk=into.pk).update(**updates)
        source.delete()
        if into.status in ('alias', 'onboarded') and into.company_id:
            into_id = into.pk
            transaction.on_commit(lambda: _queue_watchers(into_id))


def _queue_watchers(request_id: int) -> None:
    try:
        from .tasks_reader_questions import notify_request_watchers_task
        notify_request_watchers_task.delay(request_id)
    except Exception:  # noqa: BLE001
        logger.exception('[COMPANY REQUEST] could not queue the readers of request %s', request_id)


def refresh_open(report=None, hints: bool = True) -> Dict[str, int]:
    """Settle the open requests whose company is on file now under the name
    asked, and point the rest at what the look-up finds for them today.
    Called by the page's list, nightly and by the command.

    Settled by itself, as 'onboarded' (``_on_file_now``): the request's name
    is a company's name, legal form aside ("Thesis Gold" is "Thesis Gold
    Inc."), or a plain ticker whose company's name agrees with the request's
    names. Nothing else is settled by code. What rag_utils.resolve_company
    now finds for a spelling (a ticker with its exchange suffix, a name with
    its listing in brackets, a looser match) becomes the request's hint,
    "Socrates now finds this as X", for the owner to confirm with Same as…:
    an alias made by code would outrank the right company's own name in
    resolve_company once that company is onboarded under a near spelling
    (code review of 271e28b9, 2026-12-07). A request the owner reopened is
    the owner's and is left alone; the settle itself checks that in its
    UPDATE, so a decision made while this runs stands.

    ``hints=False`` skips the hint pass: the nightly task runs on the default
    worker, whose memory cap the import of rag_utils (tiktoken, the Anthropic
    client, the embedding and reranking modules) does not fit; the page's
    own load computes them."""
    from .models import CompanyRequest
    say = report or (lambda line: logger.info('[COMPANY REQUEST] %s', line))
    counts = {'open': 0, 'onboarded': 0, 'hinted': 0}
    for request in CompanyRequest.objects.filter(status='new').prefetch_related('spellings', 'events'):
        counts['open'] += 1
        if request.decided_at is not None:
            continue  # reopened by the owner
        try:
            company = _on_file_now(request)
            if company is not None:
                with transaction.atomic():
                    settled = settle_as_company(request, company, status='onboarded', note='Found on file',
                                                only_if_open=True)
                if settled:
                    counts['onboarded'] += 1
                    say(f"request {request.pk} ({request.label}) is on file now: {company.name}")
                continue
            if hints and _refresh_hint(request):
                counts['hinted'] += 1
                say(f"request {request.pk} ({request.label}): hint now {request.hint_kind or 'none'}")
        except CompanyRequest.DoesNotExist:
            continue  # merged into another while this ran
    return counts


def _refresh_hint(request) -> bool:
    """Point the card at what the look-up finds today, or, when a hint of that
    kind no longer holds (the company was renamed, deleted, or another took
    its ticker), back to the spelling hint. Returns whether a row changed."""
    from .models import CompanyRequest
    found = _found_now(request)
    if found is not None:
        hint = (found, RESOLVES_NOW)
    elif request.hint_kind == RESOLVES_NOW:
        hint = closest_on_file(request.label)
    else:
        return False
    company, kind = hint
    if (request.hint_company_id, request.hint_kind) == (getattr(company, 'pk', None), kind):
        return False
    changed = CompanyRequest.objects.filter(pk=request.pk, status='new', decided_at__isnull=True).update(
        hint_company=company, hint_kind=kind)
    if changed:
        request.hint_company, request.hint_kind = company, kind
    return bool(changed)


# The hint for a spelling the look-up answers today, though no rule settled it.
RESOLVES_NOW = 'resolves_now'


def _request_names(request) -> List[str]:
    """Every form the request was asked in: its spellings (one label a key)
    and the look-ups' own wording, where a bracket or a suffix the key drops
    may be kept ("Collective Mining" first, "Collective Mining (TSXV: CNL)"
    later)."""
    seen, out = set(), []
    for label in [s.label for s in request.spellings.all()] + [e.asked_as for e in request.events.all()]:
        label = (label or '').strip()
        if label and label.lower() not in seen:
            seen.add(label.lower())
            out.append(label)
    return out


# Legal forms dropped when two names are compared for the same company.
_LEGAL_WORDS = frozenset({'corp', 'corporation', 'inc', 'incorporated', 'ltd', 'limited', 'co', 'company',
                          'plc', 'llc', 'sa', 'ag', 'nl', 'the', 'and'})


def full_key(name: str) -> str:
    """A name's words less its legal form, a bracket's words kept: "Thesis
    Gold Inc." and "thesis gold" are one; "Xyz Resources (Canada) Inc." and
    "Xyz Resources Ltd." are two (rag_utils._name_key's rule)."""
    return ' '.join(w for w in re.findall(r'[a-z0-9]+', (name or '').casefold()) if w not in _LEGAL_WORDS)


def _one_named(key: str, ticker: Optional[str] = None, exchanges: Optional[Tuple[str, ...]] = None):
    """The one company whose name, legal name or a former name is ``key``
    legal form aside, and whose ticker is ``ticker`` when one is given and
    can be compared: a listing on another market than the company's own
    ("Thesis Gold (OTCQX: TGOLF)" for a TSX-V company) says nothing about
    its ticker here."""
    from django.db.models import Q

    from .models import Company
    if len(key) < 2:
        return None
    first = key.split()[0]
    pool = Company.objects.filter(is_deleted=False).filter(
        Q(name__icontains=first) | Q(legal_name__icontains=first) | Q(former_names__icontains=first))[:200]
    same = [c for c in pool
            if key in {full_key(c.name), full_key(c.legal_name or '')} | {full_key(n) for n in c.former_names_list}]
    if ticker:
        same = [c for c in same
                if (c.ticker_symbol or '').upper() == ticker or (exchanges and c.exchange not in exchanges)]
    return same[0] if len(same) == 1 else None


def _on_file_now(request):
    """A company on file under the name the request was asked as, legal form
    aside ("Thesis Gold" asked, "Thesis Gold Inc." onboarded), a bracketed
    listing counting only when the company's ticker is the one in it
    ("Thesis Gold (TAU)"); or under a plain ticker the request was asked as
    when that company's name agrees with the request's names (or the request
    has no name: a ticker alone). Never the spelling hint: "Aris Mining" is
    not Karus Mining."""
    from .models import Company
    qs = Company.objects.filter(is_deleted=False)
    labels = _request_names(request)
    names = [label for label in labels if not _ticker_like(label)]
    for label in names:
        exact = Company.find_by_exact_name(label, queryset=qs)
        if exact is not None:
            return exact
        parts = bracket_parts(label)
        company = (_one_named(full_key(parts.name), parts.ticker, parts.exchanges) if parts and parts.ticker
                   else _one_named(full_key(label)))
        if company is not None:
            return company
    for label in labels:
        if ' ' in label or len(label) > 6 or bare_ticker(label):
            continue
        company = one_listed(label.upper(), queryset=qs)
        if company is not None and (not names or any(listing_agrees(n, company) for n in names)):
            return company
    return None


def _found_now(request):
    """What rag_utils.resolve_company answers today for any form the request
    was asked in, or None. A hint only, and a ticker's answer only when its
    company's name agrees with the request's names, as ``_on_file_now``
    requires: "Thesis Gold" asked with "LAM" is not a hint for Laramide."""
    from mcp_servers.rag_utils import resolve_company
    asked = _request_names(request)
    names = [label for label in asked if not _ticker_like(label)]
    for label in asked:
        company, _candidates = resolve_company(label)
        if company is None:
            continue
        if _ticker_like(label) and names and not any(listing_agrees(n, company) for n in names):
            continue
        return company
    return None


# ---------------------------------------------------------------- readers

def watch(user, name: str, question: str = '') -> Tuple[Optional[Dict], Optional[str]]:
    """A reader's "Email me when {name} is added". (state, error). The name
    must be one a tool failed on: a request with that spelling exists."""
    from .models import CompanyRequestSpelling, CompanyRequestWatcher
    key = name_key(name)
    spelling = (CompanyRequestSpelling.objects.select_related('request').filter(key=key).first()
                if key else None)
    if spelling is None:
        return None, 'Socrates has not looked for a company by that name.'
    request = spelling.request
    if request.status in ('alias', 'onboarded') and request.company_id:
        return {'watching': False, 'on_file': True, 'label': request.label}, None
    question = re.sub(r'\s+', ' ', (question or '')).strip()[:500]
    CompanyRequestWatcher.objects.update_or_create(
        request=request, user=user, defaults={'question': question})
    return {'watching': True, 'on_file': False, 'label': request.label}, None


def unwatch(user, name: str) -> int:
    from .models import CompanyRequestWatcher
    deleted, _ = CompanyRequestWatcher.objects.filter(
        user=user, request__spellings__key=name_key(name), sent_at__isnull=True).delete()
    return deleted


def added_url(watcher) -> str:
    from .socrates_emails import SITE_URL, ask_url
    company = watcher.request.company
    if watcher.question:
        return ask_url(watcher.question, CAMPAIGN_ADDED, company.id if company else None)
    return (f"{SITE_URL}/companies/{company.id}-{company.slug}"
            f"?utm_source=email&utm_medium=email&utm_campaign={CAMPAIGN_ADDED}")


def added_subject(watcher) -> str:
    return f"{watcher.request.company.name} is on Junior Mining Intelligence now"


def added_text(watcher, unsubscribe_url: str, postal_address: str) -> str:
    company = watcher.request.company
    asked = f'You asked Socrates about "{watcher.request.label}"'
    lines = [
        f"{asked} and he could not find it. {company.name} is on file now.",
        '',
    ]
    if watcher.question:
        lines += ['Your question, ready to ask (the link types it in; it is not sent until you send it):',
                  watcher.question, added_url(watcher)]
    else:
        lines += ["Its page:", added_url(watcher)]
    lines += [
        '',
        'You are getting this one note because you asked for it under that answer.',
        f"Unsubscribe from all emails: {unsubscribe_url}",
        postal_address,
    ]
    return '\n'.join(lines)


def added_html(watcher, unsubscribe_url: str, postal_address: str) -> str:
    company = watcher.request.company
    url = escape(added_url(watcher))
    question = (f'<p style="margin:16px 0 8px;color:#475569;">Your question, ready to ask:</p>'
                f'<p style="margin:0 0 16px;font-size:16px;color:#0f172a;"><em>{escape(watcher.question)}</em></p>'
                if watcher.question else '')
    button = 'Ask it now' if watcher.question else f'Open {escape(company.name)}'
    return f"""<div style="font-family:Arial,Helvetica,sans-serif;max-width:560px;margin:0 auto;color:#0f172a;">
  <p style="font-size:16px;line-height:1.5;">You asked Socrates about
  &ldquo;{escape(watcher.request.label)}&rdquo; and he could not find it.
  <strong>{escape(company.name)}</strong> is on file now.</p>
  {question}
  <p><a href="{url}" style="display:inline-block;background:#d4a12a;color:#0f172a;text-decoration:none;
  font-weight:bold;padding:12px 20px;border-radius:8px;">{button}</a></p>
  <p style="font-size:13px;color:#64748b;">The link types the question in. Nothing is sent until you send it.</p>
  <p style="font-size:12px;color:#94a3b8;line-height:1.5;margin-top:28px;">
  You are getting this one note because you asked for it under that answer.<br>
  <a href="{escape(unsubscribe_url)}" style="color:#94a3b8;">Unsubscribe from all emails</a><br>
  {escape(postal_address)}</p>
</div>"""


def notify_watchers(request_id: int, apply: bool = True, report=None) -> Dict[str, int]:
    """Mail the readers waiting on a settled request, once each. A row is
    claimed before its send; a failed send is not tried again. Refused
    without OUTREACH_POSTAL_ADDRESS, as every reader email is (CASL)."""
    from .email_service import EmailService, add_utm
    from .models import CompanyRequest, CompanyRequestWatcher
    from .socrates_emails import NOTE_FROM, SITE_URL
    from .views.dashboard import all_email_token

    say = report or (lambda line: logger.info('[COMPANY REQUEST] %s', line))
    counts = {'waiting': 0, 'sent': 0, 'failed': 0, 'skipped': 0}
    request = CompanyRequest.objects.select_related('company').filter(pk=request_id).first()
    if request is None or request.company_id is None or request.status not in ('alias', 'onboarded'):
        return counts
    postal_address = os.getenv('OUTREACH_POSTAL_ADDRESS', '').strip()
    rows = list(CompanyRequestWatcher.objects.filter(request=request, sent_at__isnull=True, outcome='')
                .select_related('user', 'request__company'))
    counts['waiting'] = len(rows)
    for row in rows:
        user = row.user
        if not apply:
            say(f"would mail user {user.pk} about request {request.pk}")
            continue
        usable = user.is_active and (user.email or '').strip() and postal_address and EmailService.is_configured()
        outcome = 'sent' if usable else 'skipped'
        if not CompanyRequestWatcher.objects.filter(pk=row.pk, sent_at__isnull=True, outcome='').update(
                outcome=outcome, sent_at=timezone.now() if usable else None):
            continue
        if not usable:
            counts['skipped'] += 1
            say(f"not mailed: user {user.pk} (inactive, no address, or no postal address configured)")
            continue
        try:
            unsubscribe_url = f'{SITE_URL}/api/email/unsubscribe/?token={all_email_token(user)}'
            ok = EmailService._send_html(
                user.email, added_subject(row),
                add_utm(added_html(row, unsubscribe_url, postal_address), CAMPAIGN_ADDED),
                added_text(row, unsubscribe_url, postal_address),
                log_label=f'company-added note to user {user.pk}', from_email=NOTE_FROM)
        except Exception:  # noqa: BLE001
            logger.exception('[COMPANY REQUEST] note to user %s failed', user.pk)
            ok = False
        if ok:
            counts['sent'] += 1
            say(f"mailed user {user.pk} about request {request.pk}")
        else:
            CompanyRequestWatcher.objects.filter(pk=row.pk).update(outcome='failed', sent_at=None)
            counts['failed'] += 1
    return counts


# ---------------------------------------------------------------- the page

def request_row(request) -> Dict[str, Any]:
    stats = request_stats(request)
    events = list(request.events.all())
    readers_first = next((e for e in sorted(events, key=lambda e: e.created_at) if not e.by_staff), None)
    return {
        'id': request.id, 'label': request.label, 'status': request.status,
        'spellings': [s.label for s in request.spellings.all()],
        'company': _brief(request.company), 'hint': _brief(request.hint_company),
        'hint_kind': request.hint_kind,
        'first_asked_at': request.first_asked_at.isoformat(),
        'last_asked_at': request.last_asked_at.isoformat(),
        'notified_at': request.notified_at.isoformat() if request.notified_at else None,
        'decided_at': request.decided_at.isoformat() if request.decided_at else None,
        'note': request.note,
        'question': readers_first.question if readers_first else (events[-1].question if events else ''),
        'watchers': len(request.watchers.all()),
        **stats,
    }


def _brief(company):
    if company is None:
        return None
    return {'id': company.id, 'name': company.name, 'slug': company.slug,
            'ticker': company.ticker_symbol, 'exchange': company.exchange}


def list_requests(status: Optional[str] = None) -> List[Dict[str, Any]]:
    from .models import CompanyRequest
    qs = (CompanyRequest.objects.select_related('company', 'hint_company')
          .prefetch_related('spellings', 'events', 'watchers'))
    if status:
        qs = qs.filter(status=status)
    rows = [request_row(r) for r in qs[:500]]
    # What most readers asked for first; among those, the most recent.
    rows.sort(key=lambda r: r['last_asked_at'], reverse=True)
    rows.sort(key=lambda r: r['readers'], reverse=True)
    return rows


def mail_lines(days: int = 7) -> List[str]:
    """The Monday mail's section: names waiting for a decision."""
    try:
        rows = list_requests('new')
    except Exception:  # noqa: BLE001
        logger.exception('[COMPANY REQUEST] mail lines failed')
        return []
    if not rows:
        return []
    since = (timezone.now() - timedelta(days=days)).isoformat()
    lines = ['', f"Asked for, not on file: {len(rows)} waiting for a decision "
                 f"({sum(1 for r in rows if r['first_asked_at'] >= since)} new in the period)"]
    for r in rows[:20]:
        hint = f"; {hint_words(r['hint_kind'])}: {r['hint']['name']}" if r['hint'] else ''
        lines.append(f"  {r['label']:<34} {r['readers']} readers, {r['misses']} look-ups, "
                     f"last {r['last_asked_at'][:10]}{hint}")
    return lines


def hint_words(kind: str) -> str:
    """How a hint is named in a list, by what it is."""
    return {'ticker_suffix': 'on file as', RESOLVES_NOW: 'Socrates now finds'}.get(kind, 'closest on file')

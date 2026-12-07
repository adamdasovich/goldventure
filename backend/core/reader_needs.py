"""
Reader Needs: what readers wanted from Socrates, whether they got it, and
what to change (2026-12-07).

The owner asked for something that reads the questions and, on a regular
basis, comes up with ideas to serve readers better. A weekly "summarise the
questions" prompt would repeat itself, cite nothing and forget what was
decided. This keeps a record and keeps score:

1. A **case** per reader question (nightly). core/reader_questions.py gives
   the facts of the stored turn: a failed look-up, tools that found nothing,
   a slow or cut-off answer, the same question asked again minutes later.
   One model call (``label_case``) adds what the reader wanted in a neutral
   phrase, whether they got it, and why not, from fixed lists.
2. **Needs** that persist. ``cluster`` files every case under a need on file
   or opens a new one, so evidence builds across weeks: at about 24 reader
   questions a week, one week says little. A need holds served cases too,
   which is what lets it be scored after a change ships.
3. At most ``MAX_PROPOSALS`` **proposals** each Monday (``propose``), for
   needs with unserved questions from ``MIN_READERS`` distinct readers or
   more. The model writes the words; code supplies every count and drops a
   proposal that cites a case its need does not hold. "Nothing new" is a
   valid week.
4. BACKLOG.md stays the only to-do list. A proposal comes with a ready line
   carrying ``need:<id>``; ``backlog_status`` reads the deployed file to see
   which needs are planned or done. A declined need is proposed again only
   when the readers behind it have doubled.
5. It keeps score. Once a need's line is done, ``score`` counts the
   questions of that kind asked since against those before: "since shipped:
   6 asked, 5 served; before: 1 of 7".

A chip (the site's own suggested wording) counts for less than a typed
question (``CHIP_WEIGHT``), and only typed questions count toward
``MIN_READERS``. The owner's own questions are never read.

Model: Claude Opus 5.5 for all three calls, as financing_extraction.py calls
it (strict tool, tool_choice auto, effort through extra_body: the pinned SDK
has no typed output_config). Not claude-sonnet-5: core/anthropic_usage.py
compares that model's bill with the Socrates ledger alone. Every call's
usage is summed into a ``ReaderNeedsRun`` row.

The pure functions (``label_case``, ``cluster``, ``propose``, ``qualifying``)
take and return plain dicts, so a trial runs them over production's
questions with no table of this module in place (the first run, 2026-12-07).
"""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from django.utils import timezone

logger = logging.getLogger(__name__)

VERSION = 1
MODEL = 'claude-opus-5-5'
# US$ per million tokens (claude-api skill table, 2026-11-03): input, output,
# cache read, 5-minute cache write.
PRICES = {'claude-opus-5-5': (Decimal('4'), Decimal('20'), Decimal('0.20'), Decimal('5'))}
MAX_TOKENS = 16_000
ANSWER_CHARS = 12_000
MAX_PROPOSALS = 3
MIN_READERS = 2
CHIP_WEIGHT = 0.5
EXAMPLES_PER_NEED = 10
BACKLOG_LINE_CHARS = 220

INTENTS = ['company_lookup', 'company_question', 'screen', 'ranking_or_advice', 'news_or_event',
           'person', 'market_or_index', 'how_to_or_definition', 'platform_question', 'data_dispute', 'other']
SERVED = ['yes', 'partly', 'no']
REASONS = ['none', 'company_not_on_file', 'document_not_on_file', 'data_not_collected', 'no_tool_for_it',
           'answer_fell_short', 'too_slow_or_cut_off', 'question_unclear', 'advice_declined', 'out_of_scope']
KINDS = ['coverage', 'data', 'tool', 'screen', 'answer', 'navigation', 'content', 'scope', 'other']
EFFORTS = ['S', 'M', 'L']

PLATFORM = (
    "Junior Mining Intelligence is a research site about junior mining companies listed in Canada "
    "(TSX, TSX-V, CSE; a few on ASX and US exchanges): about 420 companies, their press releases, "
    "technical reports, financial filings, financings, insider filings, share prices and five market "
    "indexes. Ask Socrates is its research assistant: a reader types a question, Socrates calls the "
    "site's tools and answers with sources. He cites and does not recommend. A free reader has three "
    "questions a day."
)

LABEL_SYSTEM = PLATFORM + """

You are reading one question a reader put to Socrates, with his answer and what the stored record says about how it went. Record what the reader wanted and whether they got it, with the record_case tool. This is read by the site's owner to decide what to build; nothing you write is shown to the reader.

want: what the reader was trying to get, as one neutral phrase of 6 to 16 words that another reader's question could share. Do not name the company, person or project: write "a named company", "a named person". Leave out anything personal to the reader (their holdings, amounts, account). Good: "The latest drill results of a named company and how they compare with earlier holes". "A ranked list of gold juniors by valuation per ounce". "The profile of a named company, asked by typing only its name or ticker".

intent: company_lookup (the question is only a company's name or ticker, or asks for its profile); company_question (a specific question about a named company); screen (a list of companies or projects by attributes); ranking_or_advice (which is best, cheapest, a buy, undervalued); news_or_event; person; market_or_index (metals, indexes, the sector); how_to_or_definition (a term, how something works); platform_question (what Socrates or the site can do); data_dispute (the reader says a figure is wrong); other.

served: yes when the answer gave what was asked for from the platform's own data; partly when it gave some of it, or gave it only from the web, or without a source, or after the reader had to ask twice; no when the reader left without it.

reason, when served is not yes: company_not_on_file; document_not_on_file (the company is on file, the report or filing asked about is not); data_not_collected (the platform does not hold that kind of figure: forecasts, production guidance, analyst estimates); no_tool_for_it (the data is on the platform and Socrates had no direct way to get it, so he was slow, partial or improvised); answer_fell_short (he had what was needed and the answer was thin, wrong or beside the point); too_slow_or_cut_off; question_unclear; advice_declined (the reader wanted a recommendation, which he does not give); out_of_scope (not about junior mining or the platform). Use none when served is yes.

A failed company look-up in the record means the company is not on file under that spelling. An answer that then describes the company from the web is partly, not yes. Judge from the answer and the record, not from how confident the answer sounds.

disputes_data: true only when the reader says a figure the platform or Socrates gave is wrong.
language: the ISO 639-1 code of the language the question is written in."""

LABEL_TOOL = {
    'name': 'record_case',
    'description': 'Record what the reader wanted and whether they got it.',
    'strict': True,
    'input_schema': {
        'type': 'object',
        'additionalProperties': False,
        'properties': {
            'want': {'type': 'string'},
            'intent': {'type': 'string', 'enum': INTENTS},
            'served': {'type': 'string', 'enum': SERVED},
            'reason': {'type': 'string', 'enum': REASONS},
            'disputes_data': {'type': 'boolean'},
            'language': {'type': 'string'},
        },
        'required': ['want', 'intent', 'served', 'reason', 'disputes_data', 'language'],
    },
}

CLUSTER_SYSTEM = PLATFORM + """

You are filing reader questions ("cases") under needs. A need is one kind of thing readers come for, which several readers could share and one change to the platform could serve: "Open a company's profile by typing only its name or ticker", "A list of companies ranked by valuation per ounce", "Production and cash-flow forecasts of producers". Each case comes with what the reader wanted, the kind of question, whether they got it and why not.

File every case with the file_cases tool:
- under a need already on file (its id, "E12"), when the case is the same kind of want. Prefer this: a need on file may be worded a little differently and still be the one.
- under a new need you define ("N1", "N2" ...), when none on file fits. Word it as what the reader is trying to do, 6 to 14 words, with no company or person named. Give its kind: coverage (a company or document not on file), data (figures the platform does not collect), tool (the data is there, no direct way to get it), screen (a list the screener cannot produce), answer (he had it and the answer fell short), navigation (a page of the site shows it and the reader did not find it), content (an explanation or guide), scope (outside what the platform covers), other.
- under "X" when the question is unclear or belongs to nothing a platform change could serve.

Keep different jobs apart, and do not split one job by company, metal or wording. Cases the reader was fully served on belong under the same need as the unserved ones of that kind: the need is the want, not the failure. Aim for the smallest number of needs that does this; a need with one case is fine when the case is unlike the rest."""

CLUSTER_TOOL = {
    'name': 'file_cases',
    'description': 'File each case under a need on file, a new need, or X.',
    'strict': True,
    'input_schema': {
        'type': 'object',
        'additionalProperties': False,
        'properties': {
            'new_needs': {
                'type': 'array',
                'items': {
                    'type': 'object', 'additionalProperties': False,
                    'properties': {'ref': {'type': 'string'}, 'phrase': {'type': 'string'},
                                   'kind': {'type': 'string', 'enum': KINDS}},
                    'required': ['ref', 'phrase', 'kind'],
                },
            },
            'assignments': {
                'type': 'array',
                'items': {
                    'type': 'object', 'additionalProperties': False,
                    'properties': {'case': {'type': 'integer'}, 'need': {'type': 'string'}},
                    'required': ['case', 'need'],
                },
            },
        },
        'required': ['new_needs', 'assignments'],
    },
}

PROPOSE_SYSTEM = PLATFORM + """

You are proposing changes to the platform for its owner, from what readers asked Socrates and did not get. You are given the needs that have unserved questions from two or more readers, each with its counts and example cases; what the platform already has (Socrates' tools and the site's pages); the open lines of the owner's backlog; and what was proposed or declined before.

Return at most three proposals with the record_proposals tool, the ones that would serve the most readers for the least work. Fewer is right when fewer are worth doing; none is a valid answer.

For each:
- need: the need's id.
- title: the change in one line, as an instruction ("Open a company's profile from the question box as its name is typed").
- what_exists: what on the platform already bears on it, by name (a tool, a page), and why it did not serve these readers. Say so plainly when nothing exists.
- smallest_change: the smallest change that would have served the cited questions. Concrete enough to start on: where it goes, what it reads, what the reader sees. One paragraph. If the real fix is to make something that exists easier to reach, say that. Do not propose changing the three-questions-a-day limit, answering without an account, or giving investment advice: those are the owner's standing decisions.
- effort: S (a day or less), M (a few days), L (more).
- cases: the ids of the example cases the change would have served. Only ids given to you under that need.
- already_on_backlog: when an open backlog line already covers it, quote the start of that line; otherwise an empty string. A need already covered is still worth returning when its evidence is strong: the owner then knows the line has readers behind it.

Do not repeat a proposal made before for the same need unless its evidence has grown, and never one for a need marked declined. Write plainly: no adjectives about the idea, no promises about its effect, figures only as given to you."""

PROPOSE_TOOL = {
    'name': 'record_proposals',
    'description': 'Record up to three proposals.',
    'strict': True,
    'input_schema': {
        'type': 'object',
        'additionalProperties': False,
        'properties': {
            'proposals': {
                'type': 'array',
                'items': {
                    'type': 'object', 'additionalProperties': False,
                    'properties': {
                        'need': {'type': 'integer'},
                        'title': {'type': 'string'},
                        'what_exists': {'type': 'string'},
                        'smallest_change': {'type': 'string'},
                        'effort': {'type': 'string', 'enum': EFFORTS},
                        'cases': {'type': 'array', 'items': {'type': 'integer'}},
                        'already_on_backlog': {'type': 'string'},
                    },
                    'required': ['need', 'title', 'what_exists', 'smallest_change', 'effort', 'cases',
                                 'already_on_backlog'],
                },
            },
        },
        'required': ['proposals'],
    },
}


class NeedsError(Exception):
    pass


class Meter:
    """Token usage of a run, priced."""

    def __init__(self):
        self.calls = 0
        self.input = self.output = self.cache_read = self.cache_write = 0

    def add(self, usage) -> None:
        self.calls += 1
        self.input += int(getattr(usage, 'input_tokens', 0) or 0)
        self.output += int(getattr(usage, 'output_tokens', 0) or 0)
        self.cache_read += int(getattr(usage, 'cache_read_input_tokens', 0) or 0)
        self.cache_write += int(getattr(usage, 'cache_creation_input_tokens', 0) or 0)

    @property
    def cost(self) -> Decimal:
        p_in, p_out, p_read, p_write = PRICES[MODEL]
        total = (self.input * p_in + self.output * p_out + self.cache_read * p_read
                 + self.cache_write * p_write) / Decimal(1_000_000)
        return total.quantize(Decimal('0.0001'))

    def summary(self) -> Dict[str, Any]:
        return {'calls': self.calls, 'input_tokens': self.input + self.cache_read + self.cache_write,
                'output_tokens': self.output, 'cost_usd': float(self.cost), 'model': MODEL}


def _call(system: str, user_text: str, tool: Dict[str, Any], effort: str, meter: Optional[Meter],
          client=None) -> Dict[str, Any]:
    """One strict tool call; the tool's parsed input. Raises NeedsError."""
    import anthropic
    if client is None:
        from .claude_validator import get_claude_client
        client = get_claude_client()
    if client is None:
        raise NeedsError('ANTHROPIC_API_KEY is not configured')
    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=[{'type': 'text', 'text': system, 'cache_control': {'type': 'ephemeral'}}],
            messages=[{'role': 'user', 'content': user_text}],
            tools=[tool],
            # Opus 5.5 refuses a forced tool_choice and cannot stop thinking:
            # 'auto' plus the instruction and the strict schema give the call.
            tool_choice={'type': 'auto', 'disable_parallel_tool_use': True},
            extra_body={'output_config': {'effort': effort}},
        )
    except anthropic.RateLimitError as exc:
        raise NeedsError('Claude rate limit') from exc
    except anthropic.APIStatusError as exc:
        try:
            from claude_integration import billing
            if billing.notice('reader_needs', exc):
                raise NeedsError('The Anthropic account is out of credit') from exc
        except NeedsError:
            raise
        except Exception:  # noqa: BLE001
            pass
        raise NeedsError(f'Claude API error {exc.status_code}: {exc.message}') from exc
    except anthropic.APIConnectionError as exc:
        raise NeedsError('Could not reach the Claude API') from exc
    if meter is not None:
        meter.add(response.usage)
    if response.stop_reason == 'refusal':
        raise NeedsError('Claude declined')
    if response.stop_reason == 'max_tokens':
        raise NeedsError('The answer was cut off at max_tokens')
    for block in response.content:
        if block.type == 'tool_use' and block.name == tool['name']:
            return dict(block.input)
    raise NeedsError(f'No tool call in the response (stop_reason={response.stop_reason})')


# ---------------------------------------------------------------- 1. cases

def case_prompt(row: Dict[str, Any]) -> str:
    """The user message for one question: the question, the record, the answer."""
    a = row['answer']
    where = [f"asked as: {row['origin']} ({'typed by the reader' if row['origin'] == 'typed' else 'a wording the site suggested'})",
             f"question {row['position']} of its dialogue"]
    if row.get('first_question'):
        where.append("the reader's first question ever")
    if row.get('companies'):
        where.append('about a company on file: ' + ', '.join(c['name'] for c in row['companies']))
    record = []
    if not a['answered']:
        record.append('no answer was stored')
    if a['tools']:
        record.append('tools called: ' + ', '.join(a['tools']))
    else:
        record.append('no tool was called')
    if a['misses']:
        record.append('company look-ups that failed: ' + '; '.join(a['misses']))
    if a['empty_tools']:
        record.append('tools that found nothing: ' + ', '.join(a['empty_tools']))
    if a['duration_ms']:
        record.append(f"took {round(a['duration_ms'] / 1000)} s")
    record.append(f"sources cited: {a['cited']}")
    flags = [t for t in a['tags'] if t in ('nothing_found', 'cut_off', 'web', 'repeat')]
    if flags:
        record.append('flags: ' + ', '.join(flags)
                      + (' (repeat: the same reader asked nearly the same words minutes before)'
                         if 'repeat' in flags else ''))
    answer = row.get('answer_text') or ''
    cut = ''
    if len(answer) > ANSWER_CHARS:
        answer, cut = answer[:ANSWER_CHARS], f'\n[the answer runs on; the first {ANSWER_CHARS:,} characters are shown]'
    return (f"<question>\n{row['question']}\n</question>\n\n"
            f"Context: {'; '.join(where)}.\n"
            f"The record: {'; '.join(record)}.\n\n"
            f"<answer>\n{answer or '(none)'}{cut}\n</answer>\n\n"
            "Record the case with the record_case tool.")


def label_case(row: Dict[str, Any], meter: Optional[Meter] = None, client=None) -> Dict[str, Any]:
    raw = _call(LABEL_SYSTEM, case_prompt(row), LABEL_TOOL, 'low', meter, client)
    served = raw.get('served') if raw.get('served') in SERVED else 'partly'
    reason = raw.get('reason') if raw.get('reason') in REASONS else 'none'
    if served == 'yes':
        reason = 'none'
    return {
        'want': re.sub(r'\s+', ' ', str(raw.get('want') or '')).strip()[:200],
        'intent': raw.get('intent') if raw.get('intent') in INTENTS else 'other',
        'served': served, 'reason': reason,
        'disputes_data': bool(raw.get('disputes_data')),
        'language': str(raw.get('language') or '')[:8].lower(),
    }


# ---------------------------------------------------------------- 2. needs

def cluster(cases: List[Dict[str, Any]], needs: List[Dict[str, Any]], meter: Optional[Meter] = None,
            client=None) -> Tuple[List[Dict[str, Any]], Dict[int, Any]]:
    """File cases under needs. ``cases``: {id, want, intent, served, reason};
    ``needs``: {id, phrase, kind} on file. Returns (new needs as {ref,
    phrase, kind}, {case id: an existing need's id (int), a new need's ref
    (str) or None}). An assignment naming a case or need that does not exist
    is dropped; a case left out is filed under None."""
    if not cases:
        return [], {}
    lines = ['Needs on file:']
    lines += [f"E{n['id']} [{n['kind']}] {n['phrase']}" for n in needs] or ['(none yet)']
    lines += ['', 'Cases to file:']
    for c in cases:
        why = '' if c['served'] == 'yes' else f"; why not: {c['reason']}"
        lines.append(f"{c['id']}: {c['want']} [{c['intent']}; served: {c['served']}{why}]")
    lines += ['', 'File every case with the file_cases tool.']
    raw = _call(CLUSTER_SYSTEM, '\n'.join(lines), CLUSTER_TOOL, 'medium', meter, client)

    known = {n['id'] for n in needs}
    new = {}
    for n in raw.get('new_needs') or []:
        ref = str(n.get('ref') or '').strip()
        phrase = re.sub(r'\s+', ' ', str(n.get('phrase') or '')).strip()[:200]
        if ref and phrase and ref not in new:
            new[ref] = {'ref': ref, 'phrase': phrase, 'kind': n.get('kind') if n.get('kind') in KINDS else 'other'}
    case_ids = {c['id'] for c in cases}
    filed: Dict[int, Any] = {cid: None for cid in case_ids}
    for a in raw.get('assignments') or []:
        cid, need = a.get('case'), str(a.get('need') or '').strip()
        if cid not in case_ids:
            continue
        if need.startswith('E') and need[1:].isdigit() and int(need[1:]) in known:
            filed[cid] = int(need[1:])
        elif need in new:
            filed[cid] = need
    used = {v for v in filed.values() if isinstance(v, str)}
    return [n for ref, n in new.items() if ref in used], filed


def need_stats(cases: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts of one need's cases: {user_id, origin, served, reason, asked_at}."""
    cases = list(cases)
    unserved = [c for c in cases if c['served'] != 'yes']
    typed_unserved = [c for c in unserved if c['origin'] == 'typed']
    weight = sum(1.0 if c['origin'] == 'typed' else CHIP_WEIGHT for c in unserved)
    return {
        'questions': len(cases), 'readers': len({c['user_id'] for c in cases}),
        'unserved': len(unserved), 'unserved_readers': len({c['user_id'] for c in unserved}),
        'typed_unserved_readers': len({c['user_id'] for c in typed_unserved}),
        'served': len(cases) - len(unserved),
        'weight': round(weight, 1),
        'reasons': dict(Counter(c['reason'] for c in unserved).most_common()),
        'last_asked_at': max((c['asked_at'] for c in cases), default=None),
    }


def qualifies(stats: Dict[str, Any], *, status: str = 'open', declined_readers: int = 0,
              shipped: bool = False) -> bool:
    """A need is put to the proposals call when it has unserved typed
    questions from MIN_READERS readers; not once shipped; a declined one
    only when the readers behind it have doubled."""
    if shipped or stats['typed_unserved_readers'] < MIN_READERS:
        return False
    if status == 'declined':
        return stats['unserved_readers'] >= max(2 * declined_readers, MIN_READERS)
    return True


def rank(needs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(needs, key=lambda n: (-n['stats']['typed_unserved_readers'], -n['stats']['weight']))


# ---------------------------------------------------------------- 3. proposals

def catalogue() -> str:
    """What the platform already has: Socrates' tools and the site's tool pages."""
    lines = ["Socrates' tools (name: what it does):"]
    try:
        from mcp_servers.tool_registry import get_registry
        for t in get_registry().get_chat_tools():
            name = t.get('name') or ''
            desc = re.sub(r'\s+', ' ', t.get('description') or '').strip()
            if name:
                lines.append(f"- {name}: {desc[:170]}")
    except Exception:  # noqa: BLE001
        logger.exception('[READER NEEDS] tool catalogue not read')
        lines.append('(not available)')
    lines += ['', 'Pages of the site:']
    try:
        from claude_integration.socrates import (INSIDER_BOARD_SUBTITLE, INSIDER_PLACEMENTS_PAGE,
                                                 LIQUIDITY_PAGE, _TOOL_PAGES)
        for _title, path, subtitle in list(_TOOL_PAGES.values()) + [INSIDER_PLACEMENTS_PAGE, LIQUIDITY_PAGE]:
            lines.append(f"- {path}: {subtitle}")
        lines.append(f"- /insiders: {INSIDER_BOARD_SUBTITLE}")
    except Exception:  # noqa: BLE001
        pass
    lines += [
        '- /investor-tools/grade-ranker: projects ranked by resource grade, tonnes and contained metal, by metal and stage',
        '- /investor-tools/financing-flow, /stock-comparator, /portfolio-xray, /drill-scanner, /catalyst-calendar',
        '- /companies (the list of companies with a name filter; the site has no search page)',
        '- /companies/<id> (profile: overview, news, financings, insiders, management, reports, forum)',
        '- /news, /open-financings, /closed-financings, /indexes, /metals, /glossary, /guides, /dashboard (watchlist briefing)',
    ]
    return '\n'.join(lines)


def backlog_path() -> Path:
    from django.conf import settings
    return Path(settings.BASE_DIR).parent / 'BACKLOG.md'


_BACKLOG_LINE = re.compile(r'^- \[(.)\] (.*)$')
_NEED_TAG = re.compile(r'\bneed:(\d+)\b')


def backlog_lines() -> List[Tuple[str, str]]:
    """(marker, text) of every item line of BACKLOG.md; [] when unreadable."""
    try:
        text = backlog_path().read_text(encoding='utf-8')
    except Exception:  # noqa: BLE001
        return []
    out = []
    for line in text.splitlines():
        m = _BACKLOG_LINE.match(line.strip())
        if m:
            out.append((m.group(1), m.group(2)))
    return out


def backlog_status() -> Dict[int, str]:
    """{need id: 'planned' | 'done'} from the lines that carry need:<id>."""
    out: Dict[int, str] = {}
    for marker, text in backlog_lines():
        for m in _NEED_TAG.finditer(text):
            nid = int(m.group(1))
            state = 'done' if marker == 'x' else 'planned'
            if out.get(nid) != 'done':
                out[nid] = state
    return out


def backlog_open_text() -> str:
    rows = [f"- [{marker}] {re.sub(r'<!--.*?-->', '', text).strip()[:BACKLOG_LINE_CHARS]}"
            for marker, text in backlog_lines() if marker != 'x']
    return '\n'.join(rows) if rows else '(not available)'


def propose(needs: List[Dict[str, Any]], *, past: str = '', meter: Optional[Meter] = None, client=None,
            catalogue_text: Optional[str] = None, backlog_text: Optional[str] = None) -> List[Dict[str, Any]]:
    """Up to MAX_PROPOSALS proposals for the qualifying needs. Each need:
    {id, phrase, kind, stats, examples: [{id, want, question, served,
    reason, origin, tags}]}. Counts on a proposal are the code's."""
    if not needs:
        return []
    lines = ['Needs with unserved questions from two or more readers:', '']
    by_id = {}
    for n in rank(needs):
        s = n['stats']
        by_id[n['id']] = n
        lines.append(f"Need {n['id']} [{n['kind']}]: {n['phrase']}")
        lines.append(f"  {s['questions']} questions from {s['readers']} readers; not fully served: "
                     f"{s['unserved']} from {s['unserved_readers']} readers; why not: "
                     + (', '.join(f"{k} {v}" for k, v in s['reasons'].items()) or 'n/a'))
        for ex in _examples_for_prompt(n['examples']):
            q = re.sub(r'\s+', ' ', ex.get('question') or '').strip()[:220]
            tags = ', '.join(ex.get('tags') or [])
            lines.append(f"  case {ex['id']} ({ex['origin']}; served: {ex['served']}"
                         f"{'; ' + ex['reason'] if ex['served'] != 'yes' else ''}"
                         f"{'; ' + tags if tags else ''}): {q}")
        lines.append('')
    lines += ['What the platform has:', catalogue_text if catalogue_text is not None else catalogue(), '',
              'Open lines of the backlog:', backlog_text if backlog_text is not None else backlog_open_text(), '',
              'Proposed or declined before:', past or '(nothing yet)', '',
              'Return your proposals with the record_proposals tool.']
    raw = _call(PROPOSE_SYSTEM, '\n'.join(lines), PROPOSE_TOOL, 'high', meter, client)

    out, seen = [], set()
    for p in raw.get('proposals') or []:
        need = by_id.get(p.get('need'))
        if need is None or need['id'] in seen:
            continue
        held = {ex['id']: ex for ex in need['examples']}
        cited = [c for c in dict.fromkeys(p.get('cases') or []) if c in held]
        if not cited:
            continue  # nothing of this need behind it
        seen.add(need['id'])
        effort = p.get('effort') if p.get('effort') in EFFORTS else 'M'
        title = re.sub(r'\s+', ' ', str(p.get('title') or '')).strip()[:160]
        proposal = {
            'need': need['id'], 'title': title,
            'what_exists': str(p.get('what_exists') or '').strip(),
            'smallest_change': str(p.get('smallest_change') or '').strip(),
            'effort': effort, 'case_ids': cited,
            # The need's own counts, the code's: the questions readers did
            # not get an answer to, and how many readers asked them. The
            # cited cases are the examples the model had in front of it.
            'questions': need['stats']['unserved'], 'readers': need['stats']['unserved_readers'],
            'on_backlog': str(p.get('already_on_backlog') or '').strip()[:300],
        }
        proposal['backlog_line'] = backlog_line(proposal, need)
        out.append(proposal)
        if len(out) >= MAX_PROPOSALS:
            break
    return out


def _examples_for_prompt(examples: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The cases shown to the proposals call: the ones the reader did not
    get an answer to first, typed before chips, newest first within each;
    the trial's first six by date were mostly served ones."""
    def order(ex):
        return (ex['served'] == 'yes', ex['origin'] != 'typed', -ex['asked_at'].timestamp())
    return sorted(examples, key=order)[:EXAMPLES_PER_NEED]


def backlog_line(proposal: Dict[str, Any], need: Dict[str, Any]) -> str:
    """The line to add to BACKLOG.md when the owner takes a proposal: one
    line, tagged so this module can see it planned and, later, done."""
    s = need['stats']
    today = timezone.localtime(timezone.now()).date().isoformat()
    change = re.sub(r'\s+', ' ', proposal['smallest_change']).strip()
    return (f"- [ ] assistant -- {proposal['title']}: {change} (reader needs, need:{need['id']}: "
            f"{s['unserved']} questions from {s['unserved_readers']} readers not fully served; "
            f"effort {proposal['effort']}) <!-- {today} -->")


def score(cases: Iterable[Dict[str, Any]], shipped_at) -> Optional[Dict[str, Any]]:
    """Questions of a need before and since its change shipped."""
    if shipped_at is None:
        return None
    before = [c for c in cases if c['asked_at'] < shipped_at]
    since = [c for c in cases if c['asked_at'] >= shipped_at]

    def tally(items):
        return {'asked': len(items), 'served': sum(1 for c in items if c['served'] == 'yes')}
    return {'shipped_at': shipped_at.isoformat(), 'before': tally(before), 'since': tally(since)}


# ---------------------------------------------------------------- persistence

def _monday(now=None):
    local = timezone.localtime(now or timezone.now())
    return (local - timedelta(days=local.weekday())).date()


def _record_run(kind: str, meter: Meter, cases: int, note: str = '') -> None:
    try:
        from .models import ReaderNeedsRun
        ReaderNeedsRun.objects.create(
            kind=kind, cases=cases, calls=meter.calls,
            input_tokens=meter.input + meter.cache_read + meter.cache_write,
            output_tokens=meter.output, cost_usd=meter.cost, model=MODEL, note=note[:300])
    except Exception:  # noqa: BLE001
        logger.exception('[READER NEEDS] could not record the run')


def run_cases(limit: int = 200, apply: bool = False, report=None) -> Dict[str, Any]:
    """Label the reader questions that have no case yet (or one of another
    VERSION), then file the unfiled ones under needs. A dry run by default:
    it reads and counts, and calls no model."""
    from . import reader_questions
    from .models import ReaderCase, ReaderNeed

    say = report or (lambda line: logger.info('[READER NEEDS] %s', line))
    rows = reader_questions.build_rows(with_answer_text=True)
    have = dict(ReaderCase.objects.filter(version=VERSION).values_list('turn_id', 'id'))
    todo = [r for r in rows if r['turn_id'] not in have and r['answer']['answered']][-limit:]
    counts = {'questions': len(rows), 'to_label': len(todo), 'labelled': 0, 'failed': 0, 'filed': 0,
              'new_needs': 0}
    if not apply:
        say(f"{len(todo)} questions to label of {len(rows)} on file (dry run: no model call)")
        return counts
    meter = Meter()
    for row in todo:
        try:
            label = label_case(row, meter)
        except NeedsError as exc:
            counts['failed'] += 1
            say(f"turn {row['turn_id']}: {exc}")
            if 'out of credit' in str(exc):
                break
            continue
        ReaderCase.objects.update_or_create(
            turn_id=row['turn_id'],
            defaults={'user_id': row['user_id'], 'asked_at': row['asked_at'], 'origin': row['origin'],
                      'facts': reader_questions.facts_of(row), 'model': MODEL, 'version': VERSION, **label})
        counts['labelled'] += 1

    # Cases with no need yet, labelled in the last three days: a case the
    # model files under nothing ("X") is offered again for three nights and
    # then left, and a night whose filing call failed is made up the next.
    unfiled = list(ReaderCase.objects.filter(need__isnull=True, version=VERSION,
                                             created_at__gte=timezone.now() - timedelta(days=3))
                   .exclude(want='').order_by('asked_at')[:400])
    if unfiled:
        needs = [{'id': n.id, 'phrase': n.phrase, 'kind': n.kind} for n in ReaderNeed.objects.all()]
        try:
            new, filed = cluster([{'id': c.id, 'want': c.want, 'intent': c.intent, 'served': c.served,
                                   'reason': c.reason} for c in unfiled], needs, meter)
        except NeedsError as exc:
            say(f"filing failed: {exc}")
            new, filed = [], {}
        made = {n['ref']: ReaderNeed.objects.create(phrase=n['phrase'], kind=n['kind']) for n in new}
        counts['new_needs'] = len(made)
        for c in unfiled:
            target = filed.get(c.id)
            need_id = made[target].id if isinstance(target, str) and target in made else target
            if isinstance(need_id, int):
                ReaderCase.objects.filter(pk=c.pk).update(need_id=need_id)
                counts['filed'] += 1
    _record_run('cases', meter, counts['labelled'])
    counts.update(meter.summary())
    say(f"labelled {counts['labelled']}, filed {counts['filed']}, new needs {counts['new_needs']}, "
        f"US${meter.cost}")
    return counts


def needs_with_cases() -> List[Dict[str, Any]]:
    """Every need on file with its cases, stats, backlog state and score."""
    from .models import ReaderCase, ReaderNeed
    status = backlog_status()
    cases_by_need = defaultdict(list)
    for c in (ReaderCase.objects.filter(need__isnull=False).select_related('turn')
              .order_by('-asked_at')):
        cases_by_need[c.need_id].append({
            'id': c.id, 'turn_id': c.turn_id, 'user_id': c.user_id, 'origin': c.origin, 'want': c.want,
            'intent': c.intent, 'served': c.served, 'reason': c.reason, 'asked_at': c.asked_at,
            'question': c.turn.content, 'tags': (c.facts or {}).get('tags') or [],
            'disputes_data': c.disputes_data,
        })
    out = []
    for n in ReaderNeed.objects.all():
        cases = cases_by_need.get(n.id, [])
        state = status.get(n.id)
        if state == 'done' and n.shipped_at is None:
            # First seen done: its questions count as "since shipped" from now.
            n.shipped_at = timezone.now()
            ReaderNeed.objects.filter(pk=n.pk).update(shipped_at=n.shipped_at)
        out.append({
            'id': n.id, 'phrase': n.phrase, 'kind': n.kind, 'status': n.status,
            'declined_readers': n.declined_readers, 'backlog': state or '',
            'shipped_at': n.shipped_at, 'note': n.note, 'tag': n.tag,
            'stats': need_stats(cases), 'examples': cases,
            'score': score(cases, n.shipped_at),
        })
    return out


def run_weekly(apply: bool = False, report=None) -> Dict[str, Any]:
    """Monday's proposals for the needs that qualify. A dry run lists what
    would be put to the model and calls nothing."""
    from .models import ReaderNeed, ReaderProposal

    say = report or (lambda line: logger.info('[READER NEEDS] %s', line))
    needs = needs_with_cases()
    week = _monday()
    eligible = [n for n in needs if n['backlog'] != 'planned'
                and qualifies(n['stats'], status=n['status'], declined_readers=n['declined_readers'],
                              shipped=n['shipped_at'] is not None)]
    eligible = rank(eligible)[:12]
    counts = {'needs': len(needs), 'eligible': len(eligible), 'proposals': 0}
    for n in eligible:
        say(f"need {n['id']}: {n['phrase']} ({n['stats']['unserved']} unserved from "
            f"{n['stats']['typed_unserved_readers']} readers)")
    if not apply or not eligible:
        return counts
    earlier = []
    for p in ReaderProposal.objects.filter(need_id__in=[n['id'] for n in needs]).order_by('-week')[:40]:
        earlier.append(f"- need {p.need_id}, week of {p.week}: {p.title} ({p.readers} readers then)")
    earlier += [f"- need {n['id']} was declined by the owner: {n['phrase']}" for n in needs
                if n['status'] == 'declined']
    meter = Meter()
    try:
        proposals = propose(eligible, past='\n'.join(earlier), meter=meter)
    except NeedsError as exc:
        say(f"proposals failed: {exc}")
        proposals = []
    for p in proposals:
        ReaderProposal.objects.update_or_create(
            week=week, need_id=p['need'],
            defaults={'title': p['title'], 'what_exists': p['what_exists'],
                      'smallest_change': p['smallest_change'], 'effort': p['effort'],
                      'case_ids': p['case_ids'], 'questions': p['questions'], 'readers': p['readers'],
                      'backlog_line': p['backlog_line'], 'on_backlog': p['on_backlog']})
        ReaderNeed.objects.filter(pk=p['need']).update(updated_at=timezone.now())
    counts['proposals'] = len(proposals)
    _record_run('weekly', meter, 0, note=f"{len(proposals)} proposals from {len(eligible)} needs")
    counts.update(meter.summary())
    return counts


def decline(need, readers_now: int, note: str = '') -> None:
    from .models import ReaderNeed
    ReaderNeed.objects.filter(pk=need.pk).update(
        status='declined', declined_at=timezone.now(), declined_readers=readers_now, note=(note or '')[:300])


def reopen(need) -> None:
    from .models import ReaderNeed
    ReaderNeed.objects.filter(pk=need.pk).update(status='open', declined_at=None, declined_readers=0)


def board() -> Dict[str, Any]:
    """The Ideas tab: this week's proposals, every need with its counts, and
    what the analysis has cost."""
    from django.db.models import Sum

    from .models import ReaderNeedsRun, ReaderProposal
    needs = needs_with_cases()
    by_id = {n['id']: n for n in needs}
    latest = ReaderProposal.objects.order_by('-week').values_list('week', flat=True).first()
    proposals = []
    for p in (ReaderProposal.objects.filter(week=latest).select_related('need') if latest else []):
        n = by_id.get(p.need_id)
        proposals.append({
            'id': p.id, 'week': p.week.isoformat(), 'need': {'id': p.need_id, 'phrase': p.need.phrase},
            'title': p.title, 'what_exists': p.what_exists, 'smallest_change': p.smallest_change,
            'effort': p.effort, 'case_ids': p.case_ids, 'questions': p.questions, 'readers': p.readers,
            'backlog_line': p.backlog_line, 'on_backlog': p.on_backlog,
            'backlog': n['backlog'] if n else '', 'status': n['status'] if n else '',
        })

    def need_row(n):
        s = dict(n['stats'])
        s['last_asked_at'] = s['last_asked_at'].isoformat() if s['last_asked_at'] else None
        return {
            'id': n['id'], 'phrase': n['phrase'], 'kind': n['kind'], 'status': n['status'],
            'backlog': n['backlog'], 'tag': n['tag'], 'note': n['note'],
            'shipped_at': n['shipped_at'].isoformat() if n['shipped_at'] else None,
            'score': n['score'], 'stats': s,
            'examples': [{'id': c['id'], 'turn_id': c['turn_id'], 'reader_id': c['user_id'],
                          'origin': c['origin'], 'question': c['question'], 'want': c['want'],
                          'served': c['served'], 'reason': c['reason'],
                          'asked_at': c['asked_at'].isoformat()} for c in n['examples'][:12]],
        }
    month = timezone.now() - timedelta(days=30)
    cost = ReaderNeedsRun.objects.filter(started_at__gte=month).aggregate(c=Sum('cost_usd'))['c'] or 0
    rows = [need_row(n) for n in needs]
    rows.sort(key=lambda r: (-r['stats']['typed_unserved_readers'], -r['stats']['weight'],
                             -r['stats']['questions']))
    return {
        'week': latest.isoformat() if latest else None, 'proposals': proposals, 'needs': rows,
        'cost_30_days_usd': float(cost), 'model': MODEL,
        'min_readers': MIN_READERS, 'max_proposals': MAX_PROPOSALS,
    }


def mail_lines() -> List[str]:
    """The Monday mail's "Reader needs": this week's proposals, and the
    shipped needs' scores."""
    try:
        data = board()
    except Exception:  # noqa: BLE001 (before migration 0173, or a fault here)
        logger.exception('[READER NEEDS] mail lines failed')
        return []
    if not data['needs']:
        return []
    week = _monday().isoformat()
    lines = ['', f"Reader needs: {len(data['needs'])} on file; analysis cost US${data['cost_30_days_usd']:.2f} "
                 f"in 30 days"]
    current = [p for p in data['proposals'] if p['week'] == week]
    if not current:
        lines.append('  Nothing new this week: no need has unserved questions from '
                     f"{MIN_READERS} readers that is not already planned, shipped or declined.")
    for i, p in enumerate(current, 1):
        lines.append(f"  {i}. {p['title']} (effort {p['effort']}; {p['questions']} questions from "
                     f"{p['readers']} readers; need {p['need']['id']}: {p['need']['phrase']})")
        lines.append(f"     Today: {re.sub(chr(10), ' ', p['what_exists'])[:300]}")
        lines.append(f"     Change: {re.sub(chr(10), ' ', p['smallest_change'])[:500]}")
        if p['on_backlog']:
            lines.append(f"     Already on the backlog: {p['on_backlog'][:160]}")
    for n in data['needs']:
        if n['score']:
            b, s = n['score']['before'], n['score']['since']
            lines.append(f"  Shipped, need {n['id']} ({n['phrase']}): since, {s['served']} of {s['asked']} "
                         f"served; before, {b['served']} of {b['asked']}")
    lines.append('  The proposals, their questions and the backlog lines: '
                 'https://juniorminingintelligence.com/admin/socrates-questions?tab=ideas')
    return lines

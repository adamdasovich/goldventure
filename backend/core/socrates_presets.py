"""
Every preset question the site offers for Ask Socrates, asked and measured
(item 9 of the engagement plan, 2026-11-27).

A chip is a promise that the question behind it gets a good answer quickly.
Nobody had asked most of them: one on the NI 43-101 guide took 90 seconds and
a web search, one written for /companies took 103 seconds, 19 tool calls and
US$0.43, and 4 of the first 24 answers readers got found nothing.

- The list is ``test_data/socrates_presets.json``, generated from the
  frontend's own sources (``frontend/tools/socrates-presets.mjs``; a unit
  test there fails when a chip changes and the list does not), plus the
  questions the emails link (``core/socrates_emails``).
- Three kinds: ``fixed`` (written out in full), ``company`` (a wording with a
  ``{company}`` in it) and ``row`` (a chip on a row of data). The last two are
  asked once, about a sample company and its newest rows (``sample_values``).
- Each distinct question is asked once, as the first superuser, unsaved,
  through ``views.ai_chat.answer_question``: the pipeline a reader's question
  takes, with the web tools a reader gets. Under the company where the site
  asks it under one.
- The rule (the plan's): answered from the library, with a source, in under
  ``PASS_SECONDS``. Anything else is listed with its reasons, for a person to
  read before a chip is reworded: ``nothing_found`` is a phrase match and
  catches a good answer that mentions one thing it did not have.
- Billable. The rows it writes to the cost ledger carry
  ``socrates_costs.PRESET_SOURCE``, which keeps them out of the readers' web
  budget; the run stops at its own cap (``DEFAULT_MAX_COST``), at the first
  out-of-credit error, and after ``MAX_CONSECUTIVE_ERRORS`` failures in a row.
- Results are a JSON file per run in ``results_dir()`` (the service user's
  home on the server), written after every answer, so a run that is stopped
  keeps what it has; ``--new`` and ``--failed`` read them back.

``manage.py check_socrates_presets`` is the way in; a dry run by default.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import statistics
import time
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

MANIFEST = Path(__file__).resolve().parent / 'test_data' / 'socrates_presets.json'

PASS_SECONDS = 30
DEFAULT_MAX_COST = Decimal('25')
MAX_CONSECUTIVE_ERRORS = 3
# New Found Gold Corp: the company the welcome email's dossier link names, with
# releases, financings, insider filings and technical reports on file.
SAMPLE_COMPANY_ID = 38
# A chip about something the sample company does not have is asked about one
# that has it, or it is asked about a profile that never shows the chip: New
# Found Gold has no MD&A processed and is in no JMI index (2026-11-27). 1911
# Gold (id 2) has eight MD&As and is in JMI and JMI Gold. {preset id: company id}
SAMPLE_COMPANY_FOR = {'panel.7': 2, 'row.mda': 2}
SAMPLE_INDEX_CODE = 'jmi-gold'
SAMPLE_MDA_SECTION = 'liquidity and capital resources'
SAMPLE_DAYS = 7
TECHNICAL_REPORT_TYPES = ('ni43101', 'pea', 'technical_report')
# Not sources: 'checked' says what was consulted and 'action' is a button. A
# link to an investor tool's page (kind 'tool') is one since 2026-11-27, the
# owner's rule: for a figure the platform computes from its own tables (capital
# raised by commodity, price reaction by kind of news) that page is where the
# figure can be checked. Five answers of the first run failed on it alone.
NOT_A_SOURCE = {'checked', 'action'}
PLACEHOLDER_RE = re.compile(r'\{([a-z_]+)\}')
# frontend/lib/insiderIndexing.ts ENTITY: a filer that is not a person.
_ENTITY_RE = re.compile(
    r'\b(inc|ltd|llc|llp|lp|l\.p|limited|corp|corporation|company|co|fund|funds|trust|holdings?|capital|partners'
    r'|partnership|management|investors|investments|group|gmbh|ag|sa|plc|ulc|bank|foundation|estate|resources'
    r'|mining|metals|energy|ventures|associates|advisors|securities)\b\.?', re.I)

REASONS = {
    'slow': f'took over {PASS_SECONDS} seconds',
    'web': 'needed the web',
    'nothing_found': 'says something was not found',
    'empty': 'no answer',
    'cut_off': 'cut off',
    'no_sources': 'no source',
    'error': 'failed',
}


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Preset:
    id: str
    surface: str
    place: str
    kind: str                       # 'fixed' | 'company' | 'row'
    question: str                   # with {blanks} unless fixed
    scope: Optional[str] = None     # 'company': asked under a company
    label: Optional[str] = None
    source: Optional[str] = None
    company_id: Optional[int] = None  # a fixed question about one named company


def load_presets(path: Path = MANIFEST) -> List[Preset]:
    """The site's chips (the generated list) and the emails' question links."""
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    names = Preset.__dataclass_fields__
    presets = [Preset(**{k: v for k, v in row.items() if k in names}) for row in data['presets']]
    return presets + email_presets()


def email_presets() -> List[Preset]:
    """The welcome email's three question links and the first-question
    note's. The Friday Snapshot's question is written fresh each week and is
    not a preset."""
    from core.socrates_emails import FIRST_QUESTION, WELCOME_QUESTIONS
    out = [
        Preset(id=f'email.welcome.{i}', surface='email', place='welcome email, a question link', kind='fixed',
               question=q['question'], scope='company' if q.get('company_id') else None,
               company_id=q.get('company_id'), source='core/socrates_emails.py')
        for i, q in enumerate(WELCOME_QUESTIONS, 1)
    ]
    out.append(Preset(id='email.note', surface='email', place='first-question note', kind='fixed',
                      question=FIRST_QUESTION, source='core/socrates_emails.py'))
    return out


# ---------------------------------------------------------------------------
# Sample values for the wordings with blanks
# ---------------------------------------------------------------------------

def fmt_date(d) -> str:
    """'Nov 26, 2026', as the frontend's fmtDate prints a release's day."""
    return f'{d:%b} {d.day}, {d.year}'


def display_insider_name(name: str) -> str:
    """'McLeod, Robert John' -> 'Robert John McLeod'; a filer that is not a
    person is left as filed (frontend/lib/insiderIndexing.ts)."""
    name = (name or '').strip()
    m = re.match(r'^([^,]+),\s*([^,]+)$', name)
    if not m or _ENTITY_RE.search(name):
        return name
    return f'{m.group(2).strip()} {m.group(1).strip()}'


def financing_terms(f) -> str:
    """The round as the financing cards' chip spells it: type, amount, price,
    warrants, the day it was announced."""
    parts = [f.get_financing_type_display() if hasattr(f, 'get_financing_type_display') else None]
    if getattr(f, 'amount_raised_usd', None):
        parts.append(f'${float(f.amount_raised_usd):,.0f}')
    if getattr(f, 'price_per_share', None):
        parts.append(f'at ${float(f.price_per_share):.3f} a share')
    if getattr(f, 'has_warrants', False):
        parts.append('with warrants')
    if getattr(f, 'announced_date', None):
        parts.append(f'announced {f.announced_date.isoformat()}')
    return ', '.join(p for p in parts if p)


def values_from(company_name: str, release=None, financing=None, insider_name: str = '',
                index_name: str = '', report_title: str = '') -> Dict[str, str]:
    """What fills the blanks. A blank with no row behind it is left out, and
    the presets that need it are reported as not asked."""
    values = {'company': company_name, 'days': str(SAMPLE_DAYS), 'section': SAMPLE_MDA_SECTION}
    if release is not None and getattr(release, 'title', ''):
        values['title'] = release.title.strip()
        if getattr(release, 'release_date', None):
            values['date'] = fmt_date(release.release_date)
    if financing is not None:
        kind = financing.get_financing_type_display() if hasattr(financing, 'get_financing_type_display') else ''
        values['type'] = (kind or 'financing').lower()
        if getattr(financing, 'announced_date', None):
            values['announced'] = financing.announced_date.isoformat()
        terms = financing_terms(financing)
        if terms:
            values['terms'] = terms
    if insider_name:
        values['person'] = display_insider_name(insider_name)
    if index_name:
        values['index'] = index_name
    if report_title:
        values['report'] = report_title.strip()
    return values


def sample_values(company) -> Dict[str, str]:
    """The sample company's newest release, round, insider filing and
    technical report, and the sample index's name."""
    from django.db.models import F

    from core.models import Document, Financing, InsiderFiling, NewsRelease
    from core.models.indexes import IndexDefinition

    release = (NewsRelease.objects.filter(company=company).exclude(title='')
               .order_by('-release_date', '-id').first())
    financing = Financing.objects.filter(company=company).order_by('-announced_date', '-id').first()
    filing = (InsiderFiling.objects.filter(company=company).exclude(insider_name='')
              .order_by('-transaction_date', '-id').first())
    index = IndexDefinition.objects.filter(code=SAMPLE_INDEX_CODE).first()
    report = (Document.objects.filter(company=company, document_type__in=TECHNICAL_REPORT_TYPES)
              .order_by(F('document_date').desc(nulls_last=True), '-id').first())
    return values_from(
        company.name, release=release, financing=financing,
        insider_name=filing.insider_name if filing else '',
        index_name=index.name if index else '',
        report_title=report.title if report else '',
    )


def resolve(preset: Preset, values: Dict[str, str]) -> Tuple[Optional[str], Optional[str]]:
    """(the question with its blanks filled, None), or (None, the first blank
    nothing could fill). A fixed question is returned as it is written."""
    if preset.kind == 'fixed':
        return preset.question, None
    for name in PLACEHOLDER_RE.findall(preset.question):
        if name not in values:
            return None, name
    # One pass: a title that itself contains "{company}" is not expanded again.
    return PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], preset.question), None


# ---------------------------------------------------------------------------
# What to ask
# ---------------------------------------------------------------------------

@dataclass
class Ask:
    key: str
    question: str
    company_id: Optional[int]
    presets: List[str] = field(default_factory=list)
    surfaces: List[str] = field(default_factory=list)


def ask_key(question: str, company_id: Optional[int]) -> str:
    """The same words under the same scope are one question, wherever they
    appear; under a company and not, they are two."""
    return hashlib.sha1(f'{company_id or 0}\n{question}'.encode('utf-8')).hexdigest()[:16]


def plan(presets: Iterable[Preset], values: Dict[str, str],
         sample_company_id: Optional[int],
         samples: Optional[Dict[str, Tuple[int, Dict[str, str]]]] = None,
         ) -> Tuple[List[Ask], List[Tuple[Preset, str]]]:
    """Each distinct question once, in the list's order, with every place
    that uses it; and the presets that could not be worded, with the blank
    that had nothing to fill it. ``samples`` gives a preset its own sample
    company: {preset id: (company id, its values)} (SAMPLE_COMPANY_FOR)."""
    asks: Dict[str, Ask] = {}
    skipped: List[Tuple[Preset, str]] = []
    samples = samples or {}
    for p in presets:
        p_values, p_sample = values, sample_company_id
        if p.id in samples:
            p_sample, p_values = samples[p.id]
        question, missing = resolve(p, p_values)
        if question is None:
            skipped.append((p, missing))
            continue
        company_id = p.company_id or (p_sample if p.scope == 'company' else None)
        if p.scope == 'company' and not company_id:
            skipped.append((p, 'company'))
            continue
        key = ask_key(question, company_id)
        ask = asks.get(key)
        if ask is None:
            ask = asks[key] = Ask(key=key, question=question, company_id=company_id)
        ask.presets.append(p.id)
        if p.surface not in ask.surfaces:
            ask.surfaces.append(p.surface)
    return list(asks.values()), skipped


def select(asks: List[Ask], *, surfaces: Optional[List[str]] = None, ids: Optional[List[str]] = None,
           previous: Optional[Dict[str, dict]] = None, only_new: bool = False,
           only_failed: bool = False, limit: Optional[int] = None) -> List[Ask]:
    """The command's filters. ``previous`` is the last result on file per
    question (``last_results``)."""
    previous = previous or {}
    out = []
    for a in asks:
        if surfaces and not set(surfaces) & set(a.surfaces):
            continue
        if ids and not set(ids) & set(a.presets):
            continue
        last = previous.get(a.key)
        if only_new and last is not None:
            continue
        if only_failed and (last is None or last.get('verdict') == 'pass'):
            continue
        out.append(a)
    return out[:limit] if limit else out


# ---------------------------------------------------------------------------
# The rule
# ---------------------------------------------------------------------------

def verdict(record: Dict[str, Any]) -> Tuple[str, List[str]]:
    """('pass' | 'fail' | 'error', the reasons). The plan's rule: answered
    from the library, with a source, in under PASS_SECONDS."""
    if record.get('error'):
        return 'error', ['error']
    reasons = []
    if not record.get('words'):
        reasons.append('empty')
    elif record.get('partial'):
        reasons.append('cut_off')
    if record.get('negative'):
        reasons.append('nothing_found')
    if record.get('web_searches') or record.get('web_fetches'):
        reasons.append('web')
    if (record.get('seconds') or 0) > PASS_SECONDS:
        reasons.append('slow')
    if not record.get('sources'):
        reasons.append('no_sources')
    return ('fail' if reasons else 'pass'), reasons


# ---------------------------------------------------------------------------
# Results on file
# ---------------------------------------------------------------------------

def results_dir(path: Optional[str] = None) -> Path:
    return Path(path or os.environ.get('SOCRATES_PRESET_DIR') or Path.home() / 'socrates_preset_checks')


def run_files(directory: Path) -> List[Path]:
    return sorted(Path(directory).glob('presets-*.json'))


def last_results(directory: Path) -> Dict[str, dict]:
    """The newest record per question over every run on file."""
    out: Dict[str, dict] = {}
    for path in run_files(directory):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        for record in data.get('records') or []:
            if record.get('key'):
                out[record['key']] = record
    return out


def write_run(path: Path, run: Dict[str, Any]) -> None:
    """Whole file, through a temporary one, so a run killed mid-write leaves
    the previous state and not half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(run, indent=1, ensure_ascii=False, default=str), encoding='utf-8')
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# What a run would cost
# ---------------------------------------------------------------------------

def estimate(n: int) -> Optional[Dict[str, float]]:
    """From the last 28 days of questions in the ledger (readers' and the
    owner's, preset checks left out): the mean and the dearest tenth for
    cost, the median and the slowest tenth for time. None with no history."""
    from django.utils import timezone

    from core.models import SocratesSpend
    from core.socrates_costs import PRESET_SOURCE

    rows = list(SocratesSpend.objects.filter(created_at__gte=timezone.now() - timedelta(days=28), outcome='ok')
                .exclude(source=PRESET_SOURCE).values_list('cost_usd', 'duration_ms'))
    if len(rows) < 5:
        return None
    costs = sorted(float(c or 0) for c, _ in rows)
    secs = sorted((d or 0) / 1000 for _, d in rows)

    def p90(xs):
        return xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))]

    return {
        'answers_on_file': len(rows),
        'cost': n * statistics.mean(costs), 'cost_high': n * p90(costs),
        'minutes': n * statistics.median(secs) / 60, 'minutes_high': n * p90(secs) / 60,
    }


# ---------------------------------------------------------------------------
# Asking
# ---------------------------------------------------------------------------

class StopRun(Exception):
    """Raised by an ask that must end the run (out of credit, no cap room)."""

    def __init__(self, reason: str, record: Optional[dict] = None):
        super().__init__(reason)
        self.reason = reason
        self.record = record


def reader_gets_web() -> Tuple[bool, str]:
    """Whether a free reader's question gets the web tools today, and why
    not. The check asks as a superuser, who gets them under 'staff' and
    'paid' as well: it then asks without them, so it measures the answer a
    reader would get."""
    from claude_integration.client_optimized import web_tools_enabled
    from core.models import SocratesCostSettings

    if not web_tools_enabled():
        return False, 'SOCRATES_WEB_TOOLS is off in .env'
    access = SocratesCostSettings.load().web_access
    if access != 'everyone':
        return False, f"web tools are set to '{access}' on the cost page"
    return True, ''


def ask_one(user, ask: Ask, web_tools: bool = True) -> Dict[str, Any]:
    """One preset, asked as ``user`` through the readers' pipeline, unsaved.
    Returns its record; raises StopRun when the run cannot go on.
    ``web_tools=False`` keeps web search and fetch out of it."""
    from django.utils import timezone

    from claude_integration.billing import is_billing_error
    from core.models import Company, SocratesSpend
    from core.socrates_costs import PRESET_SOURCE
    from core.socrates_quality import is_negative
    from core.views.ai_chat import answer_question, get_or_create_ai_usage

    record: Dict[str, Any] = {
        'key': ask.key, 'question': ask.question, 'company_id': ask.company_id,
        'presets': list(ask.presets), 'surfaces': list(ask.surfaces),
        'asked_at': timezone.now().isoformat(),
    }
    company = None
    if ask.company_id:
        company = Company.objects.filter(pk=ask.company_id).first()
        if company is None:
            record.update(error=f'company {ask.company_id} is not on file', seconds=0)
            record['verdict'], record['reasons'] = verdict(record)
            return record

    usage = get_or_create_ai_usage(user)
    reserved, limit_error = usage.try_reserve_message()
    if not reserved:
        raise StopRun(f'the asking account is at its daily limit: {limit_error}')

    began = timezone.now()
    started = time.monotonic()
    try:
        result = answer_question(
            user, ask.question, usage=usage,
            options={'mode': '', 'dialogue_id': None, 'save': False},
            company=company, log_tag='preset_check',
            client_options={'source': PRESET_SOURCE, 'web_tools': web_tools},
        )
    except Exception as e:  # noqa: BLE001 -- recorded; only out-of-credit ends the run
        record.update(error=f'{type(e).__name__}: {str(e)[:300]}', seconds=round(time.monotonic() - started, 1))
        record['verdict'], record['reasons'] = verdict(record)
        if is_billing_error(e) or is_billing_error(getattr(e, '__cause__', None)):
            raise StopRun('the Anthropic account is out of credit', record) from e
        return record
    seconds = round(time.monotonic() - started, 1)

    message = (result.get('message') or '').strip()
    sources = [s for s in (result.get('sources') or []) if s.get('kind') not in NOT_A_SOURCE]
    kinds: Dict[str, int] = {}
    for s in sources:
        kinds[s.get('kind') or '?'] = kinds.get(s.get('kind') or '?', 0) + 1
    # The answer's own row in the cost ledger: what it cost and whether the
    # web was used, as the API reported them.
    spend = (SocratesSpend.objects.filter(source=PRESET_SOURCE, user=user, created_at__gte=began)
             .order_by('-id').first())
    record.update(
        seconds=seconds,
        rounds=result.get('rounds'),
        tools=[t.get('tool') for t in result.get('tool_calls') or []],
        sources=len(sources), source_kinds=kinds,
        words=len(message.split()),
        negative=is_negative(message),
        partial=bool(result.get('partial')),
        web_searches=spend.web_searches if spend else 0,
        web_fetches=spend.web_fetches if spend else 0,
        web_level=spend.web_level if spend else '',
        cost_usd=float(spend.cost_usd) if spend else None,
        answer=message, follow_up=result.get('follow_up') or '',
    )
    record['verdict'], record['reasons'] = verdict(record)
    return record


def run(asks: List[Ask], *, user, path: Path, max_cost: Decimal = DEFAULT_MAX_COST,
        meta: Optional[Dict[str, Any]] = None, report: Callable[[str], None] = print,
        ask_fn: Callable[[Any, Ask], Dict[str, Any]] = ask_one, pause_s: float = 1.0) -> Dict[str, Any]:
    """Ask each in turn; write the file after every answer; stop at the cap,
    at an out-of-credit error, or after MAX_CONSECUTIVE_ERRORS in a row."""
    from django.utils import timezone

    out: Dict[str, Any] = dict(meta or {})
    out.update(started_at=timezone.now().isoformat(), finished_at=None, max_cost=float(max_cost),
               planned=len(asks), stopped=None, records=[])
    spent = Decimal(0)
    errors_in_a_row = 0
    for i, ask in enumerate(asks, 1):
        if spent >= max_cost:
            out['stopped'] = f'the cap of US${max_cost} was reached after {i - 1} questions'
            break
        try:
            record = ask_fn(user, ask)
        except StopRun as stop:
            if stop.record:
                out['records'].append(stop.record)
            out['stopped'] = f'{stop.reason} (at question {i})'
            break
        out['records'].append(record)
        spent += Decimal(str(record.get('cost_usd') or 0))
        errors_in_a_row = errors_in_a_row + 1 if record.get('verdict') == 'error' else 0
        report(progress_line(i, len(asks), record, spent))
        write_run(path, out)
        if errors_in_a_row >= MAX_CONSECUTIVE_ERRORS:
            out['stopped'] = f'{MAX_CONSECUTIVE_ERRORS} questions failed in a row'
            break
        if pause_s and i < len(asks):
            time.sleep(pause_s)
    out['finished_at'] = timezone.now().isoformat()
    out['spent_usd'] = float(spent)
    write_run(path, out)
    return out


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def _cut(text: str, n: int) -> str:
    text = ' '.join((text or '').split())
    return text if len(text) <= n else text[:n - 1] + '…'


def progress_line(i: int, n: int, record: Dict[str, Any], spent: Decimal) -> str:
    cost = record.get('cost_usd')
    mark = {'pass': 'ok  ', 'fail': 'FAIL', 'error': 'ERR '}[record.get('verdict', 'error')]
    why = ', '.join(record.get('reasons') or []) if record.get('verdict') != 'pass' else ''
    return (f"[{i}/{n}] {mark} {record.get('seconds', 0):5.1f}s "
            f"{'US$%.3f' % cost if cost is not None else 'US$ ?   '} "
            f"(run US${spent:.2f}) {record['presets'][0]}"
            f"{' +' + str(len(record['presets']) - 1) if len(record['presets']) > 1 else ''}"
            f"{': ' + why if why else ''}")


def render(run_data: Dict[str, Any]) -> List[str]:
    """The run as a person reads it: the totals, then every question that did
    not pass with its reasons, then the passes by surface."""
    records = run_data.get('records') or []
    passed = [r for r in records if r.get('verdict') == 'pass']
    failed = [r for r in records if r.get('verdict') == 'fail']
    errors = [r for r in records if r.get('verdict') == 'error']
    secs = sorted(r.get('seconds') or 0 for r in records if r.get('verdict') != 'error')
    lines = [
        f"Preset check {run_data.get('started_at', '')[:16]}: {len(records)} of {run_data.get('planned', len(records))} "
        f"questions asked; {len(passed)} passed, {len(failed)} did not, {len(errors)} failed to run.",
        f"Cost US${run_data.get('spent_usd', 0):.2f} (cap US${run_data.get('max_cost', 0):.0f}); "
        + (f"answers took a median {statistics.median(secs):.0f}s, slowest {secs[-1]:.0f}s." if secs else 'no answers.'),
    ]
    if run_data.get('stopped'):
        lines.append(f"STOPPED: {run_data['stopped']}.")
    counts: Dict[str, int] = {}
    for r in failed + errors:
        for reason in r.get('reasons') or []:
            counts[reason] = counts.get(reason, 0) + 1
    if counts:
        lines.append('Why: ' + '; '.join(f'{REASONS.get(k, k)} {n}' for k, n in sorted(counts.items(),
                                                                                      key=lambda kv: -kv[1])))
    if failed or errors:
        lines.append('')
        lines.append('Did not pass:')
        for r in sorted(failed + errors, key=lambda x: -(x.get('seconds') or 0)):
            cost = r.get('cost_usd')
            lines.append(
                f"  {', '.join(r.get('presets') or [])}\n"
                f"    {_cut(r.get('question'), 150)}\n"
                f"    {', '.join(REASONS.get(k, k) for k in r.get('reasons') or [])}; "
                f"{r.get('seconds', 0):.0f}s, {'US$%.2f' % cost if cost is not None else 'cost unknown'}, "
                f"{len(r.get('tools') or [])} tool calls, {r.get('web_searches') or 0} searches, "
                f"{r.get('sources') or 0} sources"
                + (f"\n    {_cut(r.get('error'), 200)}" if r.get('error') else ''))
    by_surface: Dict[str, List[int]] = {}
    for r in records:
        for surface in r.get('surfaces') or ['?']:
            tally = by_surface.setdefault(surface, [0, 0])
            tally[0 if r.get('verdict') == 'pass' else 1] += 1
    if by_surface:
        lines.append('')
        lines.append('By surface (passed / did not): ' + '; '.join(
            f'{s} {p}/{f}' for s, (p, f) in sorted(by_surface.items())))
    return lines

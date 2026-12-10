"""
Socrates' closing lines and counter-questions (2026-12-04; the Socrates
Personality Layer doc, section 1; rollout 5).

Two things may end an answer, and code decides when, never the model alone:

1. A closing line: one of thirteen fixed sentences (the doc's nine, and four
   adopted on 2026-12-08 for placements, drill results, insider filings and
   reserves), the last one before the
   follow-up chip. At most one answer in five a reader (CLOSING_EVERY),
   never a reader's first answer, only when the question's words are on one
   of the line's topics, and the two Bold lines only in a conversation that
   names no company. The sentences are not in the system prompt: a turn
   that is allowed one gets the eligible lines in its turn context
   (`Turn.offer`, passed to `socrates_turn_context`), and the model uses one
   word for word or none. A line already in the conversation is taken out of
   the history the model is sent (`strip_history`), so a turn with no offer
   has no line to copy, and is not offered again in that conversation.

2. A counter-question: after a hyped question about exactly one company, a
   fixed template filled here from the platform's rows takes the place of
   the model's follow-up. At most one in four qualifying answers a reader
   (COUNTER_EVERY), never on a first question, never beside a closing line.
   No model writes any of it. Three of the doc's six are built, the ones
   whose fields exist: the warrants above the last close, insiders' take-up
   of the last placement, the Inferred share of a gold resource. Each names
   the company (the doc's warrant and insider wordings did not): the chip is
   also shown on a published answer's page, where no conversation carries it.

The rate is two counters on `UserAIUsage` (migration 0164):
`wit_answers_since_line` and `wit_qualifying_since_counter`. A slot is taken
with a conditional UPDATE before the model is called, so two requests cannot
both take it, and given back when the answer used no line.

`begin()` and `Turn.finish()` never raise: an answer must not fail over its
last sentence.
"""

from __future__ import annotations

import logging
import re
import zlib
from datetime import date
from typing import Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

# A closing line in at most one answer in this many.
CLOSING_EVERY = 5
# A counter-question in at most one qualifying answer in this many.
COUNTER_EVERY = 4
# Where the counters start (the columns' defaults): the first answer that may
# carry a line is a reader's second on-topic one; the first qualifying answer
# after a first question may carry a counter-question.
SINCE_LINE_START = CLOSING_EVERY - 1
SINCE_COUNTER_START = COUNTER_EVERY - 1
# The counters stop growing here.
COUNTER_CAP = 1000

SUBTLE, MEDIUM, BOLD = 'subtle', 'medium', 'bold'


class Line(NamedTuple):
    key: str
    text: str
    topics: frozenset
    tone: str
    # What the answer must have shown for the line to fit (the doc's "use after").
    condition: str


# The doc's nine, word for word, then the four adopted on 2026-12-08. A
# change here is a change to the doc; tests_socrates_wit pins every word.
CLOSING_LINES: Tuple[Line, ...] = (
    Line('adjectives', "Adjectives are free. Assays cost money.", frozenset({'release'}), MEDIUM,
         "the answer showed a release heavy on description and light on tables of results"),
    Line('opinion', "The press release has an opinion. The table has the numbers.", frozenset({'release'}), SUBTLE,
         "the answer set a release's wording beside the figures on file"),
    Line('pea', "A PEA is a question asked in the form of an answer.", frozenset({'pea'}), MEDIUM,
         "the answer gave a PEA's economics"),
    Line('cautionary', "The cautionary statement is the paragraph the lawyers read twice.",
         frozenset({'study', 'pea'}), MEDIUM,
         "the answer rested on a study or on forward-looking statements"),
    Line('mda', "I know that I know nothing. The MD&A knows the cash balance.",
         frozenset({'funding', 'dilution'}), MEDIUM,
         "the answer was about cash, runway or how the company is funded"),
    Line('warrants', "Know thyself. Also, know thy warrant schedule.", frozenset({'warrants', 'dilution'}), BOLD,
         "the answer was about warrant overhang"),
    Line('fully_funded', "Fully funded, as of the date of the release.", frozenset({'fully_funded'}), BOLD,
         'the answer showed a "fully funded" claim that was followed by a raise'),
    Line('inferred', "Inferred ounces are the ones taken on trust. The report says so in writing.",
         frozenset({'resource'}), MEDIUM,
         "the answer gave a resource's split by category"),
    Line('choice', "I have read the filing. The choice remains yours.", frozenset({'recommend'}), SUBTLE,
         "the answer declined to recommend"),
    # Four more, adopted 2026-12-08 (the growth plan doc's "Copy adopted"),
    # each on a topic of its own so no earlier line's offer changes.
    Line('up_to', "'Up to' is a ceiling, not a forecast.", frozenset({'placement'}), MEDIUM,
         'the answer showed a placement announced as "up to" an amount and not yet closed'),
    Line('core_length', "Core length is what the drill saw. True width is what the deposit has.",
         frozenset({'drill'}), MEDIUM,
         "the answer gave drill intercepts whose release says the true widths are not known"),
    Line('insider_form', "The form says what was bought. It never says why.", frozenset({'insiders'}), SUBTLE,
         "the answer listed insider trades"),
    Line('reserve', "A resource estimates what is there. A reserve is the part a study says pays to mine.",
         frozenset({'reserve'}), SUBTLE,
         "the answer gave a resource for a project with no mineral reserve on file"),
)

# "Up to" is a placement's word only as a ceiling: an amount in a currency
# after it ("up to $5 million", "up to C$10M", "up to CAD 2M"), a count of
# units or shares ("up to 20,000,000 units"), or the words in quotes. "The
# most up to date resource category" had offered the 'up_to' line
# (2026-12-08); "up to 5 g/t" is a grade. None of the 290 questions on file
# that day said "up to".
_UP_TO_AMOUNT = (r"\bup to\s+(?:(?:c|us|a|au|cad|cdn|usd|aud)?\s?\$\s?\d|(?:cad|cdn|usd|aud)\s?\d|"
                 r"\d[\d,.]*\s*(?:million |m |mm )?(?:units?|shares?|common shares|flow[- ]through)\b)|"
                 r"['\"‘’“”]up to['\"‘’“”]")

# A question's words -> the topics a closing line may follow. A gate only:
# the model still has to find that the line's condition holds. Three English
# idioms are not the topic (2026-12-08): investment funds ("which hedge funds
# hold it") are not funding, "raises questions" is not a raise, and a "proven
# track record" or team is not a reserve. Every hit of fund, raise and proven
# in the 290 questions on file that day was the money or reserve sense.
# Since 2026-12-09 (the review of that change) the kinds of fund are also
# read with a hyphen ("hedge-fund ownership") or two separators, and "funds"
# that hold, own, bought or sold something are the holders ("Which funds hold
# it?", "What institutional funds own shares?"). Lookbehinds are fixed-width
# in Python's re, hence one for each separator length.
_NOT_AN_INVESTMENT_FUND = ''.join(
    f'(?<!{kind}[- ])(?<!{kind}[- ]{{2}})' for kind in ('hedge', 'mutual', 'index', 'pension', 'wealth'))
_TOPIC_PATTERNS: Dict[str, str] = {
    'release': r"\breleases?\b|\bannounce(?:d|s|ment|ments)?\b|\bheadlines?\b|\bpromot\w*",
    'pea': r"\bpea\b|\bpreliminary economic assessment\b",
    'study': (r"\b(?:pfs|dfs|feasibility|pre-?feasibility|economic (?:study|assessment)|npv|irr|"
              r"technical report|43-101|forward[- ]looking|cautionary)\b"),
    'funding': (r"\b(?:runway|cash|burn(?: rate)?|"
                + _NOT_AN_INVESTMENT_FUND
                + r"(?:fund(?:ed|ing)|funds?(?!\s+(?:hold(?:s|ing|ings)?|own(?:s|ed|ing)?|bought|sold)\b))|"
                r"financ(?:e|ed|es|ing|ings)|working capital|going concern|treasury|"
                r"rais(?:e|es|ed|ing)(?!\s+(?:questions?|concerns?|doubts?|eyebrows?)\b))\b"),
    'dilution': r"\bdilut\w*",
    'warrants': r"\bwarrants?\b|\boverhang\b",
    'fully_funded': r"\bfully[- ]funded\b",
    'resource': (r"\b(?:inferred|indicated|measured|m&i|resource (?:estimate|categor\w+|split|update)|"
                 r"mineral resources?|categor(?:y|ies))\b"),
    'recommend': (r"\b(?:should i (?:buy|sell|hold|invest|own|add)|"
                  r"is (?:it|this|that|[\w .&'-]{2,40}?) an? (?:good |strong |safe )?(?:buy|sell|hold|investment)|"
                  r"worth (?:buying|owning|investing)|recommend\w*|would you (?:buy|sell|invest|own)|"
                  r"buy or sell|good investment)\b"),
    'placement': (r"\b(?:(?:private |brokered |non-brokered )?placements?|bought deal|upsiz\w*|"
                  r"flow[- ]through|lead agents?|subscription receipts?)\b|" + _UP_TO_AMOUNT),
    'drill': (r"\b(?:drill\w*|intercepts?|assays?|drill ?holes?|g/t|true widths?|core lengths?|"
              r"down[- ]hole|grade over|metres? of)\b"),
    'insiders': (r"\b(?:insiders?|sedi|insider (?:buying|selling|trades?|filings?)|"
                 r"(?:directors?|officers?|ceo|management) (?:bought|sold|buying|selling))\b"),
    'reserve': (r"\b(?:reserves?|proven(?!\s+(?:track|management|team|leaders?|operators?|"
                r"(?:mine[- ])?builders?)\b)|probable|mineable|mine life)\b"),
}
_TOPICS = {name: re.compile(pattern, re.I) for name, pattern in _TOPIC_PATTERNS.items()}

# The last words of an offer (see offer_text).
QUESTION_FOLLOWS = "The reader's question follows."

# The doc's four markers beside the Core Shack's BANNED_PHRASES.
# "how high" only as a price question ("how high can / will / could it go"),
# not "how high is the grade" (2026-12-06, the owner's choice).
EXTRA_HYPE = (r'\bhow high (?:can|will|could|would|might|may)\b[^?.!]{0,60}?\b(?:go|run|climb|rise|get)\b',
              r'\bundervalued\b', r'\bnext big\b', r'\bten[- ]bagger\b')

# A question that asks what a term means gets no closing line when it names
# no company (2026-12-06, the owner's choice): "what does fully funded mean"
# had ended on "I know that I know nothing. The MD&A knows the cash balance."
MEANING_QUESTION = re.compile(
    r"\bwhat\s+(?:does|do)\b.{0,60}\bmean\b|\bmeaning of\b|\bdefine\b|\bdefinition of\b|"
    r"\bwhat\s*(?:'s|is|are)\s+(?:an?|the)\s+[\w\-/&' ]{1,40}\??\s*$", re.I | re.S)

# Counter-question guards.
CAD_EXCHANGES = ('tsx', 'tsxv', 'cse')
MAX_CLOSE_AGE_DAYS = 7          # "the last close" is a recent one
MIN_WARRANTS = 500_000          # a class smaller than this is no overhang to ask about
INSIDER_SETTLE_DAYS = 10        # SEDI filings of a closing have had time to arrive
MIN_TAKE_UP = 0.001             # under a tenth of a percent prints as "0%"
LAST_PLACEMENT_MAX_DAYS = 730   # an older "last placement" may not be the last
MIN_RESOURCE_OZ = 50_000
MIN_INFERRED_PCT = 10
# How many earlier questions of the conversation are read for a company's name.
HISTORY_QUESTIONS_READ = 6

_QUOTES = str.maketrans({'‘': "'", '’': "'", '“': '"', '”': '"'})


def _fold(text: str) -> str:
    """Typographic quotes straightened and whitespace collapsed, for finding
    a line however the model set it."""
    return re.sub(r'\s+', ' ', (text or '').translate(_QUOTES))


def _line_pattern(line: Line) -> 're.Pattern':
    words = [re.escape(w) for w in _fold(line.text).split(' ')]
    core = r'\s+'.join(words).replace("'", "['‘’]")
    return re.compile(r'[ \t]*[*_]{0,3}' + core + r'[*_]{0,3}')


_LINE_PATTERNS = tuple((line, _line_pattern(line)) for line in CLOSING_LINES)


def lines_in(text: str) -> List[Line]:
    """The closing lines `text` carries, in the list's order."""
    if not text:
        return []
    return [line for line, pattern in _LINE_PATTERNS if pattern.search(text)]


def strip_lines(text: str) -> str:
    """`text` without any closing line (and the blank space it leaves)."""
    out = text or ''
    for _line, pattern in _LINE_PATTERNS:
        out = pattern.sub('', out)
    if out == (text or ''):
        return out
    return re.sub(r'\n{3,}', '\n\n', out).rstrip()


def strip_history(history: Optional[Sequence[dict]]) -> Set[str]:
    """Take every closing line out of the assistant turns of `history`, in
    place, and return the keys of the lines that were there. The model then
    sees no line to copy on a turn that offers none; the reader's saved
    dialogue keeps what was shown."""
    used: Set[str] = set()
    for turn in history or []:
        if not isinstance(turn, dict) or turn.get('role') != 'assistant':
            continue
        content = turn.get('content')
        if not isinstance(content, str):
            continue
        found = lines_in(content)
        if found:
            used.update(line.key for line in found)
            turn['content'] = strip_lines(content) or content
    return used


def topics_of(message: str) -> Set[str]:
    return {name for name, pattern in _TOPICS.items() if pattern.search(message or '')}


def names_a_company(message: str, history: Optional[Sequence[dict]] = None) -> bool:
    """Whether the question, or one of the conversation's last questions,
    names a company on file."""
    from core.socrates_context import find_companies
    if find_companies(message or ''):
        return True
    earlier = [t.get('content') for t in (history or [])
               if isinstance(t, dict) and t.get('role') == 'user' and isinstance(t.get('content'), str)]
    return any(find_companies(q) for q in earlier[-HISTORY_QUESTIONS_READ:])


def eligible_lines(message: str, *, about_company: bool, used: Optional[Set[str]] = None) -> Tuple[Line, ...]:
    """The lines a turn may be offered: on one of the question's topics, not
    yet used in the conversation, and a Bold one only when the conversation
    names no company (the doc's tone key: Bold never on a page about a named
    company without an editor's review)."""
    topics = topics_of(message)
    if not topics:
        return ()
    if not about_company and MEANING_QUESTION.search(message or ''):
        return ()
    used = used or set()
    return tuple(line for line in CLOSING_LINES
                 if line.topics & topics and line.key not in used
                 and not (line.tone == BOLD and about_company))


def offer_text(lines: Sequence[Line]) -> str:
    """The block of the turn context that allows one closing line. It ends
    by handing over to the question: without that sentence, on a question
    that names no company (no resolved block between the two), the model
    took the note for the whole message and answered that it saw no question,
    in 3 of 4 live trials on 2026-12-04; with it, every trial answered (3 of
    3 before the deploy, 2 of 2 through the deployed pipeline)."""
    rows = '\n'.join(f'- {line.text} (only if {line.condition})' for line in lines)
    return (
        "Closing line. This answer, and only this one, may end with one closing line from the list below: "
        "copied word for word, as a paragraph of its own, the last thing before the [[follow-up]] line. "
        "Use one only if the condition beside it is true of the answer you wrote; if none is, end without "
        "one, which is the usual case. Never change a word of a line, never add to it, never write one of "
        "your own in its place, never put a company's name in or beside it, never use two, and do not "
        "copy the condition.\n" + rows + "\n\n" + QUESTION_FOLLOWS
    )


# --------------------------------------------------------------------------
# Hype markers
# --------------------------------------------------------------------------

def hype_patterns() -> List[str]:
    from core.views.core_shack import BANNED_PHRASES
    return [*BANNED_PHRASES, *EXTRA_HYPE]


def hype_marker(message: str, names: Sequence[str] = (), ticker: str = '') -> Optional[str]:
    """The first hype marker in `message`, or None. A company's `names` (in
    any case) and its `ticker` (as written, in capitals) are taken out
    first: "Blue Moon Metals" is a name, not "moon"."""
    text = message or ''
    for name in sorted({n for n in names if n and len(n) >= 3}, key=len, reverse=True):
        text = re.sub(re.escape(name), ' ', text, flags=re.I)
    if ticker and len(ticker) >= 2:
        text = re.sub(r'(?<![A-Za-z0-9])' + re.escape(ticker.upper()) + r'(?![A-Za-z0-9])', ' ', text)
    low = text.lower()
    for pattern in hype_patterns():
        m = re.search(pattern, low)
        if m:
            return m.group(0)
    return None


# --------------------------------------------------------------------------
# Counter-questions
# --------------------------------------------------------------------------

_LEGAL_TAIL = re.compile(r',?\s+(?:inc|ltd|corp|corporation|limited|plc|co|company)\.?$', re.I)


def short_name(company) -> str:
    """'Banyan Gold Corp.' -> 'Banyan Gold': the name a reader types, which
    the question card also resolves."""
    name = (getattr(company, 'name', '') or '').strip()
    for _ in range(2):
        cut = _LEGAL_TAIL.sub('', name.rstrip('.')).strip()
        if not cut or cut == name:
            break
        name = cut
    return name


def possessive(name: str) -> str:
    return f"{name}'" if name.endswith(('s', 'S')) else f"{name}'s"


def millions(n: float) -> str:
    """'49.4M', '12M', '0.5M'."""
    text = f'{float(n) / 1e6:.1f}'
    return (text[:-2] if text.endswith('.0') else text) + 'M'


def money(amount: float) -> str:
    """'C$1.2M', 'C$1.0M' (from C$999,950), 'C$735,000'."""
    amount = float(amount or 0)
    if amount >= 999_500_000:
        return f'C${amount / 1e9:.1f}B'
    if amount >= 999_950:
        return f'C${amount / 1e6:.1f}M'
    return f'C${amount:,.0f}'


def percent(share: float) -> str:
    """A share of a whole as the sentence prints it: whole numbers from
    10%, one decimal below it ('0.6%', '5%', '7.4%'), so a small take-up is
    not rounded up to "1%"."""
    pct = float(share) * 100
    if pct >= 9.95:
        return f'{round(pct)}%'
    text = f'{pct:.1f}'
    return (text[:-2] if text.endswith('.0') else text) + '%'


def round_priced(value) -> bool:
    """A strike as a release states it, at most three decimals. One with
    more (C$1.0184, C$0.4552) is another currency's strike converted at the
    closing day's rate: not a figure to print as the strike."""
    from decimal import Decimal
    try:
        d = Decimal(str(value)).normalize()
    except Exception:  # noqa: BLE001
        return False
    return -d.as_tuple().exponent <= 3


def ounces_text(oz: float) -> str:
    """'1.2M', '850,000' (to the nearest thousand)."""
    oz = float(oz)
    if oz >= 999_500:
        return millions(oz)
    return f'{round(oz, -3):,.0f}'


def _latest_close(company, today: date) -> Optional[float]:
    """The company's last close in Canadian dollars, when it is recent."""
    from core.models import StockPrice
    row = (StockPrice.objects.filter(company=company).order_by('-date')
           .values('close_price', 'currency', 'date').first())
    if not row or (row['currency'] or 'CAD') != 'CAD' or not row['close_price']:
        return None
    if row['date'] > today or (today - row['date']).days > MAX_CLOSE_AGE_DAYS:
        return None
    close = float(row['close_price'])
    return close if close > 0 else None


def warrant_question(company, today: date) -> Optional[str]:
    """The largest live class of warrants with its strike above the last
    close. Canadian listings; closed rounds the Dilution Receipt counts (a
    release behind them, a count that fits the amount), with the ratio and
    strike on file and no consolidation since; nothing while the receipt is
    held (a consolidation not on record)."""
    from core.dilution_receipt import SHARE_TYPES, _has_release, price_text, receipt_data
    from core.models import Financing
    from core.share_terms import current_counts, financing_day
    from core.views.warrant_radar import DEFAULT_WARRANT_COVERAGE, _units_look_sane, _warrant_classes

    if (company.exchange or '').lower() not in CAD_EXCHANGES:
        return None
    close = _latest_close(company, today)
    if close is None:
        return None
    if receipt_data(company, today=today).get('reason'):
        return None
    financings = [f for f in (Financing.objects.filter(company=company, is_deleted=False, status='closed',
                                                       financing_type__in=SHARE_TYPES, receipts_in_escrow=False)
                              .prefetch_related('structures', 'source_flag'))
                  if financing_day(f)]
    in_current_terms, _known = current_counts(company.id, financings)
    best: Optional[Tuple[int, float]] = None
    for f in financings:
        original = f.securities_issued or 0
        if not original or in_current_terms.get(f.id) != original:
            continue    # no count, or counted in old shares
        if not _has_release(f) or not _units_look_sane(f):
            continue
        for _key, units, ratio, on_file, strike, expiry in _warrant_classes(f, DEFAULT_WARRANT_COVERAGE, today):
            if not units or not on_file or strike is None or expiry is None or expiry < today:
                continue
            if not round_priced(strike):
                continue
            warrants = int(units * ratio)
            if float(strike) <= close:
                continue
            if best is None or warrants > best[0]:
                best = (warrants, float(strike))
    if best is None or best[0] < MIN_WARRANTS:
        return None
    warrants, strike = best
    pct = round((strike / close - 1) * 100)
    if pct < 1:
        return None
    return (f"{millions(warrants)} {short_name(company)} warrants sit at C${price_text(strike)}, "
            f"{pct}% above the last close. What happens to the share count if the price gets there?")


def insider_question(company, user, today: date) -> Optional[str]:
    """Insiders' take-up of the last closed placement, as the Insider
    Placement Tracker matches it. A Prospector figure, so only for a reader
    of that tier; only when filings were matched, all in Canadian dollars."""
    from core.dilution_receipt import _has_release
    from core.entitlements import meets_tier
    from core.insider_signals import participation_by_financing
    from core.models import Financing
    from core.share_terms import financing_day

    if not meets_tier(user, 'prospector'):
        return None
    # A bought deal counts as the last placement (2026-12-06, the owner's
    # choice): Strike Point's question had quoted its C$2.0M placement of
    # 2026-09-04 though a C$190M bought deal closed after it.
    placements = [f for f in (Financing.objects.filter(company=company, is_deleted=False,
                                                       financing_type__in=('private_placement', 'bought_deal'))
                              .exclude(status='cancelled').prefetch_related('source_flag'))
                  if financing_day(f)]
    if not placements:
        return None
    last = max(placements, key=lambda f: (financing_day(f), f.id))
    # The newest placement on file has to be the closed one the sentence is
    # about: an open round after it would be "the last placement" too.
    if last.status != 'closed' or not last.closing_date:
        return None
    age = (today - last.closing_date).days
    if age < INSIDER_SETTLE_DAYS or age > LAST_PLACEMENT_MAX_DAYS:
        return None
    amount = float(last.amount_raised_usd or 0)
    if amount <= 0 or not _has_release(last):
        return None
    part = participation_by_financing([last]).get(last.id)
    if not part or part.get('foreign_count') or not part.get('value'):
        return None
    value = float(part['value'])
    if value > amount * 1.02:
        return None     # more than the round: a filing that is not this round's
    share = min(value / amount, 1.0)
    if share < MIN_TAKE_UP:
        return None
    what = 'bought deal' if last.financing_type == 'bought_deal' else 'placement'
    return (f"Insiders took {percent(share)} of {possessive(short_name(company))} last {what}, "
            f"{money(value)} of {money(amount)}. How much of their own money is in the thesis?")


def inferred_question(company) -> Optional[str]:
    """The Inferred share of a gold company's resource: the newest estimate
    of each active project, Measured and Indicated beside Inferred as
    `summarize_resources` separates them."""
    from core.index_calc import assign_commodity
    from core.models import Project, ResourceEstimate
    from core.views.investor_tools import summarize_resources

    projects = list(Project.objects.filter(company=company, is_active=True))
    if assign_commodity(company, projects)[0] != 'gold':
        return None     # the sentence says "oz": gold ounces
    counted = inferred = 0.0
    for project in projects:
        rows = list(ResourceEstimate.objects.filter(project=project))
        dated = [r for r in rows if r.report_date]
        if not dated:
            continue
        newest = max(r.report_date for r in dated)
        summary = summarize_resources([r for r in dated if r.report_date == newest], 'gold')
        if summary is None:
            continue
        counted += float(summary['mi_oz'] or 0) + float(summary['inferred_oz'] or 0)
        inferred += float(summary['inferred_oz'] or 0)
    if counted < MIN_RESOURCE_OZ:
        return None
    pct = round(inferred / counted * 100)
    if pct < MIN_INFERRED_PCT:
        return None
    return (f"{short_name(company)} carries {ounces_text(counted)} oz in its resource, {pct}% of it Inferred. "
            f"How many of those ounces would you count before the next estimate?")


def filled_questions(company, user, today: Optional[date] = None) -> List[Tuple[str, str]]:
    """[(kind, question)] for every counter-question the company's rows fill.
    A builder that fails is left out."""
    from core.trading_calendar import today_et
    today = today or today_et()
    out = []
    for kind, build in (('warrants', lambda: warrant_question(company, today)),
                        ('insiders', lambda: insider_question(company, user, today)),
                        ('inferred', lambda: inferred_question(company))):
        try:
            text = build()
        except Exception:  # noqa: BLE001
            logger.exception('[SOCRATES WIT] %s counter-question failed for company %s', kind, company.pk)
            text = None
        if text:
            out.append((kind, text))
    return out


def the_one_company(message: str, scoped=None):
    """The single company a question is about: the scope and what the
    question names must come to exactly one. None otherwise."""
    from core.models import Company
    from core.socrates_context import find_companies
    ids = list(find_companies(message or ''))
    if scoped is not None and scoped.id not in ids:
        ids.insert(0, scoped.id)
    if len(ids) != 1:
        return None
    if scoped is not None and scoped.id == ids[0]:
        return scoped
    return Company.objects.filter(pk=ids[0], is_active=True, is_deleted=False).first()


def counter_question(message: str, scoped=None, user=None, today: Optional[date] = None) -> Optional[Tuple[str, str]]:
    """(kind, question) when `message` is a hyped question about exactly one
    company and one of the templates fills; else None. The same question
    gets the same template."""
    if not hype_marker(message):
        return None
    company = the_one_company(message, scoped)
    if company is None:
        return None
    if not hype_marker(message, (company.name, short_name(company)), company.ticker_symbol or ''):
        return None
    filled = filled_questions(company, user, today)
    if not filled:
        return None
    return filled[zlib.crc32((message or '').encode('utf-8')) % len(filled)]


# --------------------------------------------------------------------------
# One answer
# --------------------------------------------------------------------------

class Turn:
    """One answer's allowance. `offer` is the block for the turn context, or
    None. Call `finish()` once the answer is whole (or failed): it settles
    the counters and returns the counter-question that takes the follow-up's
    place, or None."""

    def __init__(self):
        self.active = False
        self.offer: Optional[str] = None
        self.offered: Tuple[Line, ...] = ()
        self.reserved = False
        self.finished = False
        self.usage_pk = None
        self.user = None
        self.message = ''
        self.company = None

    def _rows(self):
        from core.models import UserAIUsage
        return UserAIUsage.objects.filter(pk=self.usage_pk)

    def _begin(self, user, usage, message, company, mode, history):
        # Always: the model is never sent an earlier closing line.
        used = strip_history(history)
        usage_pk = getattr(usage, 'pk', None)
        # Not on a cross-examination or the Saturday re-ask.
        if mode or user is None or not isinstance(usage_pk, int) or not isinstance(message, str):
            return
        self.active = True
        self.usage_pk, self.user, self.message, self.company = usage_pk, user, message, company
        if not topics_of(message):
            return
        about_company = company is not None or names_a_company(message, history)
        eligible = eligible_lines(message, about_company=about_company, used=used)
        if not eligible:
            return
        # The slot: at least four answers since the last line, and not the
        # reader's first answer (total_messages counts answered questions and
        # this one is not recorded yet).
        took = self._rows().filter(wit_answers_since_line__gte=SINCE_LINE_START,
                                   total_messages__gte=1).update(wit_answers_since_line=0)
        if not took:
            return
        self.reserved = True
        self.offered = eligible
        self.offer = offer_text(eligible)

    def _finish(self, answer: str, counted: bool, partial: bool) -> Optional[str]:
        from django.db.models import F, Value
        from django.db.models.functions import Least

        if not self.active or self.finished:
            return None
        self.finished = True
        found = lines_in(answer or '')
        if self.reserved:
            if not found:
                # Offered and not used: the slot goes back.
                self._rows().update(wit_answers_since_line=SINCE_LINE_START)
            else:
                logger.info('[SOCRATES WIT] closing line user=%s line=%s offered=%s',
                            getattr(self.user, 'pk', None), ','.join(line.key for line in found),
                            ','.join(line.key for line in self.offered))
        elif found:
            # No offer was made. The history is stripped, so this should not
            # happen; if it does, it still counts against the rate.
            logger.warning('[SOCRATES WIT] closing line with no offer user=%s line=%s',
                           getattr(self.user, 'pk', None), ','.join(line.key for line in found))
            self._rows().update(wit_answers_since_line=0)
        elif counted:
            self._rows().update(wit_answers_since_line=Least(F('wit_answers_since_line') + 1, Value(COUNTER_CAP)))
        if not counted or partial:
            return None
        picked = counter_question(self.message, self.company, self.user)
        if picked is None:
            return None
        kind, question = picked
        if not found:
            # Never beside a closing line, never on a first question
            # (total_messages now includes this answer).
            fired = self._rows().filter(wit_qualifying_since_counter__gte=SINCE_COUNTER_START,
                                        total_messages__gte=2).update(wit_qualifying_since_counter=0)
            if fired:
                logger.info('[SOCRATES WIT] counter-question user=%s kind=%s', getattr(self.user, 'pk', None), kind)
                return question
        self._rows().update(
            wit_qualifying_since_counter=Least(F('wit_qualifying_since_counter') + 1, Value(COUNTER_CAP)))
        return None

    def finish(self, answer: str, *, counted: bool, partial: bool = False) -> Optional[str]:
        """Settle the counters for this answer; the counter-question to put
        in place of the follow-up, or None. Safe to call twice (the second
        call does nothing) and never raises."""
        try:
            return self._finish(answer, counted, partial)
        except Exception:  # noqa: BLE001
            logger.exception('[SOCRATES WIT] finish failed')
            return None


def begin(user, usage, message, *, company=None, mode: str = '', history=None) -> Turn:
    """Before the model is called: strip earlier closing lines from
    `history` (in place) and decide whether this answer may carry one.
    Never raises."""
    turn = Turn()
    try:
        turn._begin(user, usage, message, company, mode or '', history)
    except Exception:  # noqa: BLE001
        logger.exception('[SOCRATES WIT] begin failed')
    return turn

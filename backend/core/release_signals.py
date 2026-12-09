"""
More questions on the one Jev call made for every newly stored release
(2026-12-08, the Jev audit of that day).

The call in core/release_type_decisions.py already asks six questions over
``{company, headline}``: the three financing questions, the release type,
reports_result and management_change. Jev answers each question on its own
("You can add or remove questions without changing the others' results",
docs.typesafe.ai, cookbooks/parallel_questions) and bills input tokens only,
so these eight ride the same request: the headline is read once more for
things code was reading with keyword lists.

    item_kind           what the item is: a press release, or a form, a deck,
                        commentary, a video, a newsletter, a placeholder, or
                        another company's news. A review list (the Django
                        release list's "Jev: not a release" filter), never a
                        deletion: the "Not a release" action stays a person's.
    report_status       whether the headline concerns a technical report,
    report_kind         resource or reserve estimate or economic study, at
                        which step, and which kind. Read by the report flagger
                        (tasks._maybe_flag_report) and the hunt's triage
                        (report_hunter.build_target), with the keyword list
                        and the triage regexes as the fallback.
    share_consolidation, name_or_symbol_change, taken_over, listing_change
                        identity events, listed for the owner in the Monday
                        quality mail and the release list's filter; a share
                        consolidation also holds a Dilution Receipt
                        (share_terms.names_consolidation).
    financing_step      which step of a financing: read by the supersede pass
                        for a flag no one has read (supersede_recorded_flags)
                        and by backfill_closing_flags' pre-filter.

What stays in code: every threshold (settings.JEV), every action, and
everything about dates, amounts and ratios.

Stored on NewsRelease.jev_signals as plain values (``parse``) with
``VERSION``; a row answered before these questions existed has None, and
``manage.py jev_signals_backfill`` asks only these questions for it.
"""
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# Bump when a question's wording changes: the backfill asks again for rows
# answered under another version.
VERSION = 1

ITEM_KINDS = {
    'press_release': (
        "A press release, news release or statement issued by `company` about its own business, "
        "including a joint release with a partner and an exchange announcement that reports company "
        "news (results, a financing, drilling, a deal, a meeting's outcome, a management change, a "
        "notice to shareholders), a quarterly activities report with its cash flow report (Appendix 5B), "
        "and a notice that the company will present at a conference or webinar."
    ),
    'regulatory_form': (
        "An exchange or regulatory form or meeting paper rather than news: an ASX Appendix (2A, 3B, "
        "3Y, 3Z), a cleansing notice, a substantial holder notice, a director's interest notice, a "
        "statement of CDIs, a distribution schedule or top-20 holders list, a notice of meeting, a "
        "form of proxy or voting instruction form, or a constitution."
    ),
    'presentation_or_fact_sheet': (
        "A corporate or investor presentation, slide deck or fact sheet, including one for a "
        "conference or a webinar."
    ),
    'media_or_commentary': (
        "An article, interview, opinion piece, market commentary, sector report or explainer rather "
        "than an announcement of an event at `company`: for example a piece on metal prices or "
        "demand, a 'what is' guide, a list of stocks, an analyst's or newsletter writer's report, or "
        "an interview with an executive."
    ),
    'video_or_podcast': 'A video, podcast, webcast or webinar recording.',
    'newsletter': 'An issue of a newsletter, investor brief or blog.',
    'not_a_headline': (
        "Not a headline: placeholder text (lorem ipsum), a distribution legend or disclaimer line, "
        "navigation or button text, a file name, a date alone, or a fragment."
    ),
    'unrelated': (
        "News about another company or another subject in which `company` takes no part, or spam."
    ),
}

ITEM_KIND_INSTRUCTIONS = (
    "`headline` is the title of an item listed in the news section of `company`'s website. What "
    "kind of item is it? Words that are part of `company`'s name are not events."
)

REPORT_STATUSES = {
    'filed': (
        "The headline announces that a technical report (such as an NI 43-101 report, or an amended "
        "or updated one) has been filed or posted."
    ),
    'results': (
        "The headline announces the results of a new or updated mineral resource or mineral reserve "
        "estimate, or of a preliminary economic assessment (PEA), pre-feasibility, feasibility or "
        "scoping study: the figures are released now and a technical report is to follow."
    ),
    'in_progress': (
        "The headline announces that such an estimate, study or report has been commissioned, "
        "started, is under way, planned, on schedule, delayed or due later, without its results."
    ),
    'about_existing': (
        "The headline is about an estimate, study or report already released: a webinar, "
        "presentation or conference about it, a clarification or correction, or work that follows "
        "from it."
    ),
    'mention': (
        "The headline is mainly about something else, such as drill results, a financing, a "
        "permit or a deal, and mentions a resource, study or report only in passing, for example "
        "drilling to expand or convert a resource or results outside the resource."
    ),
    'none': 'No technical report, mineral resource or reserve estimate or economic study is involved.',
}

REPORT_STATUS_INSTRUCTIONS = (
    "Does `headline`, issued by `company`, concern a technical report, a mineral resource or "
    "mineral reserve estimate, or an economic study (PEA, pre-feasibility, feasibility or scoping "
    "study), and at which step? Words that are part of `company`'s name are not events."
)

REPORT_KINDS = {
    'pea': 'A preliminary economic assessment (PEA).',
    'pfs': 'A pre-feasibility study (PFS).',
    'fs': 'A feasibility study, definitive feasibility study (DFS) or bankable feasibility study.',
    'mre': 'A mineral resource or mineral reserve estimate, including a maiden or updated resource.',
    'scoping': 'A scoping study.',
    'technical_report': 'A technical report (such as an NI 43-101 report) whose kind the headline does not name.',
    'none': 'No study, estimate or technical report.',
}

REPORT_KIND_INSTRUCTIONS = (
    "Which kind of study, estimate or technical report does `headline` concern? When it names "
    "several, choose the one it leads with."
)

FINANCING_STEPS = {
    'announcement': 'A new financing is announced, launched, arranged, priced or agreed in a term sheet.',
    'amendment': 'A financing announced earlier is increased (upsized), repriced, amended or extended.',
    'tranche_closing': 'A first or interim tranche of a financing closes, with more to come.',
    'final_closing': 'A financing closes or is completed, or its final tranche closes.',
    'proceeds': 'Cash is received from exercised warrants or options, or a loan is drawn down.',
    'none': 'No step of a financing is announced.',
}

FINANCING_STEP_INSTRUCTIONS = (
    "Which step of a financing by `company` (a placement, offering, loan, convertible, royalty or "
    "stream sale, strategic investment or warrant exercise) does `headline` announce? A headline "
    "that announces an offering and its closing in one is a closing. A financing said to be fully "
    "subscribed, fully allocated or oversubscribed, or to close soon, has not closed yet: it is an "
    "announcement, or an amendment of one announced earlier."
)


IDENTITY_QUESTIONS = {
    'share_consolidation': (
        "Does `headline` announce a consolidation or reverse split of `company`'s own shares, "
        "whether proposed, approved, given an effective date or completed? A headline that says "
        "'consolidation' with a ratio, an effective date or the trading of shares means the shares. "
        "A consolidation of land, claims or properties is not a share consolidation."
    ),
    'name_or_symbol_change': (
        "Does `headline` announce that `company` changes its corporate name or its trading symbol, "
        "whether proposed, approved or effective? Renaming a project, a property or a subsidiary "
        "is not, and neither is a new or changed symbol on an additional market only (the OTC "
        "markets, OTCQB, OTCQX, OTC Pink, Frankfurt)."
    ),
    'taken_over': (
        "Does `headline` announce that `company` itself is to be acquired by, merged into or "
        "amalgamated with another company, or that such a deal is agreed, approved or completed? "
        "`company` acquiring another company or a property is not."
    ),
    'listing_change': (
        "Does `headline` announce that `company`'s shares are halted, under a cease trade order, "
        "to be delisted, or moving to another stock exchange or tier (such as graduating to the TSX "
        "or moving to the CSE)? A trading halt lifted is not, and neither is a listing on, or an "
        "upgrade within, an additional market beside the main one (OTCQB, OTCQX, OTC Pink, "
        "Frankfurt, a US exchange)."
    ),
}

CHOICES = {
    'item_kind': (ITEM_KIND_INSTRUCTIONS, ITEM_KINDS),
    'report_status': (REPORT_STATUS_INSTRUCTIONS, REPORT_STATUSES),
    'report_kind': (REPORT_KIND_INSTRUCTIONS, REPORT_KINDS),
    'financing_step': (FINANCING_STEP_INSTRUCTIONS, FINANCING_STEPS),
}


def questions() -> dict:
    """The eight questions; fresh SDK objects each call."""
    from typesafe_sdk import Choice, Noul
    qs = {name: Choice(instructions=instructions, criteria=dict(options))
          for name, (instructions, options) in CHOICES.items()}
    qs.update({name: Noul(instructions=text) for name, text in IDENTITY_QUESTIONS.items()})
    return qs


def parse(response) -> Optional[dict]:
    """The answers to questions() as plain values for NewsRelease.jev_signals:
    each Choice as {'choice', 'confidence', 'p': {option: probability}}, each
    Noul as its probability, plus 'v'. A question missing or unreadable is
    left out on its own; None when none of them could be read."""
    out = {}
    answers = getattr(response, 'answers', None) or {}
    for name, (_instructions, options) in CHOICES.items():
        try:
            answer = answers[name]
            choice = str(answer.choice)
            if choice not in options:
                raise ValueError(f'unknown option {choice!r}')
            out[name] = {
                'choice': choice,
                'confidence': round(float(answer.confidence), 4),
                'p': {str(k): round(float(v), 4) for k, v in dict(answer.probabilities).items()},
            }
        except (KeyError, AttributeError, TypeError, ValueError) as exc:
            logger.debug("Jev signal %s unreadable: %s: %s", name, type(exc).__name__, exc)
    for name in IDENTITY_QUESTIONS:
        try:
            out[name] = round(float(answers[name].noul), 4)
        except (KeyError, AttributeError, TypeError, ValueError) as exc:
            logger.debug("Jev signal %s unreadable: %s: %s", name, type(exc).__name__, exc)
    if not out:
        return None
    out['v'] = VERSION
    return out


# --------------------------------------------------------------------------
# Reading a stored answer
# --------------------------------------------------------------------------

def choice_of(signals: Optional[dict], name: str, min_confidence: float = 0.0) -> str:
    """A stored Choice's option when its confidence reaches `min_confidence`,
    else ''."""
    answer = (signals or {}).get(name)
    if not isinstance(answer, dict):
        return ''
    if float(answer.get('confidence') or 0.0) < min_confidence:
        return ''
    return str(answer.get('choice') or '')


def probability_of(signals: Optional[dict], name: str, option: str = '') -> Optional[float]:
    """A stored Noul's probability, or a Choice option's probability; None
    when not answered."""
    answer = (signals or {}).get(name)
    if answer is None:
        return None
    if isinstance(answer, dict):
        p = (answer.get('p') or {}).get(option)
        return float(p) if p is not None else None
    try:
        return float(answer)
    except (TypeError, ValueError):
        return None


def _conf(key: str, default: float) -> float:
    from django.conf import settings
    return float(getattr(settings, 'JEV', {}).get(key, default))


# --------------------------------------------------------------------------
# Technical-report flags and the hunt's triage
# --------------------------------------------------------------------------
#
# Replayed 2026-12-08 over every NewsReportFlag on file (377 with a review
# outcome), the answers of report_status at confidence >= 0.75:
#
#                    filed results in_progress about_existing mention none
#     processed         85      57           3              0       0    0
#     dismissed         32      59          59             10      25    0
#
# Dismissals are not clean negatives (a results release whose report was
# already on file is dismissed), so the rule is read off the processed row:
# no processed flag sits in about_existing, mention or none, and a keyword
# hit there is not flagged (35 of the 222 dismissed). in_progress keeps its
# flag (three processed flags read so: "Undertakes New Mineral Resource
# Estimate", "Commissions Pre-Feasibility Study") and the triage files it
# not_expected. Against the regex triage (classify_release) the two disagree
# on 23 flags whether to hunt, and Jev read 22 of the headlines right
# ("Selects SRK Consulting to Complete Maiden Mineral Resource Estimate" is
# not a results release; "Epic Gold Announces 440,000 Ounce Inferred
# Mineral Resource" is). Without a keyword, filed or results at >= 0.9 is
# flagged: in 1,000 random releases two such had none ("Preliminary
# Economics Assessment", "the Largest Lithium Pegmatite Resource").

NOT_A_REPORT_EVENT = ('about_existing', 'mention', 'none')
REPORT_EVENT = ('filed', 'results')


def report_flag_decision(keywords: list, signals: Optional[dict]) -> tuple:
    """(flag, reason) for a new release. No answer: the keyword hit alone,
    as before."""
    status = choice_of(signals, 'report_status', _conf('REPORT_STATUS_MIN_CONFIDENCE', 0.75))
    if keywords:
        if status in NOT_A_REPORT_EVENT:
            return False, f'keyword hit, but Jev reads it as {status}'
        return True, 'keywords' + (f', Jev {status}' if status else '')
    if choice_of(signals, 'report_status', _conf('REPORT_JEV_ONLY_CONFIDENCE', 0.90)) in REPORT_EVENT:
        return True, f"Jev {choice_of(signals, 'report_status')} with no keyword"
    return False, 'no keywords'


def report_category(signals: Optional[dict]) -> str:
    """The hunt's category (report_hunter.CATEGORY_*) from Jev's answer at
    the gate, or '' to leave it to classify_release."""
    status = choice_of(signals, 'report_status', _conf('REPORT_STATUS_MIN_CONFIDENCE', 0.75))
    if status in REPORT_EVENT:
        return status            # 'filed' and 'results' are the hunter's own names
    if status:
        return 'forward'
    return ''


# report_kind -> the hunter's report types (NewsReportFlag.REPORT_TYPE_CHOICES).
# A scoping study has no type of its own there.
REPORT_TYPES = {'pea': 'pea', 'pfs': 'pfs', 'fs': 'dfs', 'mre': 'mre', 'technical_report': 'ni43101'}


def report_type(signals: Optional[dict]) -> str:
    """The report type Jev reads in the headline at the gate, or ''."""
    return REPORT_TYPES.get(choice_of(signals, 'report_kind', _conf('REPORT_STATUS_MIN_CONFIDENCE', 0.75)), '')


# --------------------------------------------------------------------------
# Financing step
# --------------------------------------------------------------------------
#
# Replayed 2026-12-08 over 1,500 financing flags Claude had read in full
# (its five-way stage the label), financing_step at confidence >= 0.8:
# announcement 276 of 289, final closing 431 of 461, tranche closing 66 of
# 78, upsize 101 of 119; 21 disagreed on closing or not, 15 of them non-raise
# "closings" Claude typed other (a royalty sale, shares for debt).

CLOSING_STEPS = ('tranche_closing', 'final_closing', 'proceeds')
EARLIER_STEPS = ('announcement', 'amendment')


def financing_step(signals: Optional[dict]) -> str:
    """Jev's financing step at JEV['FINANCING_STEP_MIN_CONFIDENCE'] (0.8), or ''."""
    return choice_of(signals, 'financing_step', _conf('FINANCING_STEP_MIN_CONFIDENCE', 0.80))


# --------------------------------------------------------------------------
# Review lists
# --------------------------------------------------------------------------
#
# item_kind, replayed 2026-12-08 at confidence >= 0.75: of 893 rows judged
# not a release (body refused, the summariser's or an editor's verdict) it
# names 498 a form, deck, commentary, video, newsletter or placeholder; of
# 1,200 shown rows with a summary it names 24 not a press release, about half
# of them right (interviews, guides, circulars, a 40-F) and most of the rest
# "unrelated" on a headline under the company's former name (Tincorp at Auro
# Metals, Callinex at Visionary), which names_own_company() takes back.

def names_own_company(company, title: str) -> bool:
    """Whether the headline names the company by its name, a former name or
    its ticker (the news guard's test)."""
    from core.news_guard import name_keys, names_company
    keys = set()
    for name in [getattr(company, 'name', ''), *(getattr(company, 'former_names_list', None) or [])]:
        keys |= name_keys(name)
    return names_company(title, keys, getattr(company, 'ticker_symbol', '') or '')


def not_a_release_kind(release) -> str:
    """Jev's item_kind when it is not a press release at the gate
    (JEV['ITEM_KIND_MIN_CONFIDENCE'], 0.75), else ''. 'unrelated' on a
    headline that names the company is taken back."""
    kind = choice_of(release.jev_signals, 'item_kind', _conf('ITEM_KIND_MIN_CONFIDENCE', 0.75))
    if not kind or kind == 'press_release':
        return ''
    if kind == 'unrelated' and names_own_company(release.company, release.title or ''):
        return ''
    return kind


IDENTITY_LABELS = {
    'share_consolidation': 'share consolidation',
    'name_or_symbol_change': 'name or symbol change',
    'taken_over': 'taken over or merged',
    'listing_change': 'halt, cease trade, delisting or exchange move',
}


def identity_events(signals: Optional[dict]) -> list:
    """The identity questions answered yes at JEV['IDENTITY_MIN'] (0.85)."""
    cut = _conf('IDENTITY_MIN', 0.85)
    return [name for name in IDENTITY_QUESTIONS
            if (probability_of(signals, name) or 0.0) >= cut]


def mail_lines(days: int = 7) -> list:
    """The Monday quality mail's Jev section: releases stored in the period
    that Jev reads as an identity event (a record may need a change: a
    consolidation to enter, a former name, a ticker, a deactivation) or as
    not a press release (for the "Not a release" action), with their ids."""
    from datetime import timedelta
    from django.utils import timezone
    from core.models import NewsRelease
    since = timezone.now() - timedelta(days=days)
    rows = list(NewsRelease.objects.filter(created_at__gte=since, jev_signals__isnull=False)
                .select_related('company').defer('search_vector').order_by('release_date', 'id'))
    shown = set(NewsRelease.objects.filter(id__in=[r.id for r in rows]).filter(NewsRelease.shown_q())
                .values_list('id', flat=True))
    events, kinds = [], []
    for r in rows:
        found = identity_events(r.jev_signals)
        if found:
            events.append(f"  R{r.id} {r.release_date} {r.company.name[:28]}: "
                          f"{', '.join(IDENTITY_LABELS[e] for e in found)} | {(r.title or '')[:90]}")
        if r.id in shown:
            kind = not_a_release_kind(r)
            if kind:
                kinds.append(f"  R{r.id} {r.release_date} {r.company.name[:28]}: "
                             f"{kind.replace('_', ' ')} | {(r.title or '')[:90]}")
    lines = ['', f"Jev on the {len(rows)} releases stored in the period (core/release_signals.py):"]
    lines.append(f"  Identity events ({len(events)}): enter a consolidation, a former name, a ticker or a "
                 "deactivation where the record lacks it" + (':' if events else '.'))
    lines += events[:40]
    lines.append(f"  Read as not a press release and still shown ({len(kinds)}): the Django release "
                 "list's 'Jev: not a press release' filter" + (':' if kinds else '.'))
    lines += kinds[:40]
    return lines

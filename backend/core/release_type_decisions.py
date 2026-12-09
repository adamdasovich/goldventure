"""
Release-type classification of newly stored press releases, decided by Jev
with the keyword classifier (core/news_classification.py) as the fallback.

Why: the keyword classifier left 'other' as the largest bucket (710 of 1,819
releases in the 90 days to 2026-09-28), typed 92 of the 736 reviewer-confirmed
financings as something else, and could not tell a drill result from a drill
plan. On the survey probe (60 stored headlines, title only) Jev typed 55 of 56
unambiguous rows correctly against 29 for the keywords, and its only wrong
answer and the two genuinely ambiguous rows were its three lowest-confidence
answers.

One request per newly created release asks five questions over the same
headline state: the three financing questions of core/financing_decisions.py
and the two below. The scrape loops hand the financing part to
_maybe_flag_financing, so a release inside the flag window costs one call, not
two, and one outside it is still classified (just never flagged).

What stays in code (``decide()``):

    crawler supplied a valid type          the crawler's type (the scrape's
                                           doc_type override, unchanged)
    Choice confidence >= MIN_CONFIDENCE    Jev's type
    otherwise, or Jev unavailable          the keyword classifier's type

    is_material = type in MATERIAL_RELEASE_TYPES, and for drill_results,
                  resource_update and study_results also
                  reports_result >= REPORTS_RESULT_THRESHOLD
                  (Jev unavailable: the type alone, exactly as before)

Both thresholds live in settings.JEV; ``manage.py jev_release_type_replay``
measures them on stored releases without writing anything. Calibration,
2026-09-28, 281 stored headlines hand-labelled before any call (249 with an
unambiguous type), title only, these exact questions:
    type, Jev alone        244/249   keywords 175/249   stored column 115/249
    type, gated at 0.75    247/249   (0.60: 245, 0.70: 246, 0.80: 247, 0.90: 243)
    80 random releases of the last 90 days: Jev 71/72, keywords 55/72
    reports_result on the 105 labelled drill/resource/study rows:
                           104/105 at 0.50, 100/105 at 0.60
    is_material (reports_result 0.50) 245/248, keywords' type-only rule 230/248
Jev's five wrong answers sat at 0.49, 0.51, 0.57, 0.68 and 0.73, so at 0.75
every type it decided was right (242/242); 7 of the 80 random releases fell
back to the keywords (5 at 0.70). The 0.73 one is arguable: "Kuya Silver
Advances Resource Definition ... with Multiple Shallow Intercepts",
resource_update against a drill_results label.

Taxonomy (it lives only in the rubric text below). The owner accepted these
defaults on 2026-09-29: program starts, plans and commencements keep the
program's type with a low reports_result, so they are not material;
production and quarterly operating results are corporate; year-in-review
recaps are corporate; a headline with several events is typed by the event it
leads with. The owner also ruled on four boundaries the same day:
    a technical report announced as FILED reports a result, so it is material
    government loans, funding term sheets and co-investment in the company's
        project are financing; non-repayable grants stay corporate
    ASX director's-interest notices (Appendix 3Y and the like) are corporate
    staking or registering claims is corporate; buying or optioning ground
        from another party is acquisition

Re-calibration with those rulings, 2026-09-29, read-only on production, same
model (typesafe/jev-1.13-20260917). Re-running the deployed wording on 11 rows
matched the 2026-09-28 answers within 0.05, so those answers are the "before":
    69 ruling targets, labelled first    gated type 51 -> 66, is_material 50 -> 69
        (counts are rows right)          filings' is_material 6 -> 17 of 17;
        director notices typed corporate 1 -> 9 of 9; staking typed corporate
        3 -> 10 of 11; government financing 12 -> 13 of 13
    228 of the 281 labelled rows (208 unambiguous)
                                         gated type 204 -> 204, is_material 205 -> 205
    random stratum (73 unambiguous)      gated 72 -> 72, is_material 72 -> 72,
                                         below the gate 4 -> 2
    labelled plans' reports_result       max 0.24 -> 0.35, none at 0.50
Two rows changed for the worse, neither in materiality. Kuya's arguable
"Advances Resource Definition" (above) rose from 0.73 to 0.77 and is now
decided resource_update. "Spanish Mountain Gold Receives Study Funding from BC
Hydro" fell from corporate 0.89 to 0.55 and takes the keyword type 'other'.
The gate sweep still peaks at 0.75 (0.70: 203, 0.75: 204, 0.80: 203), so both
thresholds are unchanged.
"""
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

from django.conf import settings

from core import jev
from core import financing_decisions
from core import release_signals
from core.news_classification import MATERIAL_RELEASE_TYPES, VALID_RELEASE_TYPES

logger = logging.getLogger(__name__)

# Result types: material only when the headline reports the outcome. 71-84 of
# the ~555 drill_results in the 90 days to 2026-09-28 were commencements or
# plans, and every one counted as "hard news" on the public signal page.
RESULT_RELEASE_TYPES = frozenset({'drill_results', 'resource_update', 'study_results'})

# Rubric per NewsRelease.RELEASE_TYPES key. Jev reads these literally, so every
# boundary the owner has ruled on is written into the option it belongs to.
# Warrant exercises and tranche closings are named as financings on purpose:
# the 2026-09-23 financing replay with them excluded scored all 24 reviewer-
# confirmed warrant exercises below 0.15.
#
# The 2026-09-29 rulings are written as explicit exclusions where two options
# meet. The deployed text said "government grants and other non-dilutive
# funding" under corporate, which pulled Generation Mining's Ontario funding
# term sheet there at 0.87; 8 of 9 director notices sat at 0.35-0.65 and fell
# back to the keywords' management; staked ground went to acquisition at up to
# 0.98.
# A technical-report filing stays with study_results alone: the first draft
# also offered it to resource_update, and an unspecified "Files Technical
# Report" then split between the two at 0.48-0.71, under the gate.
RELEASE_TYPES = {
    'drill_results': (
        'Exploration in the field: drilling, assay, trench, channel, grab or soil sampling, '
        'geochemical or geophysical survey results, or new mineralization, zones or targets found; '
        'also the start, expansion, completion or plan of a drilling or field exploration program.'
    ),
    'resource_update': (
        'A new or updated mineral resource or mineral reserve estimate or statement, '
        'or the start of work on one.'
    ),
    'study_results': (
        'Results of a preliminary economic assessment (PEA), pre-feasibility, feasibility or scoping '
        'study, metallurgical or recovery test work, a mine plan, or the filing of the technical '
        'report for one; also the start of or progress on such a study.'
    ),
    'financing': (
        'The company raises money: a private placement, LIFE offering, bought deal, public or '
        'flow-through offering, loan, credit facility or debt commitment (including one from a '
        'government, a government bank or an export credit agency), convertible debenture or notes, '
        'royalty or stream sold for cash, a strategic equity investment in the company, a '
        'co-investment by a government or partner in the company\'s project, or cash received from '
        'warrant or option exercises; including any step of one (announcement, term sheet or letter '
        'of interest, upsize, pricing, tranche or final closing). A government grant is corporate, '
        'not financing.'
    ),
    'acquisition': (
        'The company buys, sells, options, spins out, earns into, joint-ventures or merges a '
        'property or a company with another party, or signs a letter of intent or definitive '
        'agreement to do so, or closes or receives approval for such a deal. Ground the company '
        'adds by staking or registering new claims itself is corporate, not acquisition.'
    ),
    'management': (
        'Appointment, resignation or departure of a director, officer, advisor or key technical '
        'staff. A notice of a director\'s shareholding (such as an ASX Change of Director\'s '
        'Interest Notice) is corporate, not management.'
    ),
    'corporate': (
        'Company administration and operations: shareholder meetings and votes, quarterly or annual '
        'financial or production results, operating, construction or mine development updates, '
        'permits and permit applications, government grants and other non-repayable government '
        'funding, staking or registering the company\'s own new mineral claims, notices of a '
        'director\'s or insider\'s shareholding (ASX Initial, Change of or Final Director\'s Interest '
        'Notice, Appendix 3Y), community and First Nations agreements, stock exchange listings and '
        'index inclusions, name changes, share consolidations, stock option or RSU grants, warrant '
        'extensions, conferences, presentations, webinars, interviews, awards, marketing, legal '
        'proceedings and arbitration, and a review or recap of a past year or quarter.'
    ),
    'other': (
        'None of these: an article that is not about a company event, a navigation or '
        'unreadable title, or anything no other option fits.'
    ),
}

RELEASE_TYPE_INSTRUCTIONS = (
    "Which kind of event is the main subject of `headline`, the title of a press release issued by "
    "`company`? When the headline announces several events, choose the one it leads with; a review "
    "or recap of a past year or quarter is corporate whatever it lists. Words that are part of "
    "`company`'s name are not events."
)

# Wording from the survey probe, which scored 52 of 52 at a 0.6 cut. The
# completion sentence is added because "Red Canyon Completes Auger Drilling"
# scored 0.93 there with no result in the title (0.21 with it). The last
# sentence because "Lion Rock Extends Tin and Tantalum Mineralization at
# Volney as Phase 2 Drill Planning Begins" scored 0.29 without it. The filing
# sentence is the owner's 2026-09-29 ruling: "Resouro files technical report
# for Tiros project" scored 0.36, and the 16 labelled filings sat at
# 0.22-0.69, so 11 of them were not material; with it all 16 score 0.94-0.98,
# while the 42 labelled plans stay at or below 0.35.
REPORTS_RESULT_INSTRUCTIONS = (
    "Does `headline` report a measured or completed outcome, such as drill, assay or sampling "
    "results, a resource estimate, study economics or test results, a filed technical report, a "
    "closed financing or cash received, a completed transaction, or production figures? Announcing "
    "that a technical report (such as an NI 43-101 report) has been filed is yes. Answer no when it "
    "announces only a plan, the start of a program, a proposed or launched financing, an "
    "application, a permit, a notice, a conference, a presentation or an appointment. Finishing a "
    "drilling or exploration program is not an outcome unless the headline gives what it found. A "
    "headline that reports an outcome and also announces a plan is yes."
)


# The Management tab's news trigger (core.tasks_management) asked a regex
# this question for fourteen review rounds; each round's title-shape rule
# flipped titles the last one had right. Jev reads the headline anyway, so
# the question rides the same call. It is asked on its own, apart from
# release_type: a headline that leads with drill results and ends with a CFO
# appointment is typed drill_results (the rubric says so) and is a
# management change too. The boundary rulings: a firm engaged for services
# (auditors, a transfer agent, a market maker, financial or IR advisers,
# consultants) is not the team; an advisory board member is.
MANAGEMENT_CHANGE_INSTRUCTIONS = (
    "Does `headline` announce that someone is joining, leaving or changing role on "
    "`company`'s own management team, board of directors, advisory board or technical team: an "
    "appointment, election, hiring, promotion, resignation, retirement, departure, death or "
    "succession? Answer yes also when it is one of several events in the headline, when "
    "the headline announces additions to, or a strengthening of, the team or board without "
    "naming the person, and when the results of an annual meeting come with a new director "
    "or officer (a named person elected or appointed, or 'a new director'). Answer no "
    "for the routine re-election of the same directors or the appointment of auditors at an "
    "annual meeting, for annual-meeting voting results that report the election of directors "
    "and name nobody new, for a firm engaged or appointed for services (auditors, accountants, a "
    "transfer agent, registrar, market maker, financial, legal, marketing or investor-relations "
    "adviser, consultants), for a person engaged as an outside consultant or adviser to a "
    "project, for stock options or shares granted to directors, for an officer speaking, "
    "presenting or travelling, for an officer's role at another organisation, and for a notice "
    "of a director's shareholding."
)


def questions():
    """The release-type questions; fresh objects each call."""
    from typesafe_sdk import Choice, Noul
    return {
        'release_type': Choice(instructions=RELEASE_TYPE_INSTRUCTIONS, criteria=dict(RELEASE_TYPES)),
        'reports_result': Noul(instructions=REPORTS_RESULT_INSTRUCTIONS),
        'management_change': Noul(instructions=MANAGEMENT_CHANGE_INSTRUCTIONS),
    }


def combined_questions():
    """Financing questions, release-type questions and the further questions of
    core/release_signals.py, for the one call per release. Jev answers each
    question on its own, so the further ones leave the six above unchanged."""
    return {**financing_decisions.questions(), **questions(), **release_signals.questions()}


@dataclass
class ReleaseAssessment:
    """Jev's answers for one release. Any part can be missing on its own."""
    model: str
    input_tokens: int
    release_type: str = ''                  # key of RELEASE_TYPES, '' if unreadable
    confidence: float = 0.0                 # peakedness of the Choice distribution
    probabilities: dict = field(default_factory=dict)
    reports_result: Optional[float] = None  # Noul, 0..1
    management_change: Optional[float] = None  # Noul, 0..1; None from an answer without the question
    financing: Optional[financing_decisions.FinancingAssessment] = None
    signals: Optional[dict] = None          # core.release_signals.parse(); None when unreadable


def _parse_release_part(response):
    try:
        choice = response.answers['release_type']
        release_type = str(choice.choice)
        if release_type not in VALID_RELEASE_TYPES:
            raise ValueError(f'unknown release type {release_type!r}')
        part = (release_type, float(choice.confidence),
                {str(k): float(v) for k, v in dict(choice.probabilities).items()},
                float(response.answers['reports_result'].noul))
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        jev.logger.warning("Jev release-type answer unreadable: %s: %s", type(exc).__name__, exc)
        return None
    # The management question is optional on its own: an answer missing or
    # unreadable leaves it None and keeps the type.
    change = None
    try:
        answer = response.answers.get('management_change') if hasattr(response.answers, 'get') else None
        if answer is not None:
            change = float(answer.noul)
    except (AttributeError, TypeError, ValueError) as exc:
        jev.logger.warning("Jev management_change answer unreadable: %s: %s", type(exc).__name__, exc)
    return part + (change,)


def assess(title: str, company_name: str = '', body: str = '') -> Optional[ReleaseAssessment]:
    """
    One call with all five questions. None when Jev is off, the breaker is
    open or the call failed; the caller then keeps the keyword type and runs
    the financing flag on keywords alone, both exactly as before.
    """
    return assess_counted(title, company_name, body)[0]


def assess_counted(title: str, company_name: str = '',
                   body: str = '') -> tuple[Optional[ReleaseAssessment], bool]:
    """
    assess() plus whether a call went to Jev at all: (assessment, called).

    A blank title, Jev disabled or an open breaker make no call, so the
    JevBudget of a scrape task must not count them; a call that failed was
    still made and still cost its time (code review 3, S6).
    """
    if not (title or '').strip() or not jev.is_enabled() or jev.breaker_open():
        return None, False
    try:
        qs = combined_questions()
    except ImportError as exc:
        jev.logger.warning("Jev unavailable: %s", exc)
        return None, False
    response = jev.ask(financing_decisions.build_state(title, body, company_name), qs,
                       purpose='release_type')
    if response is None:
        return None, True
    assessment = ReleaseAssessment(
        model=str(getattr(response, 'model', '') or ''),
        input_tokens=int(getattr(getattr(response, 'usage', None), 'input_tokens', 0) or 0),
        financing=financing_decisions.parse_response(response),
        signals=release_signals.parse(response),
    )
    part = _parse_release_part(response)
    if part is not None:
        (assessment.release_type, assessment.confidence, assessment.probabilities,
         assessment.reports_result, assessment.management_change) = part
    return assessment, True


def thresholds() -> tuple[float, float]:
    """(RELEASE_TYPE_MIN_CONFIDENCE, REPORTS_RESULT_THRESHOLD)."""
    conf = getattr(settings, 'JEV', {})
    return (
        float(conf.get('RELEASE_TYPE_MIN_CONFIDENCE', 0.75)),
        float(conf.get('REPORTS_RESULT_THRESHOLD', 0.50)),
    )


def management_change_threshold() -> float:
    """The management_change answer at or above which a release is a
    management change (core.tasks_management.is_management_news)."""
    return float(getattr(settings, 'JEV', {}).get('MANAGEMENT_CHANGE_THRESHOLD', 0.50))


class JevBudget:
    """
    Caps the Jev calls one scrape task makes for release types.

    Onboarding stores up to 48 months of history, so one task can create
    hundreds of releases; asking about each serially could run into the
    task's soft time limit when the API is slow but still answering, and the
    breaker only trips on failures. Past the cap a release keeps its keyword
    type with a blank release_type_source, and the nightly catch-up
    (jev_release_type_catchup_task) asks about it later. The daily scrape
    creates a handful of releases per company and never reaches the cap.

    Only calls that were made count: allow() checks, charge() counts. The
    first version counted every allow(), so an onboarding run with Jev off
    or its breaker open "spent" 150 calls having made none, logged so, and
    kept later releases from Jev once it answered again (code review 3, S6).
    """

    def __init__(self, max_calls: Optional[int] = None, max_seconds: Optional[float] = None):
        conf = getattr(settings, 'JEV', {})
        self.max_calls = int(max_calls if max_calls is not None
                             else conf.get('RELEASE_TYPE_MAX_CALLS_PER_TASK', 150))
        self.max_seconds = float(max_seconds if max_seconds is not None
                                 else conf.get('RELEASE_TYPE_TIME_BUDGET_S', 240))
        self.calls = 0
        self._t0 = time.monotonic()
        self.exhausted_logged = False
        self.unavailable_logged = False

    def allow(self) -> bool:
        """
        True while Jev can be asked and both the count and the clock allow.
        Counts nothing; the caller charge()s once a call was really made.
        """
        if not jev.is_enabled() or jev.breaker_open():
            if not self.unavailable_logged:
                logger.info("Release-type Jev unavailable (disabled, or its breaker is open) after "
                            "%d calls; releases keep their keyword type with a blank source", self.calls)
                self.unavailable_logged = True
            return False
        if self.calls >= self.max_calls or time.monotonic() - self._t0 >= self.max_seconds:
            if not self.exhausted_logged:
                logger.info("Release-type Jev budget spent (%d calls, %.0fs); later releases "
                            "keep their keyword type for the nightly catch-up",
                            self.calls, time.monotonic() - self._t0)
                self.exhausted_logged = True
            return False
        return True

    def charge(self) -> None:
        """Count one call that went to Jev, answered or not."""
        self.calls += 1


def derive_is_material(release_type: str, reports_result: Optional[float]) -> bool:
    """
    Material type, and for a result type a headline that reports the result.
    Without a reports_result (Jev unavailable) the type alone decides, which
    is the rule every release was stored under before this.
    """
    if release_type not in MATERIAL_RELEASE_TYPES:
        return False
    if release_type in RESULT_RELEASE_TYPES and reports_result is not None:
        return reports_result >= thresholds()[1]
    return True


@dataclass
class ReleaseTypeDecision:
    release_type: str
    is_material: bool
    source: str       # NewsRelease.release_type_source: 'jev', 'keywords' (below the gate), 'crawler', or '' (no answer)
    reason: str


def decide(assessment: Optional[ReleaseAssessment], keyword_type: str,
           crawler_type: Optional[str] = None) -> ReleaseTypeDecision:
    """The stored type and materiality for one new release."""
    rr = assessment.reports_result if assessment is not None else None
    if crawler_type in VALID_RELEASE_TYPES:
        release_type, source, reason = crawler_type, 'crawler', 'crawler supplied the type'
    elif assessment is not None and assessment.release_type:
        min_conf = thresholds()[0]
        if assessment.confidence >= min_conf:
            release_type, source = assessment.release_type, 'jev'
            reason = f'jev {assessment.release_type} at {assessment.confidence:.2f} >= {min_conf:.2f}'
        else:
            release_type, source = keyword_type, 'keywords'
            reason = (f'jev {assessment.release_type} at {assessment.confidence:.2f} < {min_conf:.2f}, '
                      f'keywords {keyword_type}')
    else:
        # Blank, not 'keywords': no model has seen this row, so it must stay
        # eligible for jev_release_type_backfill and the nightly catch-up,
        # which select release_type_source=''. 'keywords' is reserved for a
        # row Jev answered below the gate (code review, 2026-09-29).
        release_type, source = keyword_type, ''
        reason = 'jev unavailable'
    if release_type not in VALID_RELEASE_TYPES:
        release_type = 'other'
    return ReleaseTypeDecision(release_type, derive_is_material(release_type, rr), source, reason)


def release_fields(assessment: Optional[ReleaseAssessment], decision: ReleaseTypeDecision) -> dict:
    """NewsRelease column values for one decision, provenance included."""
    fields = {
        'release_type': decision.release_type,
        'is_material': decision.is_material,
        'release_type_source': decision.source,
    }
    if assessment is not None and assessment.release_type:
        fields.update({
            'jev_release_type': assessment.release_type,
            'jev_release_type_confidence': round(assessment.confidence, 4),
            'jev_reports_result': (round(assessment.reports_result, 4)
                                   if assessment.reports_result is not None else None),
            'jev_management_change': (round(assessment.management_change, 4)
                                      if assessment.management_change is not None else None),
            'jev_model': assessment.model[:60],
        })
    if assessment is not None and assessment.signals:
        fields['jev_signals'] = assessment.signals
    return fields


def classify_created_release(release, company_name: str, keyword_type: str,
                             crawler_type: Optional[str] = None,
                             ask_jev: bool = True,
                             budget: Optional[JevBudget] = None) -> Optional[ReleaseAssessment]:
    """
    Ask Jev about a release the scrape has just created, write the decided
    type, materiality and provenance onto the row, and return the assessment
    so its financing part can go to _maybe_flag_financing. Only ever called
    with created=True: the ~1,800 releases the daily scrape re-sees are never
    re-asked, and a stored decision is never overwritten by a later scrape.

    ask_jev=False (the task's JevBudget is spent) stores the keyword decision
    with a blank source, exactly as when Jev is unavailable. `budget` is
    charged one call only when one went to Jev.
    """
    assessment, called = assess_counted(release.title, company_name) if ask_jev else (None, False)
    if called and budget is not None:
        budget.charge()
    decision = decide(assessment, keyword_type, crawler_type)
    changed = []
    for name, value in release_fields(assessment, decision).items():
        if getattr(release, name) != value:
            setattr(release, name, value)
            changed.append(name)
    if changed:
        release.save(update_fields=changed)
    if decision.source == 'jev' and decision.release_type != keyword_type:
        logger.info("Release %s typed %s over keywords' %s (%s): %s", release.pk,
                        decision.release_type, keyword_type, decision.reason, (release.title or '')[:80])
    return assessment

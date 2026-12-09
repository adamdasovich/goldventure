"""
Financing detection for news releases, decided by Jev with the keyword list
as a second signal.

Before 2026-09-23 a release was flagged for review when its title contained
one of eleven substrings ('warrant', 'offering', 'subscription', ...), with no
word boundaries. Of the 946 flags reviewed by then, 557 were dismissed as false
positives, and titles such as "Closes First Tranche" or "Completes $3M
Placement" were never flagged at all because no listed keyword appears in them.

Now every new release inside the flag window is put to Jev (a title-only call
is ~150 tokens, a fraction of a hundredth of a cent) and the flag decision in
``decide()`` combines the probability with the keyword hit:

    p >= FINANCING_FLAG_THRESHOLD          flag, keywords or not
    keyword hit and p >= SUPPRESS          flag (Jev unsure, the keyword stands)
    keyword hit and p <  SUPPRESS          log only, no flag, no email
    Jev unavailable                        keyword path exactly as before

Both thresholds live in settings.JEV so they can be tuned from the replay
command (``manage.py jev_financing_replay``) without a code change.

Since roadmap c01 the scrape tasks ask these three questions in the same
request as the release type (core/release_type_decisions.py) for every new
release, and hand the parsed answers (``parse_response``) to the flagger;
``assess()`` remains the financing-only call for everything else.
"""
from dataclasses import dataclass
from typing import Optional

from django.conf import settings

from core import jev

# Body text is optional (the daily scrape only has the title at flag time) and
# capped so the state stays well inside the 32k-token limit.
MAX_BODY_CHARS = 8000

# private_placement names LIFE and a bare "financing", and debt is money
# borrowed (2026-12-08): the old wording read LIFE offerings as debt or a
# royalty (Graycliff, ONGold, Tectonic, New Age) and "Closes $5.3M Financing"
# as none. Replayed over the 1,959 flags linked to a recorded round, title
# only (c:/tmp/decisions/jev_audit_2026_12_08/fin_type_replay.py): equity
# rounds typed equity 1,778 -> 1,825, as debt 14 -> 6, as none 61 -> 23; debt
# typed debt 37 -> 36; royalties 9/9 and warrant exercises 52/52 both ways.
FINANCING_TYPES = {
    'private_placement': ('A brokered or non-brokered private placement of shares, units or subscription receipts, '
                          'including an offering under the listed issuer financing exemption (a LIFE offering) and '
                          'a share or unit "financing" the headline does not otherwise describe.'),
    'bought_deal': 'An underwritten bought deal or overnight marketed offering.',
    'public_offering': 'A prospectus offering, shelf offering, registered direct offering or at-the-market program.',
    'flow_through': 'A flow-through or charity flow-through share financing.',
    'debt': ('Money the company borrows and must repay: a loan, credit facility, convertible debenture, note or '
             'bridge loan. A share, unit or LIFE offering is not debt, whatever it is called.'),
    'royalty_or_stream': 'Sale of a royalty or metal stream, or a streaming or prepayment deal, in exchange for cash.',
    'strategic_investment': 'An equity investment in the company by another mining company or a strategic partner.',
    'warrant_exercise': 'Cash received from the exercise of warrants or options, including a warrant exercise incentive program.',
    'none': 'No financing is announced, or the financing is of a kind not listed.',
}

# Warrant exercises count: the review queue confirmed every one of them as a
# financing (they bring cash into the treasury and get a Financing record).
# The 2026-09-23 replay with them excluded scored all 24 of them below 0.15.
# LIFE is named because a bare "MILITARY METALS ANNOUNCES LIFE OFFERING"
# scored 0.58, under the 0.60 flag line, and Claude read Banyan's LIFE
# offering as "life-of-mine". The 2026-09-28 replay (1,371 reviewed flags,
# title only) with it named: at 0.60, financings missed 2 -> 1, recall 100%
# both ways, precision 83% -> 82% (one more true non-financing over the line);
# "Extends Mine Life" and "Life of Mine Plan" stay at 0.01-0.03.
IS_FINANCING_INSTRUCTIONS = (
    "Does `headline` (together with `body` when present) announce that `company` is receiving capital? "
    "Receiving capital means a private placement, bought deal, public or unit offering, an offering under "
    "the listed issuer financing exemption (a LIFE offering), flow-through "
    "share financing, convertible debenture, loan, bridge or credit facility, sale of a royalty or "
    "stream for cash, a strategic equity investment by another company, or cash proceeds received "
    "from the exercise of warrants or options. Announcing, upsizing, pricing, amending, extending or "
    "closing such a financing, or closing a tranche of one, all count as yes. "
    "The following are NOT receiving capital: warrant expiry, repricing or extension with no proceeds, "
    "stock option grants, dividends, share consolidations, drilling or assay results, resource or "
    "reserve estimates, technical reports, property acquisitions paid in shares, management or "
    "director appointments, listing or quotation approvals, and annual or quarterly financial results."
)

FINANCING_TYPE_INSTRUCTIONS = (
    "Which kind of financing does `headline` (together with `body` when present) announce? "
    "Choose `none` when no financing is announced."
)

# Of the 557 flags dismissed by 2026-09-23, 352 had a confirmed financing for
# the same company within 120 days: upsizes, tranche closings, final closings,
# extensions and finder's-fee disclosures on a round already in the database.
# The stage lets the reviewer (and later the code) tell a new round from an
# update on one; the Financing table says whether that round is on file.
FINANCING_STAGES = {
    'new': 'The first announcement of a financing: the company announces, launches, arranges or proposes it.',
    'update': 'A later step of a financing announced earlier: upsizing, repricing, amending, extending, '
              'pricing, closing a tranche, final closing, receipt of proceeds, or finder\'s fee disclosure.',
    'none': 'No financing is involved.',
}

FINANCING_STAGE_INSTRUCTIONS = (
    "Is `headline` (together with `body` when present) the first announcement of a financing, or a "
    "later update on a financing that was announced earlier? Choose `none` when no financing is involved."
)


def questions():
    """Fresh question objects each call; the SDK types are cheap to build."""
    from typesafe_sdk import Choice, Noul
    return {
        'is_financing': Noul(instructions=IS_FINANCING_INSTRUCTIONS),
        'financing_type': Choice(instructions=FINANCING_TYPE_INSTRUCTIONS, criteria=dict(FINANCING_TYPES)),
        'stage': Choice(instructions=FINANCING_STAGE_INSTRUCTIONS, criteria=dict(FINANCING_STAGES)),
    }


def build_state(title: str, body: str = '', company_name: str = '') -> dict:
    state = {'company': (company_name or '').strip() or 'the company', 'headline': (title or '').strip()}
    body = (body or '').strip()
    if body:
        state['body'] = body[:MAX_BODY_CHARS]
    return state


@dataclass
class FinancingAssessment:
    probability: float          # is_financing Noul, 0..1
    financing_type: str         # key of FINANCING_TYPES
    type_confidence: float      # peakedness of the Choice distribution, 0..1
    model: str                  # versioned model id the API reported
    input_tokens: int
    stage: str = 'none'         # key of FINANCING_STAGES
    stage_confidence: float = 0.0


def assess(title: str, body: str = '', company_name: str = '') -> Optional[FinancingAssessment]:
    """Ask Jev about one release. None when Jev is off or the call failed."""
    if not (title or '').strip() or not jev.is_enabled() or jev.breaker_open():
        return None
    try:
        qs = questions()
    except ImportError as exc:
        # Key set but the SDK is not installed: behave as disabled, not as a
        # crash inside a scrape task.
        jev.logger.warning("Jev unavailable: %s", exc)
        return None
    response = jev.ask(build_state(title, body, company_name), qs, purpose='financing')
    if response is None:
        return None
    return parse_response(response)


def parse_response(response) -> Optional[FinancingAssessment]:
    """
    The financing answers out of a response that asked questions(). Shared
    with core/release_type_decisions.py, whose one call per new release asks
    these three questions alongside the release type.
    """
    try:
        noul = response.answers['is_financing']
        choice = response.answers['financing_type']
        stage = response.answers['stage']
        return FinancingAssessment(
            probability=float(noul.noul),
            financing_type=str(choice.choice),
            type_confidence=float(choice.confidence),
            model=str(response.model),
            input_tokens=int(getattr(response.usage, 'input_tokens', 0) or 0),
            stage=str(stage.choice),
            stage_confidence=float(stage.confidence),
        )
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        jev.logger.warning("Jev financing answer unreadable: %s: %s", type(exc).__name__, exc)
        return None


def thresholds() -> tuple[float, float]:
    conf = getattr(settings, 'JEV', {})
    return (
        float(conf.get('FINANCING_FLAG_THRESHOLD', 0.60)),
        float(conf.get('FINANCING_SUPPRESS_THRESHOLD', 0.20)),
    )


def decide(assessment: Optional[FinancingAssessment], keywords: list) -> tuple[bool, str, str]:
    """
    (should_flag, detection_source, reason).

    detection_source is what NewsReleaseFlag.detection_source stores:
    'keywords' (Jev absent or unsure), 'jev' (no keyword hit), 'both'.
    """
    has_keywords = bool(keywords)
    if assessment is None:
        return (has_keywords, 'keywords', 'jev unavailable' if has_keywords else 'no keywords')

    flag_at, suppress_below = thresholds()
    p = assessment.probability
    if p >= flag_at:
        return (True, 'both' if has_keywords else 'jev', f'p={p:.2f} >= {flag_at:.2f}')
    if has_keywords:
        if p >= suppress_below:
            return (True, 'keywords', f'keyword hit, p={p:.2f} unsure')
        return (False, 'keywords', f'keyword hit suppressed, p={p:.2f} < {suppress_below:.2f}')
    return (False, 'jev', f'p={p:.2f}')


def flag_defaults(assessment: Optional[FinancingAssessment], keywords: list, source: str) -> dict:
    """Defaults dict for NewsReleaseFlag.objects.get_or_create."""
    defaults = {
        'detected_keywords': list(keywords),
        'status': 'pending',
        'detection_source': source,
    }
    if assessment is not None:
        defaults.update({
            'jev_probability': round(assessment.probability, 4),
            'jev_financing_type': assessment.financing_type,
            'jev_stage': assessment.stage,
            'jev_model': assessment.model[:60],
        })
    return defaults


def recent_financings(company, release_date, days: int = 120):
    """
    The company's Financings announced within `days` before the release (or
    up to 14 days after, for closings recorded ahead of the scrape), newest
    first. Empty when the release has no date.
    """
    from datetime import timedelta
    from core.models import Financing
    if not release_date:
        return Financing.objects.none()
    return (Financing.objects
            .filter(company=company, is_deleted=False,
                    announced_date__range=(release_date - timedelta(days=days), release_date + timedelta(days=14)))
            .order_by('-announced_date', '-id'))


def recent_financing(company, release_date, days: int = 120):
    """
    The round an 'update' stage is an update on, when only one fits the
    window. None when there is none, and None when there are several: the
    date cannot choose between them. Picking the most recent was the right
    round 22 times in 47 (2026-09-28 survey; 70 of 276 companies had two
    rounds in the window).
    """
    rounds = list(recent_financings(company, release_date, days)[:2])
    return rounds[0] if len(rounds) == 1 else None

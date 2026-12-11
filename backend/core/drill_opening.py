"""
A second question to Jev for drill-typed releases: does the release report new
results of the company's own drilling, read from the headline AND the opening
of its stored text (2026-12-11, the jev line of the 12-11 part 3 review).

The drill rows and the card's intervals pass only a release Jev reads as
reporting an outcome (`drill_results.results_gate`, `jev_reports_result` at
the materiality threshold, 0.50). That question reads the headline alone, and
a results release whose headline gives no interval ("Continues to Expand",
"Extends", "Provides Exploration Update") scores as its rubric says: counted
that day, of the drill window's 3,023 drill-typed releases under 0.50, 478
state intervals of their own and name no plan in the headline (Emperor
R21257, Banyan R19746, Dryden R22376, New Found R17677 among them). With a
headline interval only 4 of 2,205 scored under 0.50.

Replayed read-only before shipping (`jev_opening_replay.py`, US$0.03): of the
478, 116 at 0.50 or more, read one by one as results, the reviews and plans
among them quoting earlier holes, which the rows' own `stated_before` drops;
of 160 drill-typed releases whose headline names a plan, a start or a
completion, 3 at 0.50 or more, and each opening reports new holes (Volta's
"Completes Inaugural Drill Program", 0.95% TREO over 438.9 m). Then asked for
every due release (3,412, `jev_opening_all.py`), the rows replayed against
those scores and every changed row read before the scores were written.

`is_material` and `jev_reports_result` are untouched: this is the drill gate's
second opinion, asked once a release has a stored text, and only where the
headline question said no. Stored on `NewsRelease.jev_drill_opening`.
"""
import logging
from typing import Optional

from django.db.models import Q

logger = logging.getLogger(__name__)

# The headline, the dateline paragraph and usually the highlights.
OPENING_CHARS = 1500
INSTRUCTIONS = (
    "Does this press release by `company` report new results of its own drilling: assays, intercepts or "
    "grades over widths from holes whose results it has just received? Read `headline` and `opening`, the "
    "start of the release's text. Answer yes when the opening gives such results even if the headline does "
    "not, for example 'Continues to Expand', 'Extends' or 'Provides Exploration Update' followed by new "
    "intercepts. Answer no when it announces only a plan, the start, approval, resumption, completion or "
    "funding of a program, a drill contract, targets from geophysics, mapping or surface sampling, or when "
    "the only results are ones reported in an earlier release, historical results quoted for context, or "
    "another company's."
)


def opening(text: str) -> str:
    return (text or '').strip()[:OPENING_CHARS]


def questions():
    from typesafe_sdk import Noul
    return {'drill_results_now': Noul(instructions=INSTRUCTIONS)}


def ask(release) -> Optional[float]:
    """Jev's answer for one release, or None (Jev off, breaker open, no text,
    a failed or unreadable call). Never raises."""
    from . import jev
    text = opening(release.full_text)
    headline = (release.title or '').strip()
    if not text or not headline or not jev.is_enabled() or jev.breaker_open():
        return None
    try:
        qs = questions()
    except ImportError as exc:
        logger.warning("[DRILL-OPENING] Jev unavailable: %s", exc)
        return None
    state = {'company': jev.company_label(release.company), 'headline': headline, 'opening': text}
    response = jev.ask(state, qs, purpose='drill_opening')
    if response is None:
        return None
    try:
        return float(response.answers['drill_results_now'].noul)
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        logger.warning("[DRILL-OPENING] answer unreadable for R%s: %s: %s", release.pk, type(exc).__name__, exc)
        return None


def due_q() -> Q:
    """Drill-typed releases the headline question scored under the threshold,
    with a stored text, not yet asked."""
    from .drill_results import reports_result_threshold
    return (Q(jev_release_type='drill_results', jev_reports_result__lt=reports_result_threshold(),
              jev_drill_opening__isnull=True) & ~Q(full_text=''))


def catch_up(limit: int = 300, apply: bool = True) -> dict:
    """Ask the due releases, newest first, at most `limit`; write each answer
    unless `apply` is False. Stops when Jev's breaker opens."""
    from . import jev
    from .models import NewsRelease
    if not jev.is_enabled():
        return {'skipped': 'jev disabled'}
    rows = list(NewsRelease.objects.filter(due_q()).select_related('company')
                .order_by('-release_date', '-id')[:limit])
    asked = answered = passed = 0
    for r in rows:
        if jev.breaker_open():
            break
        score = ask(r)
        asked += 1
        if score is None:
            continue
        answered += 1
        passed += int(score >= 0.5)
        if apply:
            NewsRelease.objects.filter(pk=r.pk, jev_drill_opening__isnull=True).update(
                jev_drill_opening=round(score, 4))
    return {'due_seen': len(rows), 'asked': asked, 'answered': answered, 'at_half_or_more': passed}

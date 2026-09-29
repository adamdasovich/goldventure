"""
Technical-report pick for the report hunter, decided by Jev over the ranked
shortlist when the regex gates in mcp_servers/report_hunter.py block every
candidate.

The regex route is precise (37 of 37 auto-queues on record were genuine) and
stays first and unchanged. Its recall is the problem: a report whose file does
not repeat the project name or the study type waits for a person, and 151 of
the first 153 report-flag dismissals were one bulk clear on 2026-09-11 that
took real filings with it. On 55 hand-labelled flags (2026-09-28 survey) one
Jev Choice over the shortlist, accepted at confidence 0.7 and then put through
the code gates below, queued 27 correct reports and no wrong one: the 8 the
regex already takes and 19 of the 28 it blocked (São Jorge PEA, El Domo FS,
Auld Creek PEA, Hammerdown PEA and five more still missing from the corpus).
The production replay of this module the same day (jev_report_pick_replay,
97 blocked shortlists, every gate below in place) would queue 16 flags, 8
documents not yet on file; the 9 of them with a hand label were all the right
report. Of the 38 labelled flags asked, the 6 where it picked a wrong document
fell to the threshold (4, at 0.19-0.64) or the vintage gate (Outcrop 0.85,
Northisle 0.70), and it agreed with all 22 regex picks it was shown. Right
answers still split between two copies of one report (Pan Global, Blackrock)
or two reports one release files (Canada Nickel), which costs recall, never
precision; so does the filed-release gate, which also refuses Midnight Sun's
correct Kazhiba report ('26.01.20-MMA-43-101-...', a date form not read).

Jev decides only what a reader decides at a glance: which link is the report
the headline announces, for that project and of that kind. What it is
documented weak at stays in code, hard, whatever the confidence:

    confirmed size >= MIN_AUTO_QUEUE_SIZE_MB   announcement PDFs named after the
                                               report (0.2-1.9MB) read as reports
    vintage_blocked (score_candidate)          Jev cannot compare dates; its
                                               likely error is the project's
                                               older report (Outcrop's 2023
                                               Santa Ana MRE at 0.92)
    not-filed releases: announcement link or   the report is usually not posted
      a stated year >= the release year        yet on results day
    filed releases: announcement link or a     on filing day the site may hold
      date inside VINTAGE_SLACK_DAYS           only the previous undated report
                                               (b39, closed for the regex route
                                               in d18da10)
    reads as news/presentation/financials      never the report, whatever it scores
    a URL a reviewer cancelled                 never auto-queued again
    another candidate held for its size        the regex walk left it to a person
    an existing job another flag holds         closing on it spends no GPU, so
      (job_conflict, in the hunt)              nothing downstream would notice

Jev unavailable, the step switched off (JEV['REPORT_PICK_ENABLED']), 'none',
low confidence or any gate failure: the flag stays exactly as the regex route
left it ('found', for a person).

A pick that clears every gate is not queued either while
JEV['REPORT_PICK_REQUIRE_APPROVAL'] is on (the default since 2026-09-29): it
is recorded on the flag as 'awaiting_approval' and queued only when a
superuser approves it (core/report_queue.py).
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Dict, List, Optional
from urllib.parse import unquote, urlparse

from django.conf import settings

from core import jev

# rank_candidates keeps five. Rubric text per option is bounded so a pathological
# link text cannot push the state toward the 32k-token limit; the probe's
# calls ran 926-2,854 input tokens.
MAX_OPTIONS = 5
LINK_TEXT_CHARS = 300
URL_CHARS = 300

# The Cisco announcement PDF (Q2 Metals #104, 4.64MB, linked from the
# release) came back at 0.47 and passes the size gate; the ranking of the
# survey put the floor at 0.5 whatever the setting says.
CONFIDENCE_FLOOR = 0.5

REPORT_TYPE_WORDS = {
    'pea': 'preliminary economic assessment (PEA)',
    'pfs': 'pre-feasibility study (PFS)',
    'dfs': 'feasibility study (FS or DFS)',
    'mre': 'mineral resource estimate (MRE)',
    'ni43101': 'NI 43-101 technical report',
}

# Wording from the 2026-09-28 probe (45/55 raw, right answers median ~0.95).
# The exclusions are the documents that actually sat in these shortlists:
# announcement PDFs named after their report (2026-Carangas-Updated-PEA-
# FILED.pdf), decks, Honey Badger's "Download FS (PDF)" financial statements,
# another project's report (Heliostar's La Colorada against Goldstrike), and a
# resource report against a PEA headline (DLP's 2025 Aurora MRE). The last
# sentence is Tudor's "Launches PEA": a study not yet written has no report.
PICK_INSTRUCTIONS = (
    "Which candidate document is the full technical report that `headline` announces or files, for the same "
    "project? A full technical report is an NI 43-101, S-K 1300 or JORC technical report, including a "
    "preliminary economic assessment (PEA), pre-feasibility study (PFS), feasibility study, or mineral resource "
    "estimate report. The following are NOT it: a news release or press release, including a PDF of the "
    "announcement itself even when its filename names the report; a presentation, fact sheet, map, "
    "cross-section or drill table; financial statements (often abbreviated FS), MD&A, offering document, "
    "ESTMA or annual report; a technical report on a different project or property; and a report of a "
    "different kind than the one the headline announces, such as a resource estimate report when the "
    "headline announces a PEA. If the headline only says a study was commissioned, launched, extended, is "
    "under way or is due later, the report does not exist yet: choose `none`. Choose `none` when no "
    "candidate is it."
)

NONE_CRITERION = ('None of the candidates is the full technical report the headline announces or files '
                  'for that project.')


def is_enabled() -> bool:
    """The report-pick step is on: Jev configured, and not switched off here."""
    return bool(getattr(settings, 'JEV', {}).get('REPORT_PICK_ENABLED', True)) and jev.is_enabled()


def min_confidence() -> float:
    conf = getattr(settings, 'JEV', {})
    return max(CONFIDENCE_FLOOR, float(conf.get('REPORT_PICK_MIN_CONFIDENCE', 0.70)))


def approval_required() -> bool:
    """
    A pick that clears every gate waits for a superuser instead of being
    queued (JEV['REPORT_PICK_REQUIRE_APPROVAL'], on unless switched off).
    An auto-queued job runs within minutes of the 04:00 hunt, so the morning
    digest came too late to stop a wrong one (owner decision, 2026-09-29).
    """
    return bool(getattr(settings, 'JEV', {}).get('REPORT_PICK_REQUIRE_APPROVAL', True))


def _from_announcement(candidate: Dict, news_url: str) -> bool:
    from mcp_servers.report_hunter import normalize_url
    return bool(candidate.get('source_page') and news_url
                and normalize_url(candidate['source_page']) == normalize_url(news_url))


def _dated_in_window(candidate: Dict, target) -> bool:
    """The link states a date no more than VINTAGE_SLACK_DAYS before the release."""
    from mcp_servers.report_hunter import VINTAGE_SLACK_DAYS
    newest = candidate.get('newest_date') or ''
    if not newest or not target.release_date:
        return False
    try:
        stated = date.fromisoformat(newest[:10])
    except ValueError:
        return False
    return stated >= target.release_date - timedelta(days=VINTAGE_SLACK_DAYS)


def describe_candidate(candidate: Dict, news_url: str) -> Dict:
    """What Jev sees of one candidate: the hunter's stored fields, nothing fetched."""
    url = candidate.get('url', '') or ''
    size = candidate.get('size_mb')
    return {
        'link_text': (candidate.get('text') or '')[:LINK_TEXT_CHARS] or '(no link text)',
        'file': unquote(urlparse(url).path.rsplit('/', 1)[-1])[:LINK_TEXT_CHARS],
        'url': unquote(url)[:URL_CHARS],
        'found_on': ('the announcement page itself' if _from_announcement(candidate, news_url)
                     else 'a page on the company website'),
        # A 0.0 is a server that answered Content-Length: 0, i.e. unknown.
        'size': f'{size:.1f} MB' if size else 'unknown',
    }


def _options(candidates: List[Dict]) -> List[Dict]:
    return list(candidates[:MAX_OPTIONS])


def build_state(target, candidates: List[Dict]) -> Dict:
    """State for one flag: the release, what the flag names, and the shortlist."""
    return {
        'company': (target.company_name or '').strip() or 'the company',
        'headline': (target.title or '').strip()[:400],
        'release_date': str(target.release_date) if target.release_date else 'unknown',
        'project': target.project or 'not identified',
        'report_type': REPORT_TYPE_WORDS.get(target.report_type, 'not identified'),
        'candidates': {f'c{i}': describe_candidate(c, target.news_url)
                       for i, c in enumerate(_options(candidates), 1)},
    }


def questions(state: Dict):
    """One Choice, c1..cN plus none. Fresh objects each call."""
    from typesafe_sdk import Choice
    criteria = {
        key: (f"Link text: {d['link_text']}; file: {d['file']}; found on {d['found_on']}; "
              f"size {d['size']}.")
        for key, d in state['candidates'].items()
    }
    criteria['none'] = NONE_CRITERION
    return {'pick': Choice(instructions=PICK_INSTRUCTIONS, criteria=criteria)}


@dataclass
class ReportPick:
    choice: str                 # 'c1'..'c5' or 'none'
    confidence: float           # the Choice's own confidence, 0..1
    probabilities: Dict[str, float]
    model: str
    input_tokens: int
    options: int                # how many candidates were offered

    @property
    def index(self) -> Optional[int]:
        """0-based position in the shortlist, None for 'none'."""
        if self.choice.startswith('c') and self.choice[1:].isdigit():
            i = int(self.choice[1:]) - 1
            return i if 0 <= i < self.options else None
        return None


def assess(target, candidates: List[Dict]) -> Optional[ReportPick]:
    """Ask Jev which candidate is the report. None when Jev is off, open or failed."""
    if not candidates or not is_enabled() or jev.breaker_open():
        return None
    state = build_state(target, candidates)
    try:
        qs = questions(state)
    except ImportError as exc:
        # Key set but the SDK is not installed: behave as disabled, not as a
        # crash inside the nightly hunt.
        jev.logger.warning("Jev unavailable: %s", exc)
        return None
    response = jev.ask(state, qs, purpose='report-pick')
    if response is None:
        return None
    try:
        answer = response.answers['pick']
        return ReportPick(
            choice=str(answer.choice),
            confidence=float(answer.confidence),
            probabilities={str(k): round(float(v), 4) for k, v in dict(answer.probabilities).items()},
            model=str(response.model),
            input_tokens=int(getattr(response.usage, 'input_tokens', 0) or 0),
            options=len(state['candidates']),
        )
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        jev.logger.warning("Jev report-pick answer unreadable: %s: %s", type(exc).__name__, exc)
        return None


def gate_failures(candidate: Dict, target, rejected_urls=()) -> List[str]:
    """
    Why a Jev-picked candidate may not be queued, size aside; empty = passes.

    Reads the flags score_candidate already set, so the pick is held to the
    same document gates as a regex pick minus the project and type patterns,
    which are the part Jev replaces.
    """
    from mcp_servers.report_hunter import CATEGORY_FILED, canonical_document_url

    failures = []
    if canonical_document_url(candidate.get('url', '')) in set(rejected_urls or ()):
        failures.append('a reviewer cancelled this URL before')
    if candidate.get('is_negative'):
        failures.append('reads as a news release, presentation or financial document')
    if candidate.get('vintage_blocked'):
        newest = candidate.get('newest_date') or ''
        failures.append(f'dated {newest[:7]}, older than a report for this release' if newest
                        else 'undated, and the release does not file a report')
    elif target.category == CATEGORY_FILED:
        # vintage_blocked lets an undated file through on a filing, because
        # the regex route there also needs the file to name the study type or
        # carry score_candidate's filed-relaxation evidence. Jev replaces
        # exactly that type match, so the evidence has to be demanded here:
        # on filing day the site often still holds only the project's
        # previous undated 'Technical Report' (b39), which Jev would read as
        # the report the headline files.
        if not (_from_announcement(candidate, target.news_url)
                or _dated_in_window(candidate, target)):
            failures.append('undated and not linked from the filing release: '
                            'may be the previous report')
    elif target.release_date:
        # The report for a results release is filed up to 45 days later, so on
        # the day the site usually holds the project's previous one. Outcrop
        # #239: Jev took the 2023 Santa Ana MRE at 0.92. A candidate dated
        # inside the vintage slack but in an earlier year must at least be the
        # one the release links.
        newest = candidate.get('newest_date') or ''
        newest_year = int(newest[:4]) if newest[:4].isdigit() else 0
        if not (_from_announcement(candidate, target.news_url)
                or newest_year >= target.release_date.year):
            failures.append(f'dated {newest[:7] or "?"}, before {target.release_date.year}, '
                            f'and not linked from the release')
    return failures


def size_failure(candidate: Dict) -> str:
    from mcp_servers.report_hunter import MIN_AUTO_QUEUE_SIZE_MB
    size = candidate.get('size_mb')
    if not size:
        return 'size unconfirmed'
    if size < MIN_AUTO_QUEUE_SIZE_MB:
        return f'{size:.1f}MB is below the {MIN_AUTO_QUEUE_SIZE_MB}MB report floor'
    return ''


def gates_passed(candidate: Dict, target, confidence: float, held_self: bool,
                 sized_here: bool) -> List[str]:
    """
    The gates a queued pick cleared, in gate_failures' order, for the hunt's
    morning digest. The c17 audit does not revert a genuine report tied to the
    wrong event, so the digest is where a person sees why each Jev pick went
    through (c06 review, 2026-09-28).
    """
    from mcp_servers.report_hunter import (CATEGORY_FILED, MIN_AUTO_QUEUE_SIZE_MB,
                                           VINTAGE_SLACK_DAYS)
    newest = (candidate.get('newest_date') or '')[:10]
    # The hunter's own wording is 'dated %Y-%m'. A bare year in a filename is
    # stored as Dec 31 of that year ('...-Report-2026.pdf' -> 2026-12-31), so
    # it is shown as the year alone rather than a date nobody wrote.
    if newest.endswith('-12-31'):
        newest = newest[:4]
    elif newest:
        newest = newest[:7]
    linked = _from_announcement(candidate, target.news_url)
    passed = [f'confidence {confidence:.2f} >= {min_confidence():.2f}',
              'not a URL a reviewer cancelled',
              'does not read as a news release, presentation or financial file',
              f"vintage: {f'dated {newest}' if newest else 'undated'}, not older than the release"]
    if target.category == CATEGORY_FILED:
        passed.append('filed release: ' + ('linked from the release' if linked else
                                           f'dated {newest}, no earlier than {VINTAGE_SLACK_DAYS} '
                                           f'days before it'))
    elif target.release_date:
        passed.append('results rule: ' + ('linked from the release' if linked else
                                          f'states {newest[:4]}, not before {target.release_date.year}'))
    passed.append('the candidate the regex walk held for its size' if held_self
                  else 'no other candidate held for its size')
    passed.append(f"size {candidate.get('size_mb', 0):.1f}MB >= {MIN_AUTO_QUEUE_SIZE_MB}MB"
                  + (' (sized by the hunt)' if sized_here else ''))
    return passed


@dataclass
class PickDecision:
    candidate: Optional[Dict]           # the candidate to queue, or None
    pick: Optional[ReportPick]
    verdict: str                        # 'queue', 'none', 'low confidence', 'blocked', 'no answer'
    reasons: List[str] = field(default_factory=list)
    passed: List[str] = field(default_factory=list)  # set on 'queue': gates_passed()

    @property
    def queue(self) -> bool:
        return self.candidate is not None


def decide(pick: Optional[ReportPick], candidates: List[Dict], target, rejected_urls=(),
           size_lookup: Optional[Callable[[str], Optional[float]]] = None) -> PickDecision:
    """
    Apply the confidence threshold and the hard gates to Jev's pick.

    size_lookup is called at most once, for a pick whose size is unknown:
    rank_candidates sizes the leaders and the regex-gate-ready candidates, so
    a Jev pick at rank 4 or 5 often has none (Goldstrike's SLR report, #119,
    c4 at 1.00). It runs after every free gate so a doomed pick costs no
    request. When it returns a size, the candidate is re-scored in place.
    """
    if pick is None:
        return PickDecision(None, None, 'no answer')
    idx = pick.index
    if idx is None or idx >= len(candidates):
        return PickDecision(None, pick, 'none')
    threshold = min_confidence()
    if pick.confidence < threshold:
        return PickDecision(None, pick, 'low confidence',
                            [f'confidence {pick.confidence:.2f} < {threshold:.2f}'])
    cand = candidates[idx]
    failures = gate_failures(cand, target, rejected_urls)
    from mcp_servers.report_hunter import held_for_size
    held = held_for_size(candidates, set(rejected_urls or ()))
    if held is not None and held is not cand:
        failures.append(f'c{candidates.index(held) + 1} passes every regex gate but size, '
                        f'so the regex route left the choice to a person')
    if failures:
        return PickDecision(None, pick, 'blocked', failures)
    sized_here = False
    if not cand.get('size_mb') and size_lookup is not None:
        size = size_lookup(cand.get('url', ''))
        if size:
            from mcp_servers.report_hunter import score_candidate
            cand['size_mb'] = round(size, 2)
            refreshed = score_candidate(cand, target)
            cand['score'] = refreshed['score']
            cand['score_reasons'] = refreshed['score_reasons']
            sized_here = True
    failure = size_failure(cand)
    if failure:
        return PickDecision(None, pick, 'blocked', [failure])
    return PickDecision(cand, pick, 'queue',
                        passed=gates_passed(cand, target, pick.confidence, held is cand, sized_here))


def job_conflict(job, flag) -> str:
    """
    Why an existing job for Jev's pick may not close this flag, on top of the
    hunt's _report_job_conflict (age and release-distance); '' when none.

    A job another flag already holds is a document the corpus has for some
    other event. Closing this flag on it spends no GPU and ingests nothing,
    so neither the bill nor the morning audit (which reads fresh ingestions
    only) would show a wrong pick, and the flag is never hunted again: the
    survey's caveat on c06, e.g. an MRE queued by one flag 20 days before a
    PEA release that Jev then matches to it. The regex route keeps
    _report_job_conflict alone, because its project and type match is what
    lets an announcement and a later filing of one report share a job.
    """
    others = list(job.source_report_flags.exclude(id=flag.id)
                  .order_by('id').values_list('id', flat=True)[:3])
    if not others:
        return ''
    return (f"existing job {job.id} already closed flag(s) {', '.join(map(str, others))}: "
            f"a Jev pick never takes over another flag's document")


def annotate(candidates: List[Dict], decision: PickDecision) -> None:
    """
    Record Jev's answer on the stored shortlist, so whoever opens the flag can
    tell a Jev pick from a regex one and see how sure it was. No column for
    it: this rides in NewsReportFlag.candidates, rewritten on every hunt.
    """
    pick = decision.pick
    if pick is None:
        return
    for i, cand in enumerate(candidates[:pick.options], 1):
        cand['jev_probability'] = pick.probabilities.get(f'c{i}', 0.0)
    idx = pick.index
    if idx is None or idx >= len(candidates):
        return
    cand = candidates[idx]
    cand['jev_pick'] = True
    cand['jev_confidence'] = round(pick.confidence, 4)
    cand['jev_model'] = pick.model[:60]
    cand['jev_verdict'] = ('queued' if decision.queue
                           else f"{decision.verdict}: {'; '.join(decision.reasons)}".rstrip(': '))


def _queue_note(confidence: float, rank, options, candidate: Dict) -> str:
    reasons = '; '.join(candidate.get('score_reasons', []))
    return (f"Auto-queued by report hunter on Jev's pick (confidence {confidence:.2f}, "
            f"candidate {rank} of {options}; no candidate passed the regex gates, "
            f"score {candidate.get('score')}): {reasons}")


def queue_note(decision: PickDecision, candidate: Dict) -> str:
    """review_notes for a flag closed on Jev's pick."""
    pick = decision.pick
    return _queue_note(pick.confidence, pick.index + 1, pick.options, candidate)


def held_queue_note(candidate: Dict) -> str:
    """
    queue_note() rebuilt from what core.report_queue.hold_for_approval stored
    on the pick, so an approved pick closes its flag with the note an
    automatic queue writes.
    """
    return _queue_note(float(candidate.get('jev_confidence') or 0.0), candidate.get('jev_rank', '?'),
                       candidate.get('jev_options', '?'), candidate)

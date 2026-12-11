"""
Target-directed technical-report hunter.

A NewsReportFlag records a news release whose *title* mentions a technical
report. The release is an announcement; the document we need in Docling and
ChromaDB is a separate 200-400 page NI 43-101 that lives somewhere else. Only
19 of 218 pending flags have a news URL that is itself a PDF, and only 107 have
any full_text stored, so link extraction alone resolves a minority.

crawl_technical_documents() in website_crawler.py sweeps a company for every PDF
on its technical pages. That is undirected: given "DLP Announces Positive PEA
for the Aurora Project" it returns every PDF on the site with no way to pick the
right one. This module is the directed counterpart — it takes a specific flag,
derives what document to look for, finds candidates, and ranks them.

Three things shape the design:

  * NI 43-101 s.4.2 gives an issuer 45 days from announcing results to file the
    technical report. For a release that announces results, the document
    frequently does not exist yet on the day we flag it, so a single attempt is
    guaranteed to fail. Hunts retry on a backoff until the filing window closes.

  * Some flagged releases imply no document at all ("Commences PEA at Clarence
    Stream", "Targets October Update to Roger MRE"). Those are triaged out
    before any browser starts, rather than re-crawled every cycle.

  * 218 pending flags belong to only 113 companies. Candidates are gathered per
    company and scored against every flag for that company, which removes 105
    redundant site crawls.
"""

import asyncio
import calendar
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from core.project_linking import (
    PROJECT_DESCRIPTOR, alias_spans, aliases_by_name, is_place_mention, project_word_ahead,
    strip_accents,
)

logger = logging.getLogger(__name__)

# NI 43-101 s.4.2: the technical report must be filed within 45 days of first
# disclosing the results. Grace covers late filers and slow website updates —
# the report reaching SEDAR does not mean it reached the company's own site the
# same day, and the company site is the only source we search.
FILING_WINDOW_DAYS = 45
FILING_GRACE_DAYS = 30

# Stop hunting a flag after this many attempts even if the window is still open.
MAX_HUNT_ATTEMPTS = 6

# Backoff between attempts, indexed by attempt number. A report filed on day 45
# should be picked up within a few days of appearing without us crawling the
# same site nightly for six weeks.
HUNT_BACKOFF_DAYS = [1, 3, 7, 14, 21, 30]

# Score at or above which the top candidate is queued to the GPU without review.
AUTO_QUEUE_THRESHOLD = 70

# Auto-queue also requires a CONFIRMED size at or above this. Filenames lie —
# in one supervised batch four announcement PDFs auto-queued as technical
# reports, each named after the report it announced ('2026-Carangas-Updated-
# PEA-FILED.pdf' is the filing announcement) — but size does not: those four
# were all under 2MB while the real reports in the same batch ran 10-30MB.
# A genuine report smaller than this, or one whose size cannot be read (HEAD
# refused, redirect), goes to human review rather than being lost.
MIN_AUTO_QUEUE_SIZE_MB = 2.5

# Under this a file is not a technical report at all (score_candidate's size
# penalty, and the reviewer's 'too small' label, candidate_doubt): a release
# or a one-page summary. Nevada Sunrise's 0.3 MB
# 'nevada_sunrise_files_gemini_ni-43-101_technical_report.pdf' is the release
# announcing the report, named after its headline.
TOO_SMALL_MB = 0.4

# How far before the release a candidate's newest stated date may fall and
# still be auto-queued as that release's report. Every correct auto-queue on
# record (40 flags to 2026-09-28) carried a date after the release or within
# a few months before it; the two wrong ones were 2021 and 2025 files against
# 2026 releases. Imprecise dates count at their latest (a bare 2025 is
# 2025-12-31), so this is the same as the old one-year slack for releases in
# the first half of the year and tighter after.
VINTAGE_SLACK_DAYS = 180

# --------------------------------------------------------------------------
# Triage
# --------------------------------------------------------------------------

# Order matters: "Announces Filing of NI 43-101 Technical Report" is a filing,
# not a results announcement, so FILED is tested before RESULTS.
_FILED_PATTERNS = re.compile(
    r'\b(files?|filed|filing|has\s+filed|available\s+on\s+sedar|posted\s+(?:on|to)|'
    r'publishes|published|releases\s+the\s+technical\s+report)\b',
    re.IGNORECASE,
)

# Forward-looking: the report is intended, commissioned or in progress. There is
# no document to find, so these never reach a browser.
#
# 'targets?' is the verb only: a bare match read the proper noun in
# "Copalquin Project Target 1 Deposit MRE" as intent and marked a released
# resource estimate not_expected. 'commission' and 'launch' added after
# "Newcore Gold Commissions Pre-Feasibility Study" was hunted and auto-queued
# as though the study existed.
_FORWARD_PATTERNS = re.compile(
    r'\b(toward|towards|commenc\w*|engag\w*|award\w*|retain\w*|initiat\w*|'
    r'commission(?:s|ed|ing)?|launch\w*|'
    r'plans?\s+to|intends?\s+to|expects?\s+to|upcoming|'
    r'(?<!exploration\s)targets?(?!\s*\d)|targeting|'
    r'is\s+preparing|will\s+(?:complete|deliver|prepare)|on\s+track\s+(?:to|for))\b',
    re.IGNORECASE,
)

# Bare 'provides' is gone: "Copper Fox Provides PEA and Operational Update"
# read as results, was hunted, and auto-queued the project's 2021 report.
_RESULTS_PATTERNS = re.compile(
    r'\b(announc\w*|report\w*|deliver\w*|complet\w*|positive|results?\s+of|'
    r'receives?)\b',
    re.IGNORECASE,
)

# Releases about a study rather than of one: progress notes, delays,
# clarifications and investor events. Each names a report in its title, so it
# is flagged, but none of them publishes the document. About eight of these
# were being hunted — "Heliostar Provides Progress Update on Ana Paula
# Feasibility Study", "Mont Sorcier Optimization Studies Delay Bankable
# Feasibility Study", "Honey Badger ... to Showcase the PC Silver Mine PEA
# Results at ... Investor Conferences", "1911 Gold Issues Clarification of
# February 2026 PEA Disclosure". Kept narrow ('update' alone is in half of all
# genuine resource headlines, and "File Mineral Resource Update on the Rio
# Grande Project" is a filing) and checked after a genuine filing and never
# over a stated result: "Alkane Significantly Increases Storheden Mineral
# Resource and Provides Exploration Update" is the estimate.
#
# The provides-update form takes up to two qualifier words, none of which may
# name a report: "Calibre Provides Mineral Resource Update for Valentine Gold
# Mine" is the estimate itself, and a forward flag is marked not_expected and
# never re-triaged, so matching it dropped every such MRE from the hunt.
_NO_DOCUMENT_EVENT = re.compile(
    r'\b(webinar|webcast|investor\s+call|conference\s+call|conferences?|showcase\w*|'
    r'clarif\w*|progress\s+update|operational\s+update|corporate\s+update|'
    r'provides?\s+(?:an?\s+)?'
    r'(?:(?!(?:mineral|resources?|reserves?|mre|pea|pfs|dfs|feasibility|'
    r'prefeasibility|stud(?:y|ies)|estimates?)\b)\w+\s+){0,2}?update|'
    r'delay\w*|postpone\w*|'
    r'extension\s+of\s+the\s+(?:preliminary|pea|pfs|dfs|pre-?feasibility|feasibility|'
    r'technical|mineral\s+resource)|'
    r'(?:pea|pfs|dfs|study|report|assessment|estimate)\s+timeline|'
    r'(?:pea|pfs|dfs|study|report|assessment|estimate)\s+(?:remains?\s+|is\s+)?'
    r'on\s+(?:track|schedule)|'
    r'due\s+(?:in|by)|by\s+year[\s-]end)\b',
    re.IGNORECASE,
)

# A resource or study result stated in the headline. Drill releases are
# otherwise 'forward' (below), but 7 of the 56 forward flags were resource
# estimates whose headline also carried a grade or the word drilling: "Minaurum
# Announces Initial Resource Estimate ... Grading 320 g/t AgEq", "Radisson
# Demonstrates Meaningful Resource Growth ... with an Updated Mineral Resource
# Estimate", "West Red Lake Gold Significantly Increases Rowan MRE ... 13 g/t",
# "Treasure Oakes Announces Completion of NI 43-101 Report and Drilling
# Permit". The qualifier must sit right before the noun, and 'updated' only —
# "Drilling Program Underway to Update and Expand Gold Mineral Resources" is
# work toward an estimate, not one.
#
# "Provides Mineral Resource Update" and "Provides Mineral Reserve and
# Resource Update" state the estimate too (Calibre's Valentine release): the
# noun sits right before 'update', whereas "Provides Update on the Mineral
# Resource Estimate" is a progress note and stays out.
_RESOURCE_RESULT = re.compile(
    r'\b(?:new|updated|initial|maiden|increases?|increased|adds)\s+'
    r'(?:(?!results\b|drill)[\w&\'’,.%$-]+\s+){0,3}?'
    r'(?:mineral\s+resource|resource\s+estimate|mre\b|'
    r'(?:indicated|inferred|measured)\s+(?:mineral\s+)?(?:resources?|ounces))'
    r'|(?:mineral\s+resource\s+estimate|resource\s+estimate|mre)\s*(?::|of)\s*[\d$]'
    r'|\bcompletion\s+of\s+(?:the\s+|an?\s+|its\s+)?(?:ni\s*43-?101|technical\s+report)'
    r'|\bprovides?\s+(?:an?\s+)?(?:[\w&\'’-]+\s+){0,3}?'
    r'(?:resources?|reserves?|resource\s+estimate|mre)\s+update\b',
    re.IGNORECASE,
)

# A study result stated in the headline. Guards the no-document check the
# same way _RESOURCE_RESULT does: "Positive PEA Results; Feasibility Study Due
# in 2027" and "Positive PEA ..., Presents at Conferences" publish the PEA, and
# the 'due in' / 'conferences' clause would otherwise mark them forward — and
# a forward flag is never re-triaged. 'positive' only: Honey Badger's
# "to Showcase the PC Silver Mine PEA Results at ... Conferences" is an
# investor event about a study already out.
_STUDY_RESULT = re.compile(
    r'\bpositive\s+(?:[\w&\'’-]+\s+){0,3}?'
    r'(?:pea|pfs|dfs|pre-?feasibility|feasibility|preliminary\s+economic|scoping)\b',
    re.IGNORECASE,
)

# ...unless the study is what an event presents: "LaFleur Minerals ... Announces
# Webinar to Present Positive PEA for Beacon Gold Mill Restart" (flag #65) is
# the webinar, not the PEA.
_STUDY_AS_EVENT_TOPIC = re.compile(
    r'\b(?:present|presents|presenting|showcas\w*|discuss\w*|highlight\w*)\s+'
    r'(?:[\w&\'’-]+\s+){0,5}?'
    r'(?:pea|pfs|dfs|pre-?feasibility|feasibility|preliminary\s+economic|scoping)\b',
    re.IGNORECASE,
)

# Corporate actions that are unambiguously not technical reports, whatever else
# the title says. Checked before everything: "White Gold Announces Filing of
# Management Information Circular ..." reads as a filing to the pattern above,
# and hunting it would crawl a site looking for a document that does not exist.
_NON_REPORT_CORPORATE = re.compile(
    r'\b(management\s+information\s+circular|information\s+circular|'
    r'court\s+approval|plan\s+of\s+arrangement|spin[\s-]?(?:out|off)|'
    r'annual\s+general\s+meeting|\bagm\b|private\s+placement|bought\s+deal|'
    r'financial\s+statements?|md&a|proxy|warrant\s+exercise|stock\s+option|'
    r'name\s+change|share\s+consolidation|listing\s+application)\b',
    re.IGNORECASE,
)

# Drill and assay results. These routinely mention a resource estimate in
# passing ("... as it advances toward a maiden resource estimate"), which is why
# they land in the flag queue at all, but the release announces assays, not a
# report. Checked after FILED so "Files NI 43-101 on the drill program" still
# counts as a filing.
_DRILL_RESULTS = re.compile(
    r'\b(intersects?|intercepts?|drills?|drilling|assays?|'
    r'\d+(?:\.\d+)?\s*g/t|grams?\s+per\s+tonne|'
    r'metres?\s+of\s+\d|meters?\s+of\s+\d|drill\s+(?:hole|program|results)|'
    r'step[\s-]out|infill)\b',
    re.IGNORECASE,
)

# Report nouns, used to test what a filing verb is actually filing.
_REPORT_NOUN = re.compile(
    r'ni\s*43-?101|43-101|technical\s+report|preliminary\s+economic\s+assessment|'
    r'pre-?feasibility|feasibility\s+study|mineral\s+resource|'
    r'resource\s+estimate|mineral\s+reserve|scoping\s+study|'
    r'(?<![a-z0-9])(?:pea|pfs|dfs|mre)(?![a-z0-9])',
    re.IGNORECASE,
)

# How far from a filing verb a report noun still counts as its object. Wide
# enough for "Filing of Management Information Circular and Technical Report",
# narrow enough that "Elects to File ... Financial Statements" does not reach a
# report mentioned at the far end of a long headline.
_FILING_PROXIMITY_AFTER = 70
_FILING_PROXIMITY_BEFORE = 40

# A report noun ending the text, allowing up to three separator characters
# ("(PEA) ") — for 'filing' used as a noun right after what is filed.
_REPORT_NOUN_JUST_BEFORE = re.compile(
    r'(?:' + _REPORT_NOUN.pattern + r')[^a-z0-9]{0,3}$', re.IGNORECASE)


def _is_report_filing(title: str) -> bool:
    """
    True when a filing verb in the title is actually filing a technical report.

    Presence of both a filing verb and a report noun is not enough on its own —
    mining headlines bundle several announcements, and a release can file
    financial statements while merely mentioning a PEA elsewhere. Proximity is
    what distinguishes "Files NI 43-101 Technical Report" from "Elects to File
    Semi-annual Interim Financial Statements".
    """
    for verb in _FILED_PATTERNS.finditer(title):
        # Only the passive forms take their object from before the verb
        # ("PEA Technical Report Filed", "... Posted to SEDAR+"). "Files" and
        # "Filing of" file what follows: looking back from them read "Delay
        # Bankable Feasibility Study, Key ESIA Filing Remains on Schedule" as
        # a feasibility study being filed, and Globex's release was hunted.
        word = verb.group(1).lower()
        passive = word.startswith(('filed', 'published', 'posted', 'available'))
        before = _FILING_PROXIMITY_BEFORE if passive else 0
        window = title[max(0, verb.start() - before):
                       verb.end() + _FILING_PROXIMITY_AFTER]
        if _REPORT_NOUN.search(window):
            return True
        # The noun form directly after its object: "Announces NI 43-101
        # Technical Report Filing for Big Project". Adjacent only (up to three
        # separator characters), which Globex's "Feasibility Study, Key ESIA
        # Filing" is not.
        if word == 'filing' and _REPORT_NOUN_JUST_BEFORE.search(title[:verb.start()]):
            return True
    return False


CATEGORY_FILED = 'filed'
CATEGORY_RESULTS = 'results'
CATEGORY_FORWARD = 'forward'
CATEGORY_UNKNOWN = 'unknown'

# Categories worth spending a browser on.
HUNTABLE_CATEGORIES = {CATEGORY_FILED, CATEGORY_RESULTS, CATEGORY_UNKNOWN}


def classify_release(title: str) -> str:
    """
    Decide what a flagged release implies about the document's existence.

    'filed'   -> the report exists now; hunt immediately.
    'results' -> results disclosed, report due within 45 days; hunt and retry.
    'forward' -> report intended or in progress; nothing to find, do not hunt.
    'unknown' -> no signal either way; hunt, but at lower priority.
    """
    if not title:
        return CATEGORY_UNKNOWN
    # A genuine filing wins over everything, including a corporate action named
    # in the same headline. Releases routinely bundle them: "Abasca Files NI
    # 43-101 Technical Report, Commences Summer Exploration Program ... and
    # Elects to File Semi-annual Interim Financial Statements" both files a
    # technical report and announces financials, and "White Gold Announces
    # Filing of Management Information Circular and Technical Report" files a
    # report alongside the circular. Suppressing those on the corporate mention
    # discarded two real reports out of a 45-flag sample.
    if _is_report_filing(title):
        return CATEGORY_FILED
    # Corporate actions with only an incidental report mention — e.g. a
    # placement raised to fund a PEA. Nothing is being filed.
    if _NON_REPORT_CORPORATE.search(title):
        return CATEGORY_FORWARD
    resource_result = bool(_RESOURCE_RESULT.search(title))
    # Progress notes, delays, clarifications and investor events about a study.
    study_result = bool(_STUDY_RESULT.search(title)
                        and not _STUDY_AS_EVENT_TOPIC.search(title))
    if _NO_DOCUMENT_EVENT.search(title) and not resource_result and not study_result:
        return CATEGORY_FORWARD
    # Drill/assay releases mention resource estimates in passing; the release
    # itself is not a report and there is nothing on the site to find — unless
    # the headline states a new estimate outright and nothing marks it as
    # still to come ("... Moves Toward a Maiden Mineral Resource").
    if _DRILL_RESULTS.search(title):
        if resource_result and not _FORWARD_PATTERNS.search(title):
            return CATEGORY_RESULTS
        return CATEGORY_FORWARD
    if _FORWARD_PATTERNS.search(title):
        return CATEGORY_FORWARD
    if _RESULTS_PATTERNS.search(title) or resource_result:
        return CATEGORY_RESULTS
    return CATEGORY_UNKNOWN


# --------------------------------------------------------------------------
# Report type
# --------------------------------------------------------------------------

# Ordered most specific first — 'feasibility study' must not win on a title that
# says 'prefeasibility study'.
_REPORT_TYPE_PATTERNS = [
    ('pea', re.compile(r'preliminary\s+economic\s+assessment|pre[\s-]?economic\s+assessment|'
                       r'(?<![a-z0-9])pea(?![a-z0-9])', re.I)),
    # pre[\s-]? rather than pre-?: titles write "Pre Feasibility" with a space,
    # and the separator-collapsed comparison view turns "pre-feasibility" into
    # exactly that — a hyphen-only pattern classified those as dfs.
    ('pfs', re.compile(r'pre[\s-]?feasibility|(?<![a-z0-9])pfs(?![a-z0-9])', re.I)),
    ('dfs', re.compile(r'definitive\s+feasibility|(?<!pre)(?<!pre-)(?<!pre )feasibility\s+study|(?<![a-z0-9])dfs(?![a-z0-9])', re.I)),
    # Resource wording as well as the estimate noun: the flagger now catches
    # "Increases Mineral Resources" and "75% Indicated Resource" headlines, and
    # those are resource updates, not generic 43-101s.
    ('mre', re.compile(r'mineral\s+resources?|resource\s+estimate|mineral\s+reserve|'
                       r'maiden\s+resource|(?:indicated|inferred|measured)\s+(?:mineral\s+)?'
                       r'(?:resources?|ounces)|(?<![a-z0-9])mre(?![a-z0-9])', re.I)),
    ('ni43101', re.compile(r'ni\s*43-?101|43-101|technical\s+report', re.I)),
]


def detect_report_type(title: str) -> str:
    """
    Best-guess report type from the release title, for candidate scoring.

    Returns '' when the title names no type. It used to fall back to
    'ni43101', which is not a guess but a wrong answer for the titles that
    reach it — 8 of 32 typed items in the survey were wrong from the fallback
    alone ("Engages SRK for Scoping Study", "Announce Scoping Study with KPFF")
    — and a wrong type feeds the auto-queue type gate. Unknown type means no
    type match, so such a flag goes to a human rather than to the GPU.
    """
    for name, pattern in _REPORT_TYPE_PATTERNS:
        if pattern.search(title or ''):
            return name
    return ''


# --------------------------------------------------------------------------
# Project identification
# --------------------------------------------------------------------------

# Project names in the DB carry list numbering and commodity/type suffixes:
# "3. Black Point Project", "Valeriano Copper-Gold Project".
_PROJECT_PREFIX = re.compile(r'^\s*\d+[\.\)]\s*')
# Any run of commodity and deposit-style words before the project noun, not
# just one: "Deloro Nickel-Cobalt Sulphide Project" kept 'deloro nickel-cobalt
# sulphide', which no headline writes, so Canada Nickel's Deloro filing
# matched no project and could not auto-queue. The list is
# core.project_linking's, which reads the same run forward from a mention.
_PROJECT_DESCRIPTOR = PROJECT_DESCRIPTOR
# The leading separator is required ('Jasmine' is not 'Jas' + 'mine') but the
# ones between words are not: New Found Gold's row is 'Hammerdown GoldProject'.
_PROJECT_SUFFIX = re.compile(
    r'[\s-]+(?:' + _PROJECT_DESCRIPTOR + r'[\s-]*)*?(?:project|property|mine|deposit)s?\s*$',
    re.IGNORECASE,
)
# The same run, read forward from a match in a headline: "PAK Lithium
# Project", "Rowan Mine". A name followed by one of these is being used as a
# project, not as a place. One pattern for names here and for aliases in
# core.project_linking (review 3, S7).
_PROJECT_WORD_AHEAD = project_word_ahead()
# Qualifiers stored after the name: "Sherridon (Manitoba)", "Gabbs Project,
# Nevada", "Wenot Gold Deposit, Omai Property", "Yellowknife City Gold
# Project (Northbelt Property)". None of them appears in a headline that way.
_PROJECT_PAREN = re.compile(r'\s*\([^)]*\)')


# Normalized names that identify nothing on their own.
#
# The suffix stripper reduces "Silver Project" to "silver", "Gold Property" to
# "gold" and "North Deposit" to "north". Those then match their own word in any
# release title and in most candidate filenames — and project_matched gates
# auto-queueing, so a spurious match can send an unrelated document to the GPU
# without review. Three real projects normalize this way today ('Silver
# Project', and two 'Victory' variants which are distinctive enough to keep).
_GENERIC_PROJECT_NAMES = {
    # commodities
    'gold', 'silver', 'copper', 'zinc', 'lead', 'nickel', 'lithium', 'uranium',
    'cobalt', 'graphite', 'antimony', 'molybdenum', 'moly', 'platinum',
    'palladium', 'iron', 'tin', 'tungsten', 'potash', 'phosphate', 'coal',
    'diamond', 'diamonds', 'rare earth', 'rare earths', 'precious metals',
    'base metals', 'critical minerals', 'critical metals', 'polymetallic',
    # generic mining nouns left behind when a suffix does not strip cleanly
    'project', 'projects', 'property', 'properties', 'mine', 'mines',
    'deposit', 'deposits', 'claims', 'concession', 'target', 'targets',
    'district', 'land package', 'portfolio',
    # bare directions and positions
    'north', 'south', 'east', 'west', 'central', 'main', 'upper', 'lower',
}


def _fold(text: str) -> str:
    """
    Lowercase with accents removed: 'São Jorge' -> 'sao jorge'.

    Stored names and headlines keep their accents; filenames almost never do.
    GoldMining's 'Sao-Jorge-Technical-Report-2026.pdf' (15.75MB, the report)
    scored "does not mention project 'são jorge' (-25)" and sat in review, as
    did Awalé's Odienné and Anzá reports.
    """
    return strip_accents(text, lower=True)


def _collapse(text: str) -> str:
    """Accents folded, punctuation to single spaces, for separator-insensitive comparison."""
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9]+', ' ', _fold(text))).strip()


def normalize_project_name(name: str) -> str:
    """Reduce a stored Project.name to the distinctive part used for matching."""
    if not name:
        return ''
    cleaned = _PROJECT_PREFIX.sub('', name)
    cleaned = _PROJECT_PAREN.sub('', cleaned)
    cleaned = cleaned.split(',')[0]
    cleaned = _PROJECT_SUFFIX.sub('', cleaned)
    cleaned = re.sub(r'[^\w\s-]', ' ', cleaned)
    return re.sub(r'\s+', ' ', cleaned).strip().lower()


def _is_place_mention(text: str, match) -> bool:
    """
    Whether a project-name match in a headline is the name of a place.

    Project rows are often named after the town or camp they sit in, and the
    longest match won regardless: 'reefton' was picked for "Positive PEA for
    the Auld Creek Gold-Antimony Project in Reefton, New Zealand" and
    'yellowknife' for "... the Crestaurum Deposit, Yellowknife, NWT", so each
    flag was scored against the wrong project's reports. A name followed by
    a project noun is a project whatever precedes it.

    The rule itself is core.project_linking.is_place_mention, which aliases
    go through too (review 3, S7).
    """
    return is_place_mention(text, match.span())


def _identifying_key(normalized: str, company_collapsed: str) -> str:
    """The separator-collapsed key of a normalized name, or '' when it
    identifies nothing: too short, generic, or inside the company's name."""
    key = _collapse(normalized)
    if len(key) < 2:
        return ''
    # A commodity or generic noun is not an identifier. See
    # _GENERIC_PROJECT_NAMES.
    if key in _GENERIC_PROJECT_NAMES:
        return ''
    # A project whose name is inside the company's name identifies nothing.
    if company_collapsed and (
            re.search(r'(?<![a-z0-9])' + re.escape(key) + r'(?![a-z0-9])', company_collapsed)
            if len(key) < 4 else key in company_collapsed):
        return ''
    return key


def _title_mentions(key: str, title_folded: str, min_bare_len: int = 4) -> bool:
    pattern = (r'(?<![a-z0-9])' + r'[^a-z0-9]+'.join(re.escape(t) for t in key.split())
               + r'(?![a-z0-9])')
    for m in re.finditer(pattern, title_folded):
        if len(key) < min_bare_len:
            # Names under 4 characters match too much on their own, so they
            # count only when the headline uses them as a project: "PAK
            # Lithium Project", "JD Project", "Oko Gold Project". Skipping
            # them outright left those flags with no project at all.
            if not _PROJECT_WORD_AHEAD.match(title_folded[m.end():]):
                continue
        elif _is_place_mention(title_folded, m):
            continue
        return True
    return False


def _match_project_name(title: str, project_names: List[str], company_name: str = '',
                        aliases: Optional[Dict[str, List[str]]] = None):
    """(normalized project name, stored name it came from) of the best match,
    or ('', ''). See match_project."""
    if not title:
        return '', ''
    # Accent-folded, punctuation kept (the place check reads commas). Words
    # are matched across any run of separators, so a project stored as "Loki
    # Flake" still matches a title writing it "Loki-Flake", and 'são jorge'
    # matches "Sao Jorge".
    title_folded = _fold(title)
    company_collapsed = _collapse(company_name)
    aliases = aliases or {}

    best, best_raw, best_len = '', '', 0
    for raw in project_names:
        normalized = normalize_project_name(raw)
        canonical_key = _identifying_key(normalized, company_collapsed)
        found, length = '', 0
        if canonical_key and _title_mentions(canonical_key, title_folded):
            found, length = normalized, len(normalized)
        else:
            # Aliases go through core.project_linking's rule 6, the one
            # release linking uses (review finding 9): its generic and region
            # words, three-character stems, the place check, and an alias
            # inside the company's name counting only as "<alias> Project".
            # This module's own alias rule could pick another project for
            # the same headline.
            for alias in aliases.get(raw, ()):
                spans = alias_spans(alias, title, company_name)
                span_len = max((end - start for start, end in spans), default=0)
                if span_len <= length:
                    continue
                # The stored name is what the flag records, so an alias
                # match reports the project ("El Domo" -> 'curipamba'),
                # unless the name itself identifies nothing. Then the alias
                # stands in, and it goes through the same rule the name
                # failed (review 3, AL1): 'Dakota Gold Property' at Dakota
                # Gold Corp. would report 'dakota', which score_candidate
                # then finds in every URL on dakotagoldcorp.com, and another
                # project's report auto-queues on the strength of it.
                if canonical_key:
                    found = normalized
                else:
                    alias_key = normalize_project_name(alias)
                    if not _identifying_key(alias_key, company_collapsed):
                        continue
                    found = alias_key
                length = span_len
        if found and length > best_len:
            best, best_raw, best_len = found, raw, length
    return best, best_raw


def match_project(title: str, project_names: List[str], company_name: str = '',
                  aliases: Optional[Dict[str, List[str]]] = None) -> str:
    """
    Find which of the company's known projects a release refers to.

    Matching against real Project rows beats parsing the title, because 390 of
    396 companies have project records and the stored names are authoritative.
    The longest match wins: a company with both "Clarence" and "Clarence Stream"
    should resolve the more specific one.

    A project whose name is already part of the company's name is skipped.
    "White Gold Corp" owns the "White Gold Project" and "Prince Silver Corp."
    the "Prince" property, so those names appear in every release the company
    issues and identify nothing. Matching them would attach a project to
    releases that never mentioned one and then score candidates against it.

    `aliases` maps a stored project name to its Project.aliases (b105): the
    headline "Salazar Resources Reports El Domo after-Tax NPV" names no stored
    project of Salazar's until "El Domo" is an alias of Curipamba. An alias
    match returns the project's own normalized name.
    """
    return _match_project_name(title, project_names, company_name, aliases)[0]


def _stored_aliases(company_id, project_names: List[str]) -> Dict[str, tuple]:
    """Project.aliases of the named projects of one company, from the cached
    map in core.project_linking; {} without a database."""
    if company_id is None:
        return {}
    try:
        wanted = set(project_names)
        return {name: al for name, al in aliases_by_name(company_id).items() if name in wanted}
    except Exception:
        return {}


# --------------------------------------------------------------------------
# Hunt target
# --------------------------------------------------------------------------


@dataclass
class HuntTarget:
    """What a single flag is looking for."""
    flag_id: int
    title: str
    news_url: str
    release_date: object          # datetime.date
    category: str
    report_type: str
    project: str
    company_name: str
    company_website: str
    candidates: List[Dict] = field(default_factory=list)
    # The matched project's other names (its stored name when `project` came
    # from an alias, and its Project.aliases), which score_candidate accepts
    # as the project too: Banyan's AurMac report is
    # 'BANAUR08E_NI-43-101-Technical-Report-2026.06.26.pdf'.
    project_aliases: List[str] = field(default_factory=list)


def _category(news, title: str) -> str:
    """The flag's category: Jev's report_status on the release at its gate
    (core.release_signals.report_category), else classify_release. Replayed
    2026-12-08 over the flags on file, the two disagreed on 23 whether to
    hunt and Jev read 22 of the headlines right; see release_signals."""
    try:
        from core.release_signals import report_category
        jev_category = report_category(getattr(news, 'jev_signals', None))
    except Exception:  # noqa: BLE001 - outside Django, or a malformed answer
        jev_category = ''
    return jev_category or classify_release(title)


def _jev_report_type(news) -> str:
    """Jev's report kind for a headline the type patterns read nothing in
    ("Positive Preliminary Economics Assessment"), or ''."""
    try:
        from core.release_signals import report_type
        return report_type(getattr(news, 'jev_signals', None))
    except Exception:  # noqa: BLE001
        return ''


def build_target(flag, project_names: List[str],
                 aliases: Optional[Dict[str, List[str]]] = None) -> HuntTarget:
    """Derive a search target from a NewsReportFlag.

    `aliases` ({stored name: Project.aliases}) defaults to the stored aliases
    of `project_names` at the flag's company.
    """
    news = flag.news_release
    title = news.title or ''
    company_name = news.company.name
    if aliases is None:
        aliases = _stored_aliases(getattr(news, 'company_id', None), project_names)
    project, raw = _match_project_name(title, project_names, company_name, aliases)
    others = []
    if raw:
        company_collapsed = _collapse(company_name)
        for text in [normalize_project_name(raw)] + [normalize_project_name(a)
                                                     for a in aliases.get(raw, ())]:
            if (text and text != project and text not in others
                    and _identifying_key(text, company_collapsed)):
                others.append(text)
    return HuntTarget(
        flag_id=flag.id,
        title=title,
        news_url=news.url or '',
        release_date=news.release_date,
        category=_category(news, title),
        report_type=detect_report_type(title) or _jev_report_type(news),
        project=project,
        company_name=company_name,
        company_website=news.company.website or '',
        project_aliases=others,
    )


# --------------------------------------------------------------------------
# Candidate extraction
# --------------------------------------------------------------------------

# Links that are documents even though the href has no .pdf extension —
# download handlers and viewer routes are common on IR platforms.
_DOWNLOAD_HREF = re.compile(
    r'/(?:download|getfile|get-file|document|documents|file|attachment|viewer)'
    r'[/?=]|[?&](?:file|doc|document|id|attachment)=',
    re.IGNORECASE,
)

_DOC_TEXT_HINT = re.compile(
    r'ni\s*43-?101|43-101|technical\s+report|feasibility|preliminary\s+economic|'
    r'resource\s+estimate|mineral\s+reserve|scoping\s+study|'
    # 'mre' included: companies label reports "CLARENCE STREAM - MRE 2026", and
    # this pattern also gates whether a non-.pdf download link counts as a
    # document at all, so omitting it dropped those links entirely.
    r'(?<![a-z0-9])(?:pea|pfs|dfs|mre)(?![a-z0-9])',
    re.IGNORECASE,
)

_NEGATIVE_HINT = re.compile(
    r'presentation|fact\s*sheet|factsheet|corporate\s+deck|financial\s+statement|'
    # Short tokens need boundaries: bare 'aif' matched inside "Waif" and
    # "Kaifeng", and 'mda' inside any word containing it, disqualifying
    # legitimate technical reports from auto-queue.
    r'annual\s+report|(?<![a-z])interim(?![a-z])|md&a|(?<![a-z])mda(?![a-z])|'
    r'(?<![a-z])proxy(?![a-z])|circular|(?<![a-z])aif(?![a-z])|news\s+release|'
    r'press\s+release|subscribe|privacy|(?<![a-z])terms(?![a-z])|'
    # 'nr' as a standalone token. This codebase's own news scraper treats nr-,
    # _nr_ and _nr. in URLs as news-release markers, and the narrower
    # nr[\s-]\d{2,4}[\s-]\d+ form missed Newcore's
    # '2026_06_24_-_ncau_nr_-_enchi_pre-feasibility_study.pdf', which then
    # auto-queued as the PFS technical report. Real report filenames from the
    # same batch (True-North-PEA-2026, CorralCopper_NI43101, enchi-...-
    # technicalreport) contain no standalone nr token.
    r'(?<![a-z0-9])nr(?![a-z0-9])',
    re.IGNORECASE,
)

# The news-release subset of _NEGATIVE_HINT. Site-wide discovery matches the
# rest of that pattern against a link's own text and filename only, because a
# folder name is not a document's name: Gunnison's '/Presentation/' folder
# refused 'M3-PN210313.007-Gunnison_OP_HV_PEA_2025_Rev_0.pdf' on 2026-09-16,
# the only real report among 198 refusals. A press-release folder still
# refuses, report-shaped filename or not: '/press-releases/PR-11-05-PEA.pdf'
# is Alderon announcing its PEA.
_NEWS_MARKER = re.compile(
    r'news\s+release|press\s+release|(?<![a-z0-9])nr(?![a-z0-9])',
    re.IGNORECASE,
)

# Discovery only: files that sit on a company's technical page without being a
# report. Deliberately not in _NEGATIVE_HINT, which also scores the hunter's
# announcement-anchored candidates, where none of these was ever a wrong
# queue. On the discovery side, 8 junk links were queued 2026-09-09..27 (845 s
# of GPU) and these cover the filenames of four: Cascadia's
# '2026.09.01-Figure-1-Drill-Plan-Map.pdf', Azimut's 'azm-pr20260519_fig1-2-p',
# Wallbridge's 'WM_2025_ESG Report_FINAL' and Scottie's
# 'scot_assessment_report_amended_...' (2,995 chunks, 3,783 s, ~$1.65). ESTMA
# filings and policies filled the unmatched-PDF bucket in the same logs.
# Matched against the raw and separator-normalized text, like _NEGATIVE_HINT.
NON_REPORT_HINT = re.compile(
    r'(?<![a-z])fig(?:ure)?s?(?![a-z])|drill[\s_-]*plan|'
    # 'See Plan 2', not 'Mine Plan 2025'.
    r'(?<![a-z])plan[\s_-]*\d(?!\d)|(?<![a-z])maps?(?![a-z])|'
    r'(?<![a-z])esg(?![a-z])|sustainability|(?<![a-z])estma(?![a-z])|'
    r'extractive\s+sector\s+transparency|(?<![a-z])polic(?:y|ies)(?![a-z])|'
    # A provincial assessment filing. The lookbehinds keep 'preliminary
    # economic assessment report' and S-K 1300 'initial assessment report' out.
    r'(?<!economic.)(?<!initial.)assessment[\s_-]*report',
    re.IGNORECASE,
)

# Folders that hold government assessment filings and historic reports:
# Nord's '/lrc-geology-documents/assessment/41P10NE0023/' (a 1987 feasibility
# study) and Coyote's '/documents/historic-reports/' (an Arizona Geological
# Survey paper, 179 chunks). Possibly useful, never a current report, so they
# are held for a person to look at rather than queued.
_REVIEW_FOLDER = re.compile(
    r'/(?:assessments?|historic(?:al)?[\s_-]*reports?)/',
    re.IGNORECASE,
)

# Subtypes for PDFs found on a company's technical pages, tried in order.
# Short tokens are boundary-guarded: the crawler used to test 'pea' as a bare
# substring, so 'peak', 'appear', 'speaker' and 'european' made a PEA.
_TECH_SUBTYPE_PATTERNS = (
    ('ni_43_101', re.compile(r'(?<!\d)43[\s_-]*101(?!\d)', re.IGNORECASE)),
    ('pea', re.compile(r'(?<![a-z0-9])pea(?![a-z0-9])|preliminary[\s_-]*economic',
                       re.IGNORECASE)),
    ('feasibility_study', re.compile(
        r'feasibility|(?<![a-z0-9])(?:pfs|dfs)(?![a-z0-9])', re.IGNORECASE)),
    ('resource_estimate', re.compile(
        r'resource[\s_-]*estimat|mineral[\s_-]*resource|(?<![a-z0-9])mre(?![a-z0-9])',
        re.IGNORECASE)),
)


# What the fallback took on the technical pages of the 12-08 discovery
# trial's 20 companies, counted 2026-12-11 (part 5,
# c:/tmp/decisions/backlog_run_2026_12_11_p5/tech_page_trial.py): statements
# linked as "FS", "Download FS (PDF)" or "États financiers" (West Red Lake,
# Honey Badger, Wallbridge's pages under Sunday Lake), MD&As written out
# ("Management Discussion & Analysis", "m_da"), quarterly reports, UEC's job
# postings on its project pages (Electrician.pdf, Casing-Crew-Technician.pdf,
# Field-Geologist.pdf), Troilus's "FRENCH" release PDFs and Tier One's 2019
# "..._newsrelease_..." files. A bare FS is a statement here: a feasibility
# study's name says feasibility, PFS or DFS, which the subtypes read first.
_TECH_REPORT_NAME = re.compile(r'technical[\s_-]*report|techrpt|(?<![a-z])s[\s_-]?k[\s_-]*1300(?!\d)', re.IGNORECASE)
_TECH_PAGE_NOT_A_REPORT = re.compile(
    r'(?<![a-z])fs(?![a-z])|(?<![a-z])financials?(?![a-z])|financial[\s_-]*statements?|'
    r'[ée]tats?[\s_-]+financiers|rapport[\s_-]+de[\s_-]+gestion|management\W{0,3}s?[\s_-]+discussion|'
    r'(?<![a-z])m[\s_-]?d[\s_&-]?a(?![a-z])|quarterly[\s_-]+report|news[\s_-]*release|press[\s_-]*release|'
    r'(?<![a-z])(?:french|fran[cç]ais)(?![a-z])|'
    r'(?<![a-z])(?:technician|electrician|crew|sampler|geologist|operator|careers?|jobs?|hiring|employment)(?![a-z])',
    re.IGNORECASE,
)


def technical_link_subtype(link_name: str, pdf_url: str) -> str:
    """
    Subtype for a PDF linked from a technical-documents page, judged on the
    link's own name (its text, or the parent's text when that is too short)
    and the filename — not the folder path, which describes the page.

    A report keyword wins. Failing that, a name that reads as a figure, map,
    ESG/ESTMA filing, policy, presentation or financial document is 'other'
    (or 'presentation'), so it is never a priority candidate. Anything else
    stays 'technical_report': being on a technical page is the evidence, and
    33 of the 331 technical documents on file (Equinox's '2022-Valentine.pdf',
    '2301190926333207-1.pdf') have no report word in their filename at all.
    """
    from urllib.parse import unquote

    basename = unquote(urlparse(pdf_url or '').path.rsplit('/', 1)[-1])
    name = f'{link_name or ""} {basename}'.lower()
    variants = (name, re.sub(r'[^a-z0-9]+', ' ', name))
    for subtype, pattern in _TECH_SUBTYPE_PATTERNS:
        if any(pattern.search(v) for v in variants):
            return subtype
    # A fact sheet is the deck refresh's (core.company_decks), as a
    # presentation is: until 2026-12-08 it read as 'other' here ('fact
    # sheet' is in _NEGATIVE_HINT) and the nightly discovery dropped it.
    if any(re.search(r'fact\s*sheet|factsheet', v) for v in variants):
        return 'fact_sheet'
    if any(re.search(r'presentation|corporate\s+deck', v) for v in variants):
        return 'presentation'
    if any(NON_REPORT_HINT.search(v) or _NEGATIVE_HINT.search(v) for v in variants):
        return 'other'
    # A name that says technical report keeps the fallback before the
    # technical page's own negatives (S-K 1300 summaries, "Treaty Creek
    # Technical Report", Tier One's "techrpt").
    if any(_TECH_REPORT_NAME.search(v) for v in variants):
        return 'technical_report'
    if any(_TECH_PAGE_NOT_A_REPORT.search(v) for v in variants):
        return 'other'
    return 'technical_report'

# Bounded on both sides: an unbounded (19|20)\d{2} pulled '2080' out of the
# filename '72080004-0-estrades-pea.pdf' and scored that document as newer
# than the release announcing it.
_YEAR = re.compile(r'(?<!\d)(19|20)\d{2}(?!\d)')

# Date forms the bare-year pattern cannot see, which left the vintage check
# blind: Copper Fox's 'van-dyke-ni-43-101-20210226-final-file.pdf' read as
# undated and auto-queued, five years old, against a 2026 release; Gold
# Terra's 'slr_20260312' and Heliostar's 'Report-23Jan-26' were unread the
# other way. Full dates, month-name dates with two- or four-digit years, and
# year/month upload folders ('/uploads/2025/06/') are read. Bare YYMMDD is
# not: 'M3PN-230328' in Liberty Gold's Black Pine FS filename is an M3 project
# number, not 28 March 2023.
_MONTH_NAME = (r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|'
               r'july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|'
               r'dec(?:ember)?)(?![a-z])')
_MONTH_NUMBER = {name: i for i, name in enumerate(
    ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'), 1)}
# (pattern, group order) most precise first; each match is blanked before the
# next pattern runs, so '2026-03-09' is one full date, not also a bare 2026.
_DATE_FORMS = [
    (re.compile(r'(?<!\d)((?:19|20)\d{2})[-_./]?(0[1-9]|1[0-2])[-_./]?'
                r'(0[1-9]|[12]\d|3[01])(?!\d)'), 'ymd'),
    (re.compile(r'(?<![a-z0-9])(\d{1,2})[\s_.-]?' + _MONTH_NAME
                + r'[\s_.,-]*(\d{4}|\d{2})(?![a-z0-9])', re.I), 'dmy'),
    (re.compile(r'(?<![a-z])' + _MONTH_NAME + r'[\s_.-]?(\d{1,2})[\s_.,-]+'
                r'(\d{4}|\d{2})(?![a-z0-9])', re.I), 'mdy'),
    (re.compile(r'(?<![a-z])' + _MONTH_NAME + r'[\s_.,-]*((?:19|20)\d{2})(?!\d)', re.I), 'my'),
    (re.compile(r'(?<!\d)((?:19|20)\d{2})[-_/](0[1-9]|1[0-2])(?!\d)'), 'ym'),
    (_YEAR, 'y'),
]


def _year(value: str) -> int:
    n = int(value)
    if n >= 100:
        return n
    return 2000 + n if n <= 50 else 1900 + n


def _document_dates(text: str) -> List[date]:
    """
    Every date a candidate's link text or URL path states, in any form read.

    Imprecise forms resolve to the LAST day they could mean — a bare 2025 is
    2025-12-31 — so the vintage gate never calls a document older than its
    name proves it to be.
    """
    text = (text or '').lower()
    found: List[date] = []
    for pattern, order in _DATE_FORMS:
        def _take(m, order=order):
            g = m.groups()
            try:
                if order == 'ymd':
                    found.append(date(int(g[0]), int(g[1]), int(g[2])))
                elif order == 'dmy':
                    found.append(date(_year(g[2]), _MONTH_NUMBER[g[1][:3]], int(g[0])))
                elif order == 'mdy':
                    found.append(date(_year(g[2]), _MONTH_NUMBER[g[0][:3]], int(g[1])))
                elif order in ('my', 'ym'):
                    y, mo = ((int(g[1]), _MONTH_NUMBER[g[0][:3]]) if order == 'my'
                             else (int(g[0]), int(g[1])))
                    found.append(date(y, mo, calendar.monthrange(y, mo)[1]))
                else:
                    found.append(date(int(m.group(0)), 12, 31))
            except (ValueError, KeyError):
                return m.group(0)
            return ' '
        text = pattern.sub(_take, text)
    return found


def years_in(text: str) -> List[int]:
    """Every year a candidate's link text or URL path states, in any form read."""
    return [d.year for d in _document_dates(text)]


def _dating_text(candidate: Dict) -> str:
    """
    Link text plus URL path — not the host. Hosts carry the year a site or
    bucket was set up, not a document date: Orosur's 2019 Anzá report lives
    on 'wp-orosur-2026.s3...', which read as 2026 and passed the vintage check.
    """
    url = candidate.get('url', '') or ''
    try:
        parsed = urlparse(url)
        location = f'{parsed.path} {parsed.query}'
    except Exception:
        location = url
    return f"{candidate.get('text', '') or ''} {location}"


def normalize_url(url: str) -> str:
    """Strip query/fragment and trailing slash so candidates dedupe cleanly."""
    try:
        p = urlparse(url)
        return urlunparse((p.scheme, p.netloc, p.path, '', '', '')).rstrip('/').lower()
    except Exception:
        return (url or '').rstrip('/').lower()


# Query parameters that vary without the file changing. Sites append ?v=090508
# style cache busters that differ per page render, so the same PDF arrives
# under a new URL on every visit — and everything downstream keys on the raw
# URL: DocumentProcessingJob.get_or_create, the discovery "Document already
# exists" check, and the hunter's rejected-URL set. The Cuprita 43-101 was
# ingested twice this way (?v=090508 and ?v=010903), and 1911 Gold's True
# North report twice more.
_VOLATILE_QUERY_PARAMS = {
    'v', 'ver', 'version', 't', 'ts', 'time', 'timestamp',
    'cache', 'nocache', 'cb', 'rev', '_',
}


def canonical_document_url(url: str) -> str:
    """
    The identity a document URL is stored and deduplicated under.

    Strips only the known cache-buster params and the fragment. Meaningful
    query params survive — download handlers like ?file=report.pdf or ?id=123
    are the whole address of the document, and normalize_url's strip-everything
    approach would merge distinct files. Malformed double-query URLs seen in
    the wild ('...pdf?v=011202?v=1733179390') collapse cleanly because the
    second '?' lands inside the first param's value, which is discarded with
    it.
    """
    from urllib.parse import parse_qsl, urlencode
    if not url:
        return ''
    try:
        p = urlparse(url)
        if not p.query:
            return urlunparse((p.scheme, p.netloc, p.path, p.params, '', ''))
        kept = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                if k.lower() not in _VOLATILE_QUERY_PARAMS]
        return urlunparse((p.scheme, p.netloc, p.path, p.params,
                           urlencode(kept), ''))
    except Exception:
        return url


# Rows fetched per variant lookup. One document has had at most two variant
# jobs (Cuprita); the cap only bounds a pathological prefix match.
_VARIANT_LOOKUP_ROWS = 50


def find_variant_job(url: str):
    """
    The DocumentProcessingJob holding this document under a cache-buster
    variant of its URL, when no job holds it under the URL itself; else None.

    Jobs made before the hunt keyed them canonically keep their raw URL: 97
    completed jobs on 2026-09-29, 91 of them '?v=...' (the rest bare tokens
    like '?100fyq', which canonical_document_url re-encodes as '?100fyq=').
    The hunt's get_or_create on the canonical URL misses those rows and
    ingests the document again: Goldstrike's SLR report (flag #119) is on file
    only as job 4363, '...TechRpt_Rev0.pdf?v=090508'. When a job exists under
    the exact URL this returns None, so get_or_create finds that row as it
    always has; new jobs are still keyed on the canonical URL.

    Among several variants (the Cuprita 43-101 was ingested as ?v=090508 and
    ?v=010903) a failed or cancelled one is taken last, then the newest: it
    holds what the path served most recently, and the hunt's age check
    (_report_job_conflict) still refuses it if it predates the release.
    """
    canonical = canonical_document_url(url)
    if not canonical:
        return None
    from core.models import DocumentProcessingJob

    if DocumentProcessingJob.objects.filter(url=canonical).exists():
        return None
    base = canonical.split('?', 1)[0]
    rows = [job for job in DocumentProcessingJob.objects.filter(url__startswith=base)
                                                        .order_by('-id')[:_VARIANT_LOOKUP_ROWS]
            if canonical_document_url(job.url) == canonical]
    if not rows:
        return None
    return min(rows, key=lambda job: (job.status in ('failed', 'cancelled'), -job.id))


def extract_candidates(html: str, base_url: str) -> List[Dict]:
    """
    Pull document links out of a page.

    Takes .pdf hrefs plus download-handler links whose text reads like a
    technical document. The existing crawler only accepts hrefs containing
    '.pdf', which silently misses every site that serves documents through a
    download route.
    """
    out = []
    try:
        soup = BeautifulSoup(html or '', 'html.parser')
    except Exception as e:
        logger.warning(f"[HUNT] Could not parse page {base_url}: {e}")
        return out

    for link in soup.find_all('a', href=True):
        href = (link.get('href') or '').strip()
        if not href or href.startswith(('#', 'mailto:', 'tel:', 'javascript:')):
            continue

        text = re.sub(r'\s+', ' ', link.get_text(strip=True) or '')[:300]
        is_pdf = '.pdf' in href.lower()
        is_download = bool(_DOWNLOAD_HREF.search(href)) and bool(_DOC_TEXT_HINT.search(text))
        if not (is_pdf or is_download):
            continue

        try:
            full_url = urljoin(base_url, href)
        except Exception:
            continue
        if not full_url.lower().startswith(('http://', 'https://')):
            continue

        out.append({
            'url': full_url,
            'text': text,
            'source_page': base_url,
            'is_pdf': is_pdf,
        })
    return out


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------

_TYPE_MATCH_PATTERNS = {
    # 'pre economic': Kootenay labels its La Cigarra report "Pre Economic
    # Assessment 43-101 Technical Report" (14.3MB), which failed a PEA flag.
    'pea': re.compile(r'preliminary\s+economic|pre[\s-]?economic|'
                      r'(?<![a-z0-9])pea(?![a-z0-9])', re.I),
    'pfs': re.compile(r'pre[\s-]?feasibility|(?<![a-z0-9])pfs(?![a-z0-9])', re.I),
    # Three lookbehinds, one per separator, so a prefeasibility study does not
    # satisfy a definitive feasibility target. Bare 'feasibility' matched
    # inside 'prefeasibility', which let a PFS document auto-queue against a
    # DFS announcement — and after that was guarded with (?<!pre)(?<!pre-),
    # the separator-collapsed haystack reopened it: _hit() also searches a
    # view where 'Pre-Feasibility-Study.pdf' reads 'pre feasibility study',
    # which neither lookbehind covered. (?<!pre ) closes that channel.
    'dfs': re.compile(r'(?<!pre)(?<!pre-)(?<!pre )feasibility|(?<![a-z0-9])dfs(?![a-z0-9])', re.I),
    'mre': re.compile(r'resource\s+estimate|mineral\s+reserve|(?<![a-z0-9])mre(?![a-z0-9])', re.I),
    'ni43101': re.compile(r'ni\s*43-?101|43-101|technical\s+report', re.I),
}


def score_candidate(candidate: Dict, target: HuntTarget) -> Dict:
    """
    Rank one candidate document against what the flag is looking for.

    Returns the candidate annotated with 'score' and 'score_reasons' so a
    reviewer can see why something ranked where it did rather than being handed
    an opaque number.
    """
    haystack = f"{candidate.get('text', '')} {candidate.get('url', '')}".lower()
    # Separator-normalized view of the same text. URLs join words with hyphens
    # and underscores, so a literal comparison misses what is plainly there:
    # the project 'loki flake' did not match
    # '...for-the-Loki-Flake-Graphite-Deposit.pdf' and that candidate was scored
    # "does not mention project 'loki flake'". Since a project match now gates
    # auto-queueing, the miss silently suppressed correct documents wherever the
    # link text was generic — and "Technical Report (PDF)" is very common link
    # text. Patterns are tried against both views and either may match.
    haystack_norm = re.sub(r'[^a-z0-9]+', ' ', haystack)

    def _hit(pattern) -> bool:
        return bool(pattern.search(haystack) or pattern.search(haystack_norm))

    score = 0
    reasons = []

    # The document must look like a technical report at all.
    if _hit(_DOC_TEXT_HINT):
        score += 20
        reasons.append('reads as a technical document (+20)')

    # Right project. The strongest signal available: a company publishes one
    # technical report per project, so the project name usually disambiguates.
    #
    # 'project_matched' gates auto-queueing, separately from the score. A full
    # match is the only thing that counts: a partial match on the first token,
    # or a flag with no project identified at all, leaves the decision to a
    # human. Roughly a third of huntable flags resolve no project, and for a
    # company with several technical reports there is then nothing to tell them
    # apart — the score alone would happily queue the wrong one.
    project_matched = False
    # Accent-folded on both sides (see _fold), and a name under 4 characters
    # ('pak', 'jd') must stand as a word — as a substring it is in 'package'.
    project_key = _collapse(target.project)
    haystack_folded = _collapse(haystack)

    def _mentions(key: str) -> bool:
        return bool(key) and bool(
            re.search(r'(?<![a-z0-9])' + re.escape(key) + r'(?![a-z0-9])', haystack_folded)
            if len(key) < 4 else key in haystack_folded)

    # The project's other names count as the project (b105): a document
    # titled for the El Domo deposit is Curipamba's report.
    alias_hit = None
    if project_key and not _mentions(project_key):
        alias_hit = next((a for a in getattr(target, 'project_aliases', None) or ()
                          if _mentions(_collapse(a))), None)
    if project_key and (alias_hit is not None or _mentions(project_key)):
        score += 40
        project_matched = True
        if alias_hit is None:
            reasons.append(f"project '{target.project}' matches (+40)")
        else:
            reasons.append(f"project '{target.project}' matches as '{alias_hit}' (+40)")
    elif target.project:
        # Partial match on the distinctive first token.
        first = project_key.split()[0] if project_key else ''
        if len(first) >= 5 and first in haystack_folded:
            score += 15
            reasons.append(f"partial project match on '{first}' (+15)")
        else:
            # We know which project this report covers and this document is not
            # it. Without this penalty a different project's report scores on
            # type, size and being linked from the announcement alone: Galway's
            # "ESTRADES - MRE 2024" reached 90 against a Clarence Stream flag,
            # over the auto-queue threshold, which would have put the wrong
            # project's report into the vector store unreviewed.
            score -= 25
            reasons.append(f"does not mention project '{target.project}' (-25)")

    # Right kind of report. Recorded as well as scored, because a type mismatch
    # means this is a different report from the one announced, and that must
    # block auto-queueing rather than merely cost points: a PEA announcement
    # queued last year's mineral resource estimate for the same project on
    # project and size alone.
    # Read once here: the filed-report relaxation below needs both, and the
    # vintage and announcement scoring further down use the same values.
    dates = _document_dates(_dating_text(candidate)) if target.release_date else []
    newest_date = max(dates) if dates else None
    from_announcement = bool(
        candidate.get('source_page') and target.news_url
        and normalize_url(candidate['source_page']) == normalize_url(target.news_url))

    type_matched = False
    type_pattern = _TYPE_MATCH_PATTERNS.get(target.report_type)
    if type_pattern and _hit(type_pattern):
        score += 25
        type_matched = True
        reasons.append(f'report type {target.report_type} matches (+25)')
    elif (target.category == CATEGORY_FILED
          and _hit(_TYPE_MATCH_PATTERNS['ni43101'])
          and not any(_hit(p) for name, p in _TYPE_MATCH_PATTERNS.items()
                      if name not in ('ni43101', target.report_type))
          # Evidence the file belongs to THIS filing. On filing day the site
          # often still carries only the project's previous generic
          # 'Technical Report', which names no type either; undated and not
          # linked from the release, it would take the relaxation, pass every
          # gate and close the flag on the wrong document (the b39 failure).
          # So: linked from the announcement, or a stated date within the
          # vintage window.
          and (from_announcement
               or (newest_date is not None and newest_date
                   >= target.release_date - timedelta(days=VINTAGE_SLACK_DAYS)))):
        # A release that files the report is filing a technical report, and
        # companies name the file that way whatever it contains: West Red
        # Lake's 'WRLG-Rowan-Technical-Report-July-2026.pdf' (10.1MB) for an
        # MRE filing, Awalé's 'Odienne-NI43101-TR' (25.5MB), Fortuna's Diamba
        # Sud FS behind "Technical Report" link text. All three sat in review
        # because the file did not repeat the study type. Only for filings,
        # and only when the file names no OTHER type — a PEA filing still
        # never takes the project's 'MRE-TR' file.
        score += 25
        type_matched = True
        reasons.append(f'technical report for a filed {target.report_type or "report"} (+25)')
    else:
        reasons.append(f'report type {target.report_type or "unknown"} not confirmed')

    # Right vintage. The report cannot predate the release that announced it,
    # allowing one year of slack for effective-date vs filing-date drift.
    #
    # 'vintage_blocked' also blocks auto-queueing. The -25 alone never did:
    # Laramide's 'NI-43-101-MRE-Update-Westmoreland-2025-F2.pdf' was queued
    # against a September 2026 filing on project, type and size, and Copper
    # Fox's 2021 Van Dyke report scored 80 even with the penalty. A document
    # whose newest stated date is more than VINTAGE_SLACK_DAYS before the
    # release is an older report. And for a release that is not itself a
    # filing, an undated document is not trusted either: the report is filed
    # up to 45 days after results, so what the site holds on the day is
    # usually the project's previous one — Outcrop's undated
    # '0723022_santa_ana_mineral_resource_estimate' sat behind its 2026-09-14
    # MRE announcement.
    vintage_blocked = False
    if target.release_date:
        if newest_date is not None:
            newest = newest_date.year
            release_year = target.release_date.year
            if newest >= release_year:
                score += 15
                reasons.append(f'dated {newest}, at or after the release (+15)')
            elif newest < release_year - 1:
                score -= 25
                reasons.append(f'dated {newest}, predates the release (-25)')
            if newest_date < target.release_date - timedelta(days=VINTAGE_SLACK_DAYS):
                vintage_blocked = True
                reasons.append(f'dated {newest_date:%Y-%m}: older than a report for this '
                               f'release, never auto-queued')
        elif target.category != CATEGORY_FILED:
            vintage_blocked = True
            reasons.append('undated, and the release does not file a report: '
                           'never auto-queued')

    # Found on the announcement page itself — strong, since a release that links
    # a document is almost always linking the one it is announcing.
    if from_announcement:
        score += 25
        reasons.append('linked from the announcement itself (+25)')

    # Wrong kind of document.
    is_negative = _hit(_NEGATIVE_HINT)
    if is_negative:
        score -= 35
        reasons.append('reads as a presentation/financial/news document (-35)')
    elif (target.category != CATEGORY_FILED and target.release_date
          and _names_day(haystack_norm, target.release_date)):
        # A results release's report is filed up to 45 days later; a file
        # carrying the release's own date is the release. Q2 Metals'
        # '2026-04-20-Cisco-MRE-vFINAL-1.pdf' (4.6MB, image-heavy) passed
        # every gate against the 2026-04-20 announcement and was ingested as
        # the Cisco technical report. Not applied to filings, whose report is
        # often dated the day it was filed.
        is_negative = True
        score -= 35
        reasons.append("carries the release's own date: the announcement, not the report (-35)")

    # A real technical report is megabytes; a summary or a placeholder is not.
    size_mb = candidate.get('size_mb')
    if size_mb is not None:
        if size_mb >= 5:
            score += 20
            reasons.append(f'{size_mb:.1f}MB, consistent with a full report (+20)')
        elif size_mb >= 1.5:
            score += 8
            reasons.append(f'{size_mb:.1f}MB (+8)')
        elif size_mb < TOO_SMALL_MB:
            score -= 20
            reasons.append(f'{size_mb:.1f}MB, too small for a technical report (-20)')

    if not candidate.get('is_pdf'):
        score -= 5
        reasons.append('not a direct PDF link (-5)')

    candidate = dict(candidate)
    candidate['score'] = score
    candidate['score_reasons'] = reasons
    candidate['project_matched'] = project_matched
    candidate['type_matched'] = type_matched
    candidate['is_negative'] = is_negative
    candidate['vintage_blocked'] = vintage_blocked
    # Latest date the link states (imprecise forms at their latest), '' when
    # it states none — kept so a reviewer and the backlog command can tell
    # "older" from merely "undated".
    candidate['newest_date'] = newest_date.isoformat() if newest_date else ''
    return candidate


def candidate_doubt(candidate: Dict) -> str:
    """
    Why a scored shortlist entry is unlikely to be the report, in the hunt's
    own terms, for the reviewer's page; '' when the hunt has no such doubt.
    The first that applies:

      'older'    dated well before the release (vintage_blocked with a date):
                 another, earlier report
      'news'     reads as a release, a presentation or a financial document,
                 or carries the release's own date (is_negative)
      'small'    under TOO_SMALL_MB: a release or a summary, not a report
      'unnamed'  nothing in its link text or address says technical report
                 (no _DOC_TEXT_HINT): an AIF, a newsletter, a charter

    The page greys such a row and says which; it can still be taken. The
    score orders the shortlist and a release's own PDF often tops it (it is
    linked from the announcement and named after the report it announces):
    on 2026-12-07 two were queued as NI 43-101s from the first row.

    Replayed that day over the 110 shortlist rows that had been taken as the
    report and processed: 'news' and 'small' fell on none, 'unnamed' on one
    (a provincial file number behind "full report is publicly available
    here"), 'older' on six a person had chosen.
    """
    if candidate.get('vintage_blocked') and candidate.get('newest_date'):
        return 'older'
    if candidate.get('is_negative'):
        return 'news'
    size_mb = candidate.get('size_mb')
    if size_mb is not None and size_mb < TOO_SMALL_MB:
        return 'small'
    haystack = f"{candidate.get('text', '')} {candidate.get('url', '')}".lower()
    if not (_DOC_TEXT_HINT.search(haystack)
            or _DOC_TEXT_HINT.search(re.sub(r'[^a-z0-9]+', ' ', haystack))):
        return 'unnamed'
    return ''


_MONTH_WORDS = {
    1: ('jan', 'january'), 2: ('feb', 'february'), 3: ('mar', 'march'),
    4: ('apr', 'april'), 5: ('may',), 6: ('jun', 'june'), 7: ('jul', 'july'),
    8: ('aug', 'august'), 9: ('sep', 'sept', 'september'), 10: ('oct', 'october'),
    11: ('nov', 'november'), 12: ('dec', 'december'),
}


def _names_day(text_norm: str, day) -> bool:
    """Whether separator-normalized text names this calendar date."""
    y, m, d = day.year, day.month, day.day
    forms = [f'{y} {m:02d} {d:02d}', f'{y}{m:02d}{d:02d}', f'{m:02d} {d:02d} {y}',
             f'{d:02d} {m:02d} {y}']
    for word in _MONTH_WORDS[m]:
        forms += [f'{word} {d} {y}', f'{word} {d:02d} {y}', f'{d} {word} {y}']
    return any(re.search(r'(?<![a-z0-9])' + re.escape(f) + r'(?![a-z0-9])', text_norm)
               for f in forms)


def is_auto_queueable(candidate: Dict) -> bool:
    """
    Whether a candidate may go to the GPU without a human looking at it.

    Four conditions, all required. Score alone was not enough — a document can
    reach the threshold on report type, file size and being linked from the
    announcement while belonging to a different project entirely, and the
    resulting chunks would answer questions in the mining assistant as though
    they described the project the release was about. The report type must
    match too, or a PEA announcement queues that project's older resource
    estimate. And a news release, presentation or financial statement is never
    the report, whatever it scores.
    """
    size_mb = candidate.get('size_mb')
    return (
        candidate.get('score', 0) >= AUTO_QUEUE_THRESHOLD
        and bool(candidate.get('project_matched'))
        and bool(candidate.get('type_matched'))
        # A document that reads as a news release, presentation or financial
        # statement is never the technical report, whatever it scores. This has
        # to disqualify rather than deduct: once separators are normalized, a
        # release's own PDF filename
        # ('ABA_NR-2026-11_ABA-Announces-Positive-Preliminary-Economic-
        # Assessment-for-the-Loki-Flake-Graphite-Deposit.pdf') contains the
        # project and the report type, so it matched both gates and still
        # cleared the threshold at 90 despite the -35.
        and not candidate.get('is_negative')
        # An older report of the right project and type is still the wrong
        # report, and so is an undated one before a results release's report
        # can exist. See 'vintage_blocked' in score_candidate.
        and not candidate.get('vintage_blocked')
        # And it must be report-sized, confirmed. The pattern gates above are
        # an arms race against naming conventions — this one is structural.
        and size_mb is not None
        and size_mb >= MIN_AUTO_QUEUE_SIZE_MB
    )


def pick_auto_queue_candidate(ranked: List[Dict], rejected_urls=()) -> Optional[Dict]:
    """
    The first candidate, in rank order, that may be queued unreviewed.

    Only the top-ranked candidate used to be tested: New Pacific's
    'Carangas_PEA_FINAL_3.pdf' (15.6MB, score 120) ranked second behind the
    0.7MB release PDF and sat in review. Candidates a reviewer cancelled
    before (rejected_urls, canonical form) are passed over.

    The walk stops at a higher-ranked candidate that looks like the report
    but whose size could not be read. That one may well be the report, and
    queueing the next one down would put, say, the project's previous report
    into the vector store ahead of it — so a human decides.
    """
    for cand in ranked:
        if canonical_document_url(cand.get('url', '')) in rejected_urls:
            continue
        if is_auto_queueable(cand):
            return cand
        if _awaits_size(cand):
            return None
    return None


def _awaits_size(cand: Dict) -> bool:
    """Passes every auto-queue gate but size, and its size could not be read."""
    return bool(cand.get('project_matched') and cand.get('type_matched')
                and not cand.get('is_negative') and not cand.get('vintage_blocked')
                and cand.get('size_mb') is None)


def held_for_size(ranked: List[Dict], rejected_urls=()) -> Optional[Dict]:
    """
    The candidate pick_auto_queue_candidate stopped at for want of a size,
    or None when its walk ended any other way.

    core.report_decisions refuses a Jev pick of any other candidate on such a
    shortlist: the walk stopped so a person decides whether this one is the
    report, and a model preferring a lower-ranked file does not settle that.
    """
    for cand in ranked:
        if canonical_document_url(cand.get('url', '')) in rejected_urls:
            continue
        if is_auto_queueable(cand):
            return None
        if _awaits_size(cand):
            return cand
    return None


# Per-host verdict cache for the SSRF gate. is_safe_url resolves DNS by
# default, and rank_candidates gates every raw candidate — one Galway hunt
# produced 149 candidates spread across two hostnames, shared by every flag of
# the company, which meant hundreds of blocking DNS lookups for two answers.
# Scheme+host is the right key: the private-IP and metadata checks depend on
# nothing else, and a poisoned path cannot change the verdict. A verdict lives
# _SAFE_HOST_TTL_S: the worker process runs for days, and a host whose record
# moved to a private address kept its old 'safe' answer for all of them.
# (2026-10-24)
_SAFE_HOST_CACHE: Dict[str, Tuple[bool, float]] = {}  # key -> (verdict, expires_at)
_SAFE_HOST_CACHE_MAX = 512
_SAFE_HOST_TTL_S = 600


def is_safe_candidate_url(url: str) -> bool:
    """
    SSRF gate for any URL scraped off a page before we make a request to it.

    These URLs come from third-party HTML, so they are attacker-influenced in
    the ordinary sense: a compromised or hostile investor-relations page can
    link anywhere, including cloud metadata endpoints and internal services.
    Django's checker is imported lazily so this module stays importable outside
    a configured Django process.
    """
    try:
        parsed = urlparse(url or '')
        cache_key = f'{parsed.scheme}://{(parsed.hostname or "").lower()}'
    except Exception:
        return False
    if not parsed.hostname:
        return False

    cached = _SAFE_HOST_CACHE.get(cache_key)
    if cached is not None and cached[1] > time.monotonic():
        return cached[0]

    try:
        from core.security_utils import is_safe_url
    except Exception:  # pragma: no cover - only outside Django
        logger.warning('[HUNT] SSRF checker unavailable; refusing %s', url[:80])
        return False
    try:
        ok, _reason = is_safe_url(url)
        verdict = bool(ok)
    except Exception:
        verdict = False

    if len(_SAFE_HOST_CACHE) >= _SAFE_HOST_CACHE_MAX:
        _SAFE_HOST_CACHE.clear()  # crude, but a hunt never nears this many hosts
    _SAFE_HOST_CACHE[cache_key] = (verdict, time.monotonic() + _SAFE_HOST_TTL_S)
    return verdict


_MAX_SIZE_REDIRECTS = 5
_SIZE_HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; GoldVentureBot/1.0)'}


def _positive_mb(value) -> Optional[float]:
    """A byte count header as MB; zero and garbage are unknown, not tiny."""
    value = (value or '').strip()
    if value.isdigit() and int(value) > 0:
        return int(value) / (1024 * 1024)
    return None


def _ranged_get_size_mb(url: str, timeout: int) -> Optional[float]:
    """
    Size from a one-byte ranged GET, for servers whose HEAD says nothing.

    Streamed and closed unread: a server that ignores Range answers 200 with
    the full Content-Length, and the body is never downloaded.
    """
    try:
        with requests.get(url, timeout=timeout, allow_redirects=False, stream=True,
                          headers={**_SIZE_HEADERS, 'Range': 'bytes=0-0'}) as resp:
            if resp.status_code == 206:
                return _positive_mb(resp.headers.get('Content-Range', '').rpartition('/')[2])
            if resp.status_code == 200:
                return _positive_mb(resp.headers.get('Content-Length'))
    except Exception:
        return None
    return None


def head_size_mb(url: str, timeout: int = 12) -> Optional[float]:
    """
    Content-Length via HEAD, used to separate full reports from summaries.

    Cheap relative to a browser fetch, but still a network round trip, so the
    caller only runs it on candidates that already scored well.

    Redirects are followed by hand, up to five, and every hop is SSRF-checked
    before it is dialled. This is a request to an address taken from a
    scraped page: it once ran unchecked with allow_redirects=True, so a link
    or a redirect from one could point at an internal host. It then refused
    redirects outright — and since auto-queue needs a confirmed size, every
    report behind one was blocked for good: 26 'size unconfirmed' refusals
    from 2026-09-14, about 12 of them genuine (Nisk MRE, Tincorp, La Parrilla,
    Copalquin; Squarespace serves every file through a /s/ redirect).

    A missing or zero Content-Length (Liberty Gold's Black Pine FS answered
    0) is unknown, not tiny, and so is a HEAD the server refuses; both fall
    back to a one-byte ranged GET.
    """
    current = url
    for _hop in range(_MAX_SIZE_REDIRECTS + 1):
        if not is_safe_candidate_url(current):
            return None
        try:
            resp = requests.head(current, timeout=timeout, allow_redirects=False,
                                 headers=_SIZE_HEADERS)
        except Exception:
            return None
        # A redirect's own Content-Length is the stub's few bytes, not the
        # report's — returning it once gave a real 20MB report behind a www
        # redirect the "-20 too small" penalty. Follow it instead.
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get('Location')
            if not location:
                return None
            current = urljoin(current, location)
            continue
        if 200 <= resp.status_code < 300:
            size = _positive_mb(resp.headers.get('Content-Length'))
            if size is not None:
                return size
            return _ranged_get_size_mb(current, timeout)
        if resp.status_code in (403, 405, 501):
            return _ranged_get_size_mb(current, timeout)
        return None
    return None


# Ceiling on what discovery sends to the GPU unreviewed. Scottie's 178MB
# assessment report ran 2,995 chunks and 3,783 s of GPU (~$1.65, more than a
# normal night) on 2026-09-07; the largest genuine reports on file are 56MB
# (Shovelnose PEA), 51MB (La Libertad) and 45MB (Labola). A bigger file may
# still be a report, so it is held for review rather than refused.
MAX_DISCOVERY_SIZE_MB = 100

# Refusal reasons that start with this are documents a person should look at
# (possibly a report, but not one to queue unseen) rather than plain junk. The
# discovery task collects them into its result as well as logging them.
REVIEW_PREFIX = 'held for review: '

# The size-ceiling hold, told apart from the other holds because the discovery
# walk must stop at it. Candidates are tried newest first, so an oversized
# file is that subtype's newest; moving on queued the older, superseded report
# behind it to the GPU on the same visit, and every later visit held the
# newest again and stopped at the older one already on file. An off-domain
# or historic-folder hold is a different company's or an old document, so the
# walk still moves past those.
OVERSIZE_PREFIX = f'{REVIEW_PREFIX}too large: '

# Shared document hosts that serve a company's own files from a host that is
# not the company's domain. Every off-domain host among the 135 documents
# discovery queued 2026-09-05..27 was one of these, except the two wrong ones:
# www.gov.nl.ca (a Nalcor gas-well report filed under Metals Creek, 646
# chunks) and www.heliostarmetals.com (Heliostar's Ana Paula PEA, found on
# Minaurum's site).
_DOCUMENT_CDN_SUFFIXES = (
    'amazonaws.com', 'cloudfront.net', 'digitaloceanspaces.com',
    'website-files.com', 'cdn-website.com', 'q4cdn.com', 'adnetcms.com',
    'supabase.co', 'filesusr.com', 'wixstatic.com', 'squarespace-cdn.com',
    'squarespace.com', 'b-cdn.net', 'storage.googleapis.com',
    'blob.core.windows.net', 'ctfassets.net',
)


def _registrable_domain(host: str) -> str:
    """'www.gov.nl.ca' -> 'gov.nl.ca'; 'ir.example.com' -> 'example.com'."""
    parts = (host or '').lower().strip('.').split('.')
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in (
            'com', 'co', 'net', 'org', 'gov', 'gc', 'ac', 'edu',
            'on', 'bc', 'ab', 'qc', 'nl', 'ns', 'nb', 'mb', 'sk'):
        return '.'.join(parts[-3:])
    return '.'.join(parts[-2:])


def is_company_hosted(url: str, company_website: str) -> bool:
    """
    Whether a document URL is served by the company itself: its own domain, a
    subdomain of it, a shared document CDN, or a host carrying the company's
    domain label ('wp-sitkagold-2024.s3...' for sitkagoldcorp.com is caught by
    the CDN list; the label covers CDNs not listed). No website to compare
    against means nothing to check, so True.
    """
    host = (urlparse(url or '').hostname or '').lower()
    site = company_website or ''
    if site and '://' not in site:
        site = 'https://' + site
    site_host = (urlparse(site).hostname or '').lower()
    if not host or not site_host:
        return True
    if _registrable_domain(host) == _registrable_domain(site_host):
        return True
    if any(host == s or host.endswith('.' + s) for s in _DOCUMENT_CDN_SUFFIXES):
        return True
    label = re.sub(r'[^a-z0-9]', '', _registrable_domain(site_host).split('.')[0])
    return len(label) >= 5 and label in re.sub(r'[^a-z0-9]', '', host)


def check_discovered_document(url: str, link_text: str = '',
                              company_website: str = '') -> tuple:
    """
    Gate for a document found by site-wide discovery, where there is no
    announcement to score against.

    The hunter scores candidates against a HuntTarget built from a news
    release; discovery has no release, so the anchored scoring cannot apply.
    What transfers are the two structural checks the supervised hunts proved
    out: a document that reads as an announcement, presentation or financial
    statement is never a technical report, and a technical report is
    megabytes — every wrong auto-queue across four supervised incidents was an
    announcement PDF under 2MB while the real reports ran 10-30MB.

    Discovery's own junk added four more checks: figure/map/ESG/assessment
    names (NON_REPORT_HINT), assessment and historic-report folders, a host
    that is not the company's, and a size ceiling. The last three are held
    for review (reason starts with REVIEW_PREFIX), not dismissed as junk.

    Returns (ok, reason). On ok=True the reason carries the confirmed size so
    the caller can log it; on False it says which check refused and why, so a
    skipped document is a log line rather than a silent drop.
    """
    from urllib.parse import unquote

    parsed = urlparse(url or '')
    path = unquote(parsed.path or '')
    basename = path.rsplit('/', 1)[-1]
    folders = path[:len(path) - len(basename)]
    # The document's own name: link text, filename and query string (download
    # handlers carry the filename there). Folder names are judged separately.
    own = f'{link_text or ""} {basename} {unquote(parsed.query or "")}'.lower()

    def _hit(pattern, text) -> bool:
        return bool(pattern.search(text)
                    or pattern.search(re.sub(r'[^a-z0-9]+', ' ', text)))

    if _hit(_NEGATIVE_HINT, own):
        return False, 'reads as an announcement/presentation/financial document'
    if _hit(NON_REPORT_HINT, own):
        return False, 'reads as a figure, map, ESG, policy or assessment file'
    folder_text = folders.lower()
    if _hit(_NEGATIVE_HINT, folder_text) and (
            _hit(_NEWS_MARKER, folder_text) or not _hit(_DOC_TEXT_HINT, own)):
        return False, 'filed under an announcement/presentation/financial folder'
    if _REVIEW_FOLDER.search(folder_text):
        return False, f'{REVIEW_PREFIX}filed under an assessment/historic-reports folder'
    if not is_company_hosted(url, company_website):
        return False, (f'{REVIEW_PREFIX}hosted on {parsed.hostname}, not the '
                       f"company's domain or a document CDN")

    size_mb = head_size_mb(url)
    if size_mb is None:
        return False, 'size unconfirmed (HEAD refused, redirected, or unsafe URL)'
    if size_mb < MIN_AUTO_QUEUE_SIZE_MB:
        return False, f'{size_mb:.1f}MB is below the {MIN_AUTO_QUEUE_SIZE_MB}MB report floor'
    if size_mb > MAX_DISCOVERY_SIZE_MB:
        return False, (f'{OVERSIZE_PREFIX}{size_mb:.1f}MB is over the '
                       f'{MAX_DISCOVERY_SIZE_MB}MB discovery ceiling')
    return True, f'{size_mb:.1f}MB confirmed'


# --------------------------------------------------------------------------
# Crawling
# --------------------------------------------------------------------------

# Where technical reports live on a mining IR site. Ordered by hit rate.
_TECH_PAGE_PATTERNS = [
    '/technical-reports/',
    '/technical-documents/',
    '/ni-43-101/',
    '/43-101/',
    '/reports/',
    '/investors/technical-reports/',
    '/investors/reports/',
    '/investor-relations/technical-reports/',
    '/investor-relations/reports/',
    '/projects/',
]

# crawl4ai defaults page_timeout to 60s, which costs a full minute per dead URL
# pattern. Most of the patterns above miss on any given site, so the default
# turns a speculative sweep into minutes of wall clock for nothing.
_PAGE_TIMEOUT_MS = 25000

# Hard ceiling on pages fetched per company, so one site with a large project
# tree cannot monopolise the scrape queue.
_MAX_PAGES_PER_COMPANY = 14


async def _fetch(crawler, url: str, config) -> Optional[str]:
    """Fetch one page, returning HTML or None. Never raises.

    Gated by the SSRF check: the URLs here are stored release links, company
    websites and pages discovered off them, and Playwright dials whatever it
    is given. financial_hunter shares this helper. (2026-10-24)
    """
    try:
        if not is_safe_candidate_url(url):
            logger.info('[HUNT] refusing to navigate to %s', (url or '')[:120])
            return None
        result = await crawler.arun(url=url, config=config)
        if result and getattr(result, 'success', False):
            return result.html
    except Exception as e:
        logger.debug(f"[HUNT] fetch failed {url}: {e}")
    return None


def _discover_tech_pages(home_html: str, base_url: str, project: str) -> List[str]:
    """
    Find on-site pages likely to hold technical documents.

    Pages whose link text or href mentions the flag's project are returned
    first: a company with fifteen project pages should have the relevant one
    crawled before the ceiling is reached.
    """
    prioritized, general = [], []
    try:
        soup = BeautifulSoup(home_html or '', 'html.parser')
    except Exception:
        return []

    # Compare hosts with the www. prefix stripped: a company stored as
    # example.com whose links are absolute www.example.com URLs (very common)
    # otherwise discovers ZERO tech pages
    host = urlparse(base_url).netloc.lower().removeprefix('www.')
    for link in soup.find_all('a', href=True):
        href = (link.get('href') or '').strip()
        text = (link.get_text(strip=True) or '').lower()
        blob = f'{href.lower()} {text}'
        if not any(kw in blob for kw in
                   ('technical', 'report', '43-101', 'project', 'document', 'resource')):
            continue
        try:
            full = urljoin(base_url, href)
        except Exception:
            continue
        if urlparse(full).netloc.lower().removeprefix('www.') != host:
            continue
        # Compare with separators collapsed: the project is stored normalized
        # ("loki flake") while hrefs write it "loki-flake", so a literal
        # substring test never prioritized the hyphenated project URL — and
        # prioritization is the whole point, since the page budget can run out
        # before an unprioritized project page is reached. Both sides are
        # collapsed, so the accented 'são jorge' finds '/projects/sao-jorge/'.
        if project and _collapse(project) in _collapse(blob):
            prioritized.append(full)
        else:
            general.append(full)

    ordered, seen = [], set()
    for u in prioritized + general:
        key = normalize_url(u)
        if key not in seen:
            seen.add(key)
            ordered.append(u)
    return ordered


async def gather_company_candidates(website: str, targets: List[HuntTarget]) -> Dict[int, List[Dict]]:
    """
    Collect candidate documents for every flag belonging to one company.

    Two stages. First each flag's own announcement page, because a release that
    links a PDF is almost certainly linking the report it announces. Then the
    company's technical and project pages, shared across all of that company's
    flags — which is the whole reason hunts are batched per company rather than
    run per flag.
    """
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

    per_flag: Dict[int, List[Dict]] = {t.flag_id: [] for t in targets}
    if not website:
        return per_flag

    browser_config = BrowserConfig(headless=True, verbose=False)
    crawler_config = CrawlerRunConfig(cache_mode="bypass", page_timeout=_PAGE_TIMEOUT_MS)
    pages_fetched = 0

    async with AsyncWebCrawler(config=browser_config) as crawler:
        # Stage 1 — each announcement page.
        for target in targets:
            if not target.news_url or target.news_url.lower().endswith('.pdf'):
                continue
            if pages_fetched >= _MAX_PAGES_PER_COMPANY:
                break
            html = await _fetch(crawler, target.news_url, crawler_config)
            pages_fetched += 1
            if html:
                found = extract_candidates(html, target.news_url)
                per_flag[target.flag_id].extend(found)
                logger.info(f"[HUNT] {target.company_name}: {len(found)} candidate(s) on the release page")

        # Stage 2 — company technical/project pages, shared by all flags here.
        shared: List[Dict] = []
        project_hint = next((t.project for t in targets if t.project), '')
        home_html = None
        if pages_fetched < _MAX_PAGES_PER_COMPANY:
            home_html = await _fetch(crawler, website, crawler_config)
            pages_fetched += 1

        page_urls: List[str] = []
        if home_html:
            page_urls.extend(_discover_tech_pages(home_html, website, project_hint))
        # Fall back to the conventional paths when the homepage yields nothing.
        page_urls.extend(urljoin(website.rstrip('/') + '/', p.lstrip('/'))
                         for p in _TECH_PAGE_PATTERNS)

        seen_pages = set()
        for page_url in page_urls:
            if pages_fetched >= _MAX_PAGES_PER_COMPANY:
                break
            key = normalize_url(page_url)
            if key in seen_pages:
                continue
            seen_pages.add(key)
            html = await _fetch(crawler, page_url, crawler_config)
            pages_fetched += 1
            if html:
                shared.extend(extract_candidates(html, page_url))

        if shared and targets:
            logger.info(f"[HUNT] {targets[0].company_name}: {len(shared)} candidate(s) "
                        f"across {len(seen_pages)} site page(s)")
        for target in targets:
            per_flag[target.flag_id].extend(shared)

    return per_flag


def rank_candidates(raw: List[Dict], target: HuntTarget, top_n: int = 5) -> List[Dict]:
    """
    Score, deduplicate and rank candidates for one flag.

    Size is fetched for the leaders and for every candidate that already
    passes the project, type, document-kind and vintage gates — not for the
    rest: a HEAD per candidate would multiply the network cost of a hunt (one
    Galway hunt had 149 candidates). Leaders alone was too few, because
    auto-queue needs a confirmed size and ranks 4-5 never got one:
    Goldstrike's correct report sat at rank 4.
    """
    deduped, seen = [], set()
    for cand in raw:
        key = normalize_url(cand.get('url', ''))
        if not key or key in seen:
            continue
        # SSRF-gate before a candidate can occupy a slot, be fetched for its
        # size, be shown to a reviewer as a one-click submit, or be queued.
        # The caller checks again before storing; this keeps unsafe URLs out of
        # the ranking altogether rather than relying on that single point.
        if not is_safe_candidate_url(cand.get('url', '')):
            continue
        seen.add(key)
        deduped.append(cand)

    scored = sorted((score_candidate(c, target) for c in deduped),
                    key=lambda c: c['score'], reverse=True)

    # Refine with a size check, then re-sort.
    checked = 0
    for rank, cand in enumerate(scored):
        gate_ready = (cand.get('project_matched') and cand.get('type_matched')
                      and not cand.get('is_negative') and not cand.get('vintage_blocked'))
        if not (gate_ready or (rank < 3 and cand['score'] > 0)):
            continue
        if checked >= _MAX_SIZE_CHECKS:
            break
        checked += 1
        size = head_size_mb(cand['url'])
        if size is not None:
            cand['size_mb'] = round(size, 2)
            refreshed = score_candidate(cand, target)
            cand['score'] = refreshed['score']
            cand['score_reasons'] = refreshed['score_reasons']
    scored.sort(key=lambda c: c['score'], reverse=True)
    return scored[:top_n]


# Upper bound on size requests per flag. Gate-passing candidates are few — a
# company publishes about one report per project and type, and older ones fail
# the vintage gate — so this only guards against a pathological page.
_MAX_SIZE_CHECKS = 10

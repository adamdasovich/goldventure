"""
Claude-powered validation for scraped company data.

This module uses Claude to intelligently filter and validate scraped data,
handling edge cases that rule-based systems miss.
"""

import os
import re
import json
import asyncio
import logging
import anthropic
from typing import Dict, List, Optional, Tuple
from django.conf import settings

from core.api_utils import extract_url_slug
from core.project_linking import strip_accents

logger = logging.getLogger(__name__)


# ============================================================================
# PROJECT WRITE RULES
#
# Five code paths create Project rows: the onboarding view, the
# onboard_company command, the verifier below, extract_resources and the
# hybrid document processor. Until 2026-09-28 each had its own idea of what a
# commodity code, a stage and "the same project" were:
#   - four different matching rules (exact case-sensitive name, iexact, token
#     equality, and within-one-scrape only), so every duplicate cleanup was
#     undone by the next scrape that spelled a name differently;
#   - commodity codes that are not Project.COMMODITY_TYPES keys ('ree' 8
#     rows, 'pgm' 5, 'base metals' 2, 'moly' 1), which the companies filter
#     never matches;
#   - stages that are not PROJECT_STAGES keys ('exploration' on 500 rows) and
#     the literal country 'Unknown' (36 rows).
# Every writer now goes through these helpers. None of them invents a value:
# when the input gives no signal they return '' and the field stays blank.
# ============================================================================

# Spellings and legacy codes for the model's commodity keys. The keys
# themselves are accepted as-is (with '_' read as a space).
_COMMODITY_ALIASES = {
    'rare earth': 'rare_earths', 'rare earths': 'rare_earths',
    'rare earth elements': 'rare_earths', 'ree': 'rare_earths',
    'rees': 'rare_earths', 'treo': 'rare_earths',
    'pgm': 'platinum', 'pgms': 'platinum', 'pge': 'platinum', 'pges': 'platinum',
    'platinum group metals': 'platinum', 'platinum group elements': 'platinum',
    'moly': 'molybdenum',
    'base metal': 'multi_metal', 'base metals': 'multi_metal',
    'polymetallic': 'multi_metal', 'poly metallic': 'multi_metal',
    'multi metal': 'multi_metal', 'multimetal': 'multi_metal',
    'multi metals': 'multi_metal', 'multi commodity': 'multi_metal',
    'iron': 'iron_ore', 'magnetite': 'iron_ore', 'rare metals': 'other',
}

# Element symbols, trusted only when they are the whole value ("Cu"), never as
# a word inside a longer one -- "Gold Co" is not cobalt.
_COMMODITY_SYMBOLS = {
    'au': 'gold', 'ag': 'silver', 'cu': 'copper', 'zn': 'zinc', 'pb': 'lead',
    'ni': 'nickel', 'li': 'lithium', 'co': 'cobalt', 'u': 'uranium',
    'u3o8': 'uranium', 'sn': 'tin', 'w': 'tungsten', 'v': 'vanadium',
    'mo': 'molybdenum', 'sb': 'antimony', 'nb': 'niobium', 'ta': 'tantalum',
    'mn': 'manganese', 'pt': 'platinum', 'pd': 'palladium', 'fe': 'iron_ore',
}

# Real commodities the model has no key for. These are 'other' -- a statement
# of fact -- whereas an unrecognised string ('unknown', 'n/a') becomes ''.
_OTHER_COMMODITIES = {
    'potash', 'phosphate', 'diamond', 'diamonds', 'coal', 'metallurgical coal',
    'gypsum', 'helium', 'fluorspar', 'fluorite', 'silica', 'frac sand',
    'magnesium', 'magnesite', 'bismuth', 'germanium', 'gallium', 'indium',
    'scandium', 'beryllium', 'cesium', 'caesium', 'rubidium', 'titanium',
    'chromite', 'chromium', 'barite', 'boron', 'borates', 'kaolin',
    'limestone', 'zeolite', 'industrial minerals', 'gemstones', 'jade',
    'hydrogen', 'natural hydrogen', 'hafnium', 'zirconium', 'zircon',
    'tellurium', 'selenium', 'rhenium', 'feldspar', 'mica', 'talc',
}


def _model_keys(attr: str) -> set:
    # Imported lazily: core.models must not be pulled in at module import.
    from core.models import Project
    return {key for key, _ in getattr(Project, attr)}


def _fold_key(value: str) -> str:
    return re.sub(r'[\s_\-]+', ' ', (value or '').strip().lower()).strip(' .')


def normalize_commodity(value) -> str:
    """A Project.COMMODITY_TYPES key for free text or a legacy code, or ''.

    Compound values ("Gold-Copper", "gold, silver") resolve to the metal named
    first, which is how the industry orders a project's metals.
    """
    text = _fold_key(str(value or ''))
    if not text:
        return ''
    keys = _model_keys('COMMODITY_TYPES')
    lookup = {k.replace('_', ' '): k for k in keys}
    lookup.update(_COMMODITY_ALIASES)

    def resolve(candidate):
        candidate = candidate.strip()
        if candidate in lookup:
            return lookup[candidate]
        if candidate in _OTHER_COMMODITIES:
            return 'other'
        return ''

    hit = resolve(text) or _COMMODITY_SYMBOLS.get(text.replace(' ', ''), '')
    if hit:
        return hit
    # A value made only of symbols ("Au-Ag", "Cu, Au") is a compound too.
    # Report mineral types use this form, and it came out '' (review of b58).
    tokens = [t for t in re.split(r'[\s,/&+;()]+|\band\b', text) if t]
    if tokens and all(t in _COMMODITY_SYMBOLS for t in tokens):
        return _COMMODITY_SYMBOLS[tokens[0]]
    for part in re.split(r'[,/&+;()]|\band\b', text):
        hit = resolve(part)
        if hit:
            return hit
    words = text.split()
    # Two-word names first ("rare earth", "iron ore"), then single words.
    for i in range(len(words) - 1):
        hit = resolve(f'{words[i]} {words[i + 1]}')
        if hit:
            return hit
    for word in words:
        hit = resolve(word)
        if hit:
            return hit
    return ''


_STAGE_ALIASES = {
    'early exploration': 'early_exploration', 'early stage': 'early_exploration',
    'early stage exploration': 'early_exploration',
    'advanced exploration': 'advanced_exploration',
    'grassroots exploration': 'grassroots', 'greenfield': 'grassroots',
    'greenfields': 'grassroots',
    'resource definition': 'resource', 'resource stage': 'resource',
    'preliminary economic assessment': 'pea', 'scoping': 'pea',
    'pre feasibility': 'pfs', 'prefeasibility': 'pfs',
    'feasibility': 'fs', 'feasibility study': 'fs', 'dfs': 'fs', 'bfs': 'fs',
    'construction': 'development', 'operation': 'production',
    'operating': 'production', 'producing': 'production',
    'producer': 'production', 'care and maintenance': 'care_maintenance',
    'care & maintenance': 'care_maintenance',
}


def stage_key_from_text(value) -> str:
    """The PROJECT_STAGES key a source states, or '' when it states none.

    Bare 'exploration' maps to '' on purpose: it does not say which of the
    three exploration stages applies, and writing it verbatim is how 500 rows
    came to hold a value the stage filter and badges do not know. What a
    blank becomes on save is the model's decision, not this function's.
    """
    text = _fold_key(str(value or ''))
    if not text:
        return ''
    keys = _model_keys('PROJECT_STAGES')
    lookup = {k.replace('_', ' '): k for k in keys}
    lookup.update(_STAGE_ALIASES)
    return lookup.get(text, '')


def infer_project_stage_from_name(name: str, default: str = 'early_exploration') -> str:
    """Stage implied by a project NAME, else `default`.

    'mine' and 'mill' are deliberately not production signals. Juniors
    explore old mines and name projects after them, and on 2026-09-28 most of
    the 41 production-stage projects were explorers tagged that way:
    Coppermine River, Miller Gold, Mine Centre, Atlanta Gold Mine, Kay Mine,
    Scottie Gold Mine. Only words that describe current activity count.
    """
    name_lower = (name or '').lower()

    def has(*words):
        return any(
            re.search(r'(?<![a-z0-9])' + re.escape(w) + r'(?![a-z0-9])', name_lower)
            for w in words
        )

    if has('operation', 'operations', 'operating', 'producer', 'producing', 'in production'):
        return 'production'
    if has('development', 'construction'):
        return 'development'
    if has('permitting', 'permitted'):
        return 'permitting'
    # PFS before FS: 'pre-feasibility' contains 'feasibility'.
    if has('pfs', 'pre-feasibility', 'prefeasibility'):
        return 'pfs'
    if has('feasibility', 'fs', 'dfs', 'bfs'):
        return 'fs'
    if has('pea', 'preliminary economic'):
        return 'pea'
    if has('resource', 'deposit'):
        return 'resource'
    if has('advanced', 'drill', 'drilling'):
        return 'advanced_exploration'
    if has('grassroots', 'greenfield', 'greenfields', 'early stage', 'early-stage'):
        return 'grassroots'
    return default


# "(30% interest)", "(100% owned)", "(option to earn 70%)": ownership notes,
# not part of the name. Left on, the '%' tripped the scraper's assay filter
# and dropped "Pickle Crow (30% interest)" entirely.
_OWNERSHIP_PAREN = re.compile(
    r'\s*\((?=[^)]*(?:\d\s*%|\binterest\b|\bowned\b|\boption\b|\bearn[- ]?in\b|'
    r'\bjoint venture\b|\bjv\b|\broyalty\b|\bnsr\b))[^)]*\)',
    re.IGNORECASE,
)
# Suffixes that page markup glues to the name: "TahuehuetoMine",
# "Prospect MountainMine Complex", "JohnsonCamp Mine" are all stored rows.
_GLUED_SUFFIX = re.compile(r'(?<=[a-z])(?=(?:Mine|Project|Property|Deposit|Complex|Camp)\b)')


def tidy_project_name(name: str) -> Tuple[str, str]:
    """(clean name, country implied by a trailing ", <place>" or '').

    "Klow Property, British Columbia" -> ("Klow Property", "Canada"). A
    trailing part that is not a recognisable place is left on the name.
    """
    text = _OWNERSHIP_PAREN.sub('', name or '')
    text = _GLUED_SUFFIX.sub(' ', text)
    text = re.sub(r'\s+', ' ', text).strip(' ,;:-–—')
    location = ''
    if ',' in text:
        head, _, tail = text.partition(',')
        # Imported lazily: company_scraper pulls in crawl4ai at module level.
        from mcp_servers.company_scraper import normalize_country
        country = normalize_country(tail, keep_unknown=False)
        if country and head.strip():
            text, location = head.strip(), country
    return text, location


# Structural signs that a string names a feature of a project or a page
# element rather than a project. From the 2026-09-28 survey, where the scraper
# and verifier stored 'District Drill Targets', 'Project 3D Animations' and
# 'Miner Mountain Zones'.
_NOT_A_PROJECT = [
    (re.compile(r'\btargets?\b', re.I), 'names drill targets'),
    (re.compile(r'\bzones\b|\bshowings\b|\banomal(?:y|ies)\b', re.I), 'names zones on a property'),
    (re.compile(r'\bdrill(?:ing)?\s+(?:results?|program(?:me)?|highlights|holes?|intercepts?)\b', re.I),
     'names a drill program'),
    # Plural only for photo/image/figure: "Figure Lake" is a real place name.
    (re.compile(r'\b(?:animations?|videos?|3d|photos|images|figures|renderings?|gallery|webinars?)\b', re.I),
     'names media'),
]
# Districts that are neither a project nor in company_scraper's region table.
_DISTRICTS = {'james bay', 'eeyou istchee', 'eeyou istchee james bay', 'sudbury basin'}
# Group labels ("Nevada Gold Projects") and bare regions ("James Bay") are
# checked only in strict mode: "Uravan Properties" is a real stored project,
# so the scraper keeps plurals, but the verifier adds without a human looking.
_GROUP_LABEL = re.compile(r'\b(?:projects|properties|assets|portfolio|claims\s+group)\s*$', re.I)


def project_name_rejection_reason(name: str, company_name: str = '', people=(),
                                  strict: bool = False) -> str:
    """Why `name` is not a project, or '' when it passes."""
    text = (name or '').strip()
    if len(text) < 3 or not re.search(r'[A-Za-z]{2,}', text):
        return 'too short'
    for pattern, reason in _NOT_A_PROJECT:
        if pattern.search(text):
            return reason
    folded = _fold_key(text)
    for person in people or ():
        if person and _fold_key(person) == folded:
            return 'is a person on the team page'
    if company_name and _fold_key(company_name) == folded:
        return 'is the company name'
    if strict:
        if _GROUP_LABEL.search(text):
            return 'is a group label, not one project'
        from mcp_servers.company_scraper import normalize_country
        if normalize_country(text, keep_unknown=False) and len(text.split()) <= 3 and \
                not re.search(r'\b(project|property|deposit|mine|claims?|prospect)\b', text, re.I):
            return 'is a place, not a project'
        if folded in _DISTRICTS:
            return 'is a mining district, not a project'
    return ''


def _fold(text: str) -> str:
    """Accents stripped: 'Anzá' -> 'Anza'. Case is left alone, because
    tidy_project_name reads capitals ('TahuehuetoMine' -> 'Tahuehueto Mine');
    the exact comparisons lower-case the result themselves."""
    return strip_accents(text)


def _identity(name: str):
    """identity_tokens of the tidied, accent-folded name."""
    from core.management.commands.merge_duplicate_projects import identity_tokens
    return identity_tokens(tidy_project_name(_fold(name))[0])


def find_existing_project(company, name: str):
    """The company's project that `name` refers to, or None.

    The one matching rule for every writer, in order: case-insensitive name;
    identity-token equality after tidying (so "Ixtaca Project" finds
    "Ixtaca", and "Silver-1 Mine, Ecuador" finds "Silver-1 Mine"); then the
    curated aliases merge_duplicate_projects keeps for names that share no
    token; then each project's stored Project.aliases, compared the same two
    ways as names. Accents are ignored on both sides ("Anza Project" finds
    "Anzá Project", "Pepás" finds the alias "Pepas"; review 3, R5:
    identity_tokens blanks an accented letter, so the two spellings shared
    no token and a scrape created the accentless twin). Inactive rows count
    as matches, so a project hidden in a cleanup is not re-created by the
    next scrape.
    """
    from core.models import Project
    from core.management.commands.merge_duplicate_projects import CURATED_ALIASES

    name = (name or '').strip()
    if not company or not name:
        return None
    projects = list(Project.objects.filter(company=company).order_by('-is_active', 'id'))
    if not projects:
        return None

    lowered = _fold(name).lower()
    for project in projects:
        if _fold(project.name).lower() == lowered:
            return project

    target = _identity(name)
    if target:
        for project in projects:
            if _identity(project.name) == target:
                return project

    for alias_company, names in CURATED_ALIASES:
        if alias_company.lower() != (company.name or '').lower():
            continue
        group = {_fold(n).lower() for n in names}
        if lowered in group:
            for project in projects:
                if _fold(project.name).lower() in group:
                    return project

    # Stored aliases (review finding 2): a re-scrape reading "El Domo" found
    # no Curipamba row and created a duplicate beside it. Checked last, so a
    # name that matched a row before aliases existed still matches that row.
    def stored_aliases(project):
        return [a.strip() for a in project.aliases or () if isinstance(a, str) and a.strip()]

    for project in projects:
        if any(_fold(alias).lower() == lowered for alias in stored_aliases(project)):
            return project
    if target:
        for project in projects:
            if any(_identity(alias) == target for alias in stored_aliases(project)):
                return project
    return None


def report_project_defaults(project_info: Dict, mineral_resources=None) -> Dict:
    """country / project_stage / primary_commodity for a project first seen
    in a technical report. Blank wherever the report does not say.

    The hybrid processor used to write 'Unknown' / 'exploration' / 'gold' for
    every project it created, whatever the report was about.
    """
    from mcp_servers.company_scraper import normalize_country, score_location

    project_info = project_info or {}
    commodity = normalize_commodity(project_info.get('primary_commodity'))
    if not commodity:
        for row in mineral_resources or []:
            commodity = normalize_commodity((row or {}).get('mineral_type'))
            if commodity:
                break
    # 'country' is a country name when present; 'location' is a sentence
    # ("40 km north of Timmins, Ontario"), so it is scored, never stored.
    country = normalize_country(project_info.get('country') or '')
    if not country and project_info.get('location'):
        country = score_location(str(project_info['location'])) or ''
    return {
        'country': country[:100],
        'project_stage': stage_key_from_text(project_info.get('stage')),
        'primary_commodity': commodity,
    }


def get_claude_client():
    """
    Get an Anthropic client.

    Reads settings first, os.environ only as a fallback. config/celery.py
    removes ANTHROPIC_API_KEY from a worker's environment so that the Chromium
    processes those workers spawn cannot inherit it, and this function runs
    inside exactly those workers during onboarding.
    """
    api_key = getattr(settings, 'ANTHROPIC_API_KEY', '') or os.environ.get('ANTHROPIC_API_KEY')
    if not api_key:
        return None
    return anthropic.Anthropic(api_key=api_key)


def validate_projects_with_claude(projects: List[Dict], company_name: str) -> List[Dict]:
    """
    Use Claude to filter out invalid project names.

    Invalid items include:
    - CTAs and buttons ("Join Us!", "Subscribe Now")
    - Legal/regulatory sections ("National Instrument 43-101", "Qualified Person")
    - Page sections ("Property Access", "Contact Us", "About Us")
    - Geochemistry data labels
    - Navigation items

    Returns only valid mining/exploration projects.
    """
    if not projects:
        return []

    client = get_claude_client()
    if not client:
        # Fallback to basic filtering if no API key
        return _basic_project_filter(projects)

    candidates = [p for p in projects if p.get('name')]
    project_names = [p['name'] for p in candidates]

    if not project_names:
        return []

    numbered = '\n'.join(f'{i}: {json.dumps(name)}' for i, name in enumerate(project_names))

    prompt = f"""You are analyzing scraped data from a mining company website ({company_name}).

The following items were extracted as potential "projects". Your job is to identify which are REAL mining/exploration projects and which are garbage from the website.

KNOWN INVALID ITEMS (from 45+ companies we've processed):
- CTAs/buttons: "Join Us!", "Subscribe Now", "Join Lafleur Minerals Inc!", "Sign Up", "Learn More", "Click Here", "View More", "Read More"
- Legal/regulatory: "National Instrument 43-101", "NI 43-101 Disclosure", "Qualified Person", "QP Statement", "Cautionary Statement", "Forward-Looking Statements", "Disclaimer", "Technical Disclosure"
- Website sections: "Property Access", "Contact Us", "About Us", "Investors", "Corporate", "News", "Media", "Careers", "Team", "Board of Directors", "Management"
- Navigation: "Home", "Projects", "Exploration", "Resources", "Documents"
- Geology terms (not projects): "Alteration", "Geological Setting", "Mineralization", "Metallurgy", "Stratigraphy", "Lithology", "Structure"
- Geochemistry labels: "Au ppm", "Ag ppb", "Cu pct", anything with ppm/ppb/g/t units
- PDF/document titles: anything ending in ".pdf" or containing "Technical Report", "Presentation"
- Generic: "Overview", "Introduction", "Summary", "Highlights", "Key Facts"

REAL PROJECT CHARACTERISTICS:
- Named after geographic locations (rivers, mountains, lakes, regions, claims)
- Contains: "Mine", "Project", "Property", "Deposit", "Claim", "Belt", "Camp", "District"
- Examples of REAL projects: "Golden Summit Project", "Shorty Creek Project", "O'Brien Gold Project", "Douay Project", "Swanson Gold Deposit", "Beacon Gold Mill"

Items to evaluate (index: name):
{numbered}

Return a JSON array of the INDEXES of the items that are real mining/exploration projects, for example [0, 2, 5].
Keep an item that reads as the proper name of a place or property even when it has no "Project" suffix. Exclude an item only when it is clearly one of the invalid kinds above.

Respond with ONLY the JSON array, no explanation:"""

    try:
        response = client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=1024,
            messages=[{"role": "user", "content": prompt}]
        )

        result_text = response.content[0].text.strip()

        # Parse JSON response
        if result_text.startswith('['):
            answer = json.loads(result_text)
        else:
            # Try to extract JSON array from response
            match = re.search(r'\[.*?\]', result_text, re.DOTALL)
            answer = json.loads(match.group()) if match else []

        # Indexes, not echoed names. Keeping only exact echoes dropped every
        # real project the model returned reformatted ("Golden Summit" for
        # "GOLDEN SUMMIT PROJECT"), and the old prompt's "when in doubt,
        # exclude it" dropped the rest -- all without a log line. A model that
        # answers with names anyway is matched on the folded name.
        keep = set()
        folded_names = [_fold_key(n) for n in project_names]
        for item in answer if isinstance(answer, list) else []:
            if isinstance(item, bool):
                continue
            if isinstance(item, int) or (isinstance(item, str) and item.strip().isdigit()):
                index = int(item)
                if 0 <= index < len(candidates):
                    keep.add(index)
            elif isinstance(item, str):
                folded = _fold_key(item)
                keep.update(i for i, name in enumerate(folded_names) if name == folded)

        dropped = [project_names[i] for i in range(len(candidates)) if i not in keep]
        if dropped:
            logger.info(
                f"[CLAUDE VALIDATOR] {company_name}: dropped {len(dropped)} project "
                f"candidate(s): {dropped}"
            )
        return [candidates[i] for i in sorted(keep)]

    except Exception as e:
        logger.info(f"[CLAUDE VALIDATOR] Error validating projects: {e}")
        return _basic_project_filter(projects)


def validate_news_with_claude(news_items: List[Dict], company_name: str) -> List[Dict]:
    """
    Use Claude to validate and fix news items.

    Issues addressed:
    - Date-only titles ("January 5, 2026")
    - Generic titles ("News", "Press Release")
    - Non-news content

    Returns validated news items with proper titles.
    """
    if not news_items:
        return []

    client = get_claude_client()
    if not client:
        return _basic_news_filter(news_items)

    # Build a list of news items to validate
    items_to_check = []
    for i, item in enumerate(news_items[:50]):  # Limit to 50 items
        items_to_check.append({
            'index': i,
            'title': item.get('title', ''),
            'url': item.get('url', ''),
            'date': item.get('release_date', '')
        })

    if not items_to_check:
        return []

    prompt = f"""You are validating scraped news items from {company_name}'s website.

KNOWN INVALID TITLE PATTERNS (from 45+ companies):
- Date-only titles: "January 5, 2026", "December 31, 2025", "2025-12-30", "01/05/2026"
- Generic: "News", "Press Release", "Read More", "Continue Reading", "View", "PDF", "Download"
- Navigation: "News Releases", "Press Releases", "Media", "Recent News"
- Dates with month/day only: "January 5", "Dec 31"
- PDF link text: "View English PDF", "View French PDF", "View PDF", "Download PDF", "Share English PDF by Email"

VALID NEWS HEADLINE CHARACTERISTICS:
- Describes a company announcement, event, or development
- Contains action verbs: "Announces", "Reports", "Closes", "Completes", "Discovers", "Intersects"
- Mentions specific topics: financings, drill results, acquisitions, appointments, etc.
- Examples of VALID headlines:
  - "LaFleur Minerals Closes LIFE, Flow Thru and Final Hard Dollar Offering for $900,000"
  - "Company Announces Drill Results at Golden Summit Project"
  - "CEO Appointed to Board of Directors"
  - "Private Placement Financing Completed"

Items to validate:
{json.dumps(items_to_check, indent=2)}

Return a JSON array of objects with:
- "index": the original index
- "valid": true if the title is a REAL news headline, false if it's a date, generic text, or navigation

Example response:
[{{"index": 0, "valid": true}}, {{"index": 1, "valid": false}}]

Be strict - dates and generic text should be marked invalid.

Respond with ONLY the JSON array:"""

    try:
        response = client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=2048,
            messages=[{"role": "user", "content": prompt}]
        )

        result_text = response.content[0].text.strip()

        # Parse JSON response
        if result_text.startswith('['):
            validations = json.loads(result_text)
        else:
            import re
            match = re.search(r'\[.*?\]', result_text, re.DOTALL)
            if match:
                validations = json.loads(match.group())
            else:
                validations = []

        # Build set of valid indices
        valid_indices = {v['index'] for v in validations if v.get('valid', False)}

        # Filter the validated first 50, then pass items 51+ through
        # UNVALIDATED — the old slice silently discarded them entirely, so a
        # site yielding 120 releases stored at most 50 with no log. The basic
        # filter at least strips the known-garbage titles from the tail.
        validated = [item for i, item in enumerate(news_items[:50]) if i in valid_indices]
        if len(news_items) > 50:
            validated += _basic_news_filter(news_items[50:])
        return validated

    except Exception as e:
        logger.info(f"[CLAUDE VALIDATOR] Error validating news: {e}")
        return _basic_news_filter(news_items)


def validate_description_with_claude(description: str, company_name: str) -> Optional[str]:
    """
    Use Claude to validate a company description.

    Returns None if the description is invalid (404 page, drill data, etc.)
    Returns the description if it's valid.
    """
    if not description or len(description) < 50:
        return None

    client = get_claude_client()
    if not client:
        return _basic_description_filter(description)

    prompt = f"""You are validating a scraped company description for {company_name}.

Description:
"{description[:1500]}"

KNOWN INVALID DESCRIPTIONS (from 45+ companies):
- 404 error pages: "Page not found", "We couldn't find the page", "Sorry, this page doesn't exist"
- Technical/drill data: Contains specific grades like "25-43Mt @ 1.44-1.57% Zn", "g/t Au", "g/t Ag", "block model", "exploration target", "JORC", "NI 43-101 compliant"
- Legal boilerplate: "Forward-looking statements", "Cautionary statement", "The TSX has not reviewed"
- Navigation/menu text: Lists of page names or section headers
- Team bios: Text that primarily describes executives/directors rather than the company
- Empty/placeholder: "Coming soon", "Under construction", "Description not available"
- Social media snippets: Twitter/LinkedIn post fragments

VALID DESCRIPTION CHARACTERISTICS:
- Explains the company's business focus (exploration, development, production)
- Mentions flagship projects or key properties
- Discusses geographic focus areas (Quebec, Ontario, Alaska, etc.)
- Reads as professional marketing/corporate copy
- Suitable for display on a company profile page

Is this description valid for display as a company profile summary?

Respond with ONLY "valid" or "invalid":"""

    try:
        response = client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=10,
            messages=[{"role": "user", "content": prompt}]
        )

        result = response.content[0].text.strip().lower()

        if 'valid' in result and 'invalid' not in result:
            return description
        return None

    except Exception as e:
        logger.info(f"[CLAUDE VALIDATOR] Error validating description: {e}")
        return _basic_description_filter(description)


def validate_scraped_data(data: Dict, url: str) -> Dict:
    """
    Validate all scraped data using Claude.

    This is the main entry point that validates:
    - Projects
    - News items
    - Company description

    Returns cleaned data dict.
    """
    company_name = data.get('company', {}).get('name', 'Unknown Company')

    # Validate projects
    original_projects = data.get('projects', [])
    if original_projects:
        validated_projects = validate_projects_with_claude(original_projects, company_name)
        data['projects'] = validated_projects
        logger.info(f"[CLAUDE VALIDATOR] Projects: {len(original_projects)} -> {len(validated_projects)}")

    # Validate news
    original_news = data.get('news', [])
    if original_news:
        validated_news = validate_news_with_claude(original_news, company_name)
        data['news'] = validated_news
        logger.info(f"[CLAUDE VALIDATOR] News: {len(original_news)} -> {len(validated_news)}")

    # Validate description
    description = data.get('company', {}).get('description')
    if description:
        validated_description = validate_description_with_claude(description, company_name)
        if validated_description:
            data['company']['description'] = validated_description
        else:
            data['company']['description'] = ''
            logger.info(f"[CLAUDE VALIDATOR] Description marked as invalid")

    return data


# Fallback filters when Claude API is not available
# These contain all patterns learned from 45+ company onboardings

def _basic_project_filter(projects: List[Dict]) -> List[Dict]:
    """Basic project filtering without Claude - comprehensive patterns."""
    import re

    # All invalid patterns learned from past onboardings
    invalid_exact = {
        # CTAs and buttons
        'join us', 'subscribe', 'sign up', 'contact us', 'about us', 'investors',
        'click here', 'read more', 'learn more', 'view more', 'see more',
        'download', 'view pdf', 'get started', 'register', 'login',
        # Navigation
        'home', 'news', 'media', 'careers', 'team', 'corporate', 'governance',
        'board of directors', 'management', 'documents', 'resources', 'gallery',
        # Legal/regulatory (exact matches)
        'qualified person', 'qp statement', 'cautionary statement', 'disclaimer',
        'forward-looking statements', 'technical disclosure', 'privacy policy',
        'terms of use', 'cookie policy',
        # Website sections
        'property access', 'overview', 'introduction', 'summary', 'highlights',
        'key facts', 'quick facts', 'at a glance',
        # Geology terms (not projects)
        'alteration', 'geological setting', 'mineralization', 'metallurgy',
        'stratigraphy', 'lithology', 'structure', 'geochemistry', 'geophysics',
    }

    invalid_contains = [
        # Regulatory
        'national instrument', 'ni 43-101', 'ni43-101', '43-101 disclosure',
        # Geochemistry units
        'ppm', 'ppb', 'g/t', 'oz/t', 'pct',
        # Document types
        '.pdf', 'technical report', 'presentation', 'fact sheet',
        # CTAs with company name
        'join ',  # "Join Lafleur Minerals Inc!"
    ]

    valid_projects = []
    for p in projects:
        name = p.get('name', '').strip()
        name_lower = name.lower()

        # Skip empty or very short names
        if not name or len(name) < 3:
            continue

        # Check exact matches
        if name_lower in invalid_exact:
            continue

        # Check contains patterns
        if any(pattern in name_lower for pattern in invalid_contains):
            continue

        # Check for geochemistry data patterns (element + unit)
        if re.search(r'\b(au|ag|cu|pb|zn|ni|co|pt|pd|li|u|mo)\s*(ppm|ppb|g/t|pct)\b', name_lower):
            continue

        # Check if it's just punctuation or special chars
        if not re.search(r'[a-zA-Z]{3,}', name):
            continue

        # Structural rejects (drill targets, zones, media). In the
        # 2026-09-28 survey this filter passed all 55 candidates it was shown.
        if project_name_rejection_reason(name):
            continue

        valid_projects.append(p)

    return valid_projects


def _basic_news_filter(news_items: List[Dict]) -> List[Dict]:
    """Basic news filtering without Claude - comprehensive patterns."""
    import re

    # Date-only patterns
    date_patterns = [
        # "January 5, 2026" or "January 5 2026"
        re.compile(r'^(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}$', re.IGNORECASE),
        # "Jan 5, 2026"
        re.compile(r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},?\s+\d{4}$', re.IGNORECASE),
        # "2026-01-05"
        re.compile(r'^\d{4}-\d{2}-\d{2}$'),
        # "01/05/2026"
        re.compile(r'^\d{1,2}/\d{1,2}/\d{4}$'),
        # "January 5" (no year)
        re.compile(r'^(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}$', re.IGNORECASE),
    ]

    # Invalid exact titles
    invalid_exact = {
        'news', 'press release', 'press releases', 'news release', 'news releases',
        'read more', 'continue reading', 'view', 'pdf', 'download',
        'recent news', 'latest news', 'media', 'announcement', 'announcements',
        # PDF link text patterns (Globex Mining style)
        'view english pdf', 'view french pdf', 'view pdf', 'download pdf',
        'english pdf', 'french pdf', 'share english pdf', 'share french pdf',
        'share pdf', 'share english pdf by email', 'share french pdf by email',
    }

    # Invalid partial matches - titles containing these are likely garbage
    invalid_partial = [
        'view english', 'view french', 'view pdf', 'share pdf',
        'download pdf', 'click here', 'learn more', 'read full',
    ]

    valid_news = []
    for item in news_items:
        title = item.get('title', '').strip()

        # Skip empty or very short titles
        if not title or len(title) < 15:
            continue

        title_lower = title.lower()

        # Check exact matches
        if title_lower in invalid_exact:
            continue

        # Check partial matches
        if any(partial in title_lower for partial in invalid_partial):
            continue

        # Check date patterns
        is_date = any(pattern.match(title) for pattern in date_patterns)
        if is_date:
            continue

        valid_news.append(item)

    return valid_news


def _basic_description_filter(description: str) -> Optional[str]:
    """Basic description filtering without Claude - comprehensive patterns."""
    if not description or len(description) < 50:
        return None

    desc_lower = description.lower()

    # 404/error page indicators
    error_indicators = [
        'page not found', '404', "couldn't find", "could not find",
        "can't find", "cannot find", 'the page you were looking for',
        'page does not exist', 'page has been moved', 'page has been removed',
        'sorry, this page', 'oops', 'error loading'
    ]

    # Technical/drill data indicators
    technical_indicators = [
        'block model', 'exploration target', 'drill program', 'drill hole',
        'mineral resource', 'ore reserves', 'jorc', 'ni 43-101', 'ni43-101',
        'inferred resource', 'indicated resource', 'measured resource',
        'tonnes @', 'mt @', 'zneq', 'aueq', 'ageq', 'cueq',
        'g/t ag', 'g/t au', 'g/t zn', 'g/t cu', 'g/t pb',
        'omnigeo', 'intercept', 'assay result',
    ]

    # Legal boilerplate
    legal_indicators = [
        'forward-looking statement', 'cautionary statement',
        'the tsx has not reviewed', 'neither tsx venture',
        'this news release is not for distribution'
    ]

    # Navigation/menu text
    nav_indicators = [
        'click here to', 'go back to', 'return to homepage',
        'sign-up to follow', 'subscribe to', 'newsletter sign up',
        'use the navigation', 'explore other pages'
    ]

    # Role lists (often from team pages)
    role_indicators = [
        'chairman ceo cfo', 'ceo cfo', 'director director',
        'president vice president', 'corporate secretary'
    ]

    all_indicators = (
        error_indicators + technical_indicators + legal_indicators +
        nav_indicators + role_indicators
    )

    if any(indicator in desc_lower for indicator in all_indicators):
        return None

    return description


async def _fetch_page_with_playwright(url: str) -> Optional[str]:
    """
    Fetch a page using Playwright via crawl4ai.
    This handles Cloudflare protection and JavaScript-rendered content.
    Includes retry logic for bot challenge pages.
    """
    try:
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
        from bs4 import BeautifulSoup

        # Bot challenge indicators - these indicate the page hasn't fully loaded
        challenge_indicators = [
            'one moment', 'just a moment', 'please wait', 'checking your browser',
            'cloudflare', 'ddos protection', 'attention required', 'robot challenge',
            'checking the site connection', 'enable cookies', 'security check'
        ]

        browser_config = BrowserConfig(
            headless=True,
            verbose=False,
        )

        async with AsyncWebCrawler(config=browser_config) as crawler:
            # First attempt with standard wait
            config = CrawlerRunConfig(
                cache_mode="bypass",
                delay_before_return_html=5.0,
                page_timeout=60000,
                wait_until='domcontentloaded',
            )

            result = await crawler.arun(url=url, config=config)

            if result and result.html:
                soup = BeautifulSoup(result.html, 'html.parser')
                title = soup.find('title')
                title_text = (title.get_text(strip=True) if title else "").lower()
                body_text = soup.get_text()[:500].lower()

                # Check if we hit a bot challenge page
                is_challenge = any(ind in title_text or ind in body_text for ind in challenge_indicators)

                if is_challenge:
                    logger.info(f"[VERIFICATION] Bot challenge detected for {url}, retrying with longer wait...")
                    await asyncio.sleep(8)  # Wait for challenge to process

                    # Retry with longer delay
                    retry_config = CrawlerRunConfig(
                        cache_mode="bypass",
                        delay_before_return_html=12.0,  # 12 second delay
                        page_timeout=120000,  # 2 minute timeout
                        wait_until='networkidle',  # Wait for all network requests to complete
                    )

                    result = await crawler.arun(url=url, config=retry_config)
                    if result and result.html:
                        soup = BeautifulSoup(result.html, 'html.parser')
                        title = soup.find('title')
                        title_text = (title.get_text(strip=True) if title else "").lower()

                        # If still showing challenge, give up
                        if any(ind in title_text for ind in challenge_indicators):
                            logger.info(f"[VERIFICATION] Could not bypass bot protection for {url}")
                            return None

                # Extract content
                for tag in soup(['script', 'style', 'nav', 'header', 'footer']):
                    tag.decompose()
                return soup.get_text(separator=' ', strip=True)[:3000]

    except Exception as e:
        logger.info(f"[VERIFICATION] Playwright fetch failed for {url}: {e}")

    return None


def _fetch_pages_with_playwright(base_url: str) -> tuple:
    """
    Synchronous wrapper to fetch homepage and projects page using Playwright.
    Returns (homepage_content, projects_content).
    """
    from urllib.parse import urljoin

    async def _fetch_all():
        homepage_content = None
        projects_content = None

        # Fetch homepage
        homepage_content = await _fetch_page_with_playwright(base_url)

        # Try projects page URLs
        projects_urls = [
            urljoin(base_url, '/projects/'),
            urljoin(base_url, '/projects'),
            urljoin(base_url, '/properties/'),
            urljoin(base_url, '/properties'),
            urljoin(base_url, '/assets/'),
            urljoin(base_url, '/our-projects/'),
        ]

        for projects_url in projects_urls:
            content = await _fetch_page_with_playwright(projects_url)
            if content and len(content) > 100:
                projects_content = content
                logger.info(f"[VERIFICATION] Found projects page at: {projects_url}")
                break

        return homepage_content, projects_content

    # Run async code in sync context
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # If there's already an event loop running (e.g., in Celery),
            # create a new one in a thread
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(asyncio.run, _fetch_all())
                return future.result(timeout=60)
        else:
            return loop.run_until_complete(_fetch_all())
    except RuntimeError:
        # No event loop exists, create one
        return asyncio.run(_fetch_all())
    except Exception as e:
        logger.info(f"[VERIFICATION] Playwright wrapper failed: {e}")
        return None, None


def _extract_tradingview_ticker(website_url: str) -> tuple:
    """
    Extract ticker from TradingView widget on a company website.
    TradingView widgets embed the ticker in formats like:
    - Plain JSON: "symbol": "TSXV:MFG"
    - URL-encoded: %22symbol%22%3A%22TSXV%3AMFG%22

    Returns: (ticker, exchange) or (None, None)
    """
    import re

    async def _fetch_raw_html():
        try:
            from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

            browser_config = BrowserConfig(headless=True, verbose=False)
            async with AsyncWebCrawler(config=browser_config) as crawler:
                config = CrawlerRunConfig(
                    cache_mode="bypass",
                    delay_before_return_html=5.0,
                    page_timeout=60000,
                    wait_until='domcontentloaded',
                )
                result = await crawler.arun(url=website_url, config=config)
                return result.html if result else None
        except Exception as e:
            logger.info(f"[VERIFICATION] Playwright fetch failed for TradingView: {e}")
            return None

    # Get raw HTML using Playwright (httpx gets blocked by captchas)
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(asyncio.run, _fetch_raw_html())
                raw_html = future.result(timeout=90)
        else:
            raw_html = loop.run_until_complete(_fetch_raw_html())
    except RuntimeError:
        raw_html = asyncio.run(_fetch_raw_html())
    except Exception as e:
        logger.info(f"[VERIFICATION] TradingView extraction exception: {e}")
        return None, None

    if not raw_html:
        return None, None

    # TradingView widgets can have ticker in two formats:
    # 1. Plain JSON in script: "symbol": "TSXV:MFG" or "symbol":"TSXV:MFG"
    # 2. URL-encoded in iframe: %22symbol%22%3A%22TSXV%3AMFG%22

    # Values are Company.EXCHANGE_CHOICES keys, which are lower-case: the
    # verifier saves this straight into Company.exchange.
    exchange_map = {'TSXV': 'tsxv', 'TSX': 'tsx', 'CSE': 'cse', 'NEO': 'other',
                    'NYSE': 'nyse', 'AMEX': 'nyse_american'}

    # Pattern 1: Plain JSON format - "symbol": "EXCHANGE:TICKER"
    # Look for TradingView script with symbol
    json_pattern = r'"symbol"\s*:\s*"([A-Z]+):([A-Z]+)"'
    json_matches = re.findall(json_pattern, raw_html, re.IGNORECASE)

    if json_matches:
        for exchange_code, ticker_code in json_matches:
            exchange_code = exchange_code.upper()
            ticker_code = ticker_code.upper()
            if exchange_code in exchange_map and 2 <= len(ticker_code) <= 5:
                logger.info(f"[VERIFICATION] Found TradingView ticker (JSON): {exchange_code}:{ticker_code}")
                return ticker_code, exchange_map[exchange_code]

    # Pattern 2: URL-encoded format - %22symbol%22%3A%22EXCHANGE%3ATICKER%22
    encoded_pattern = r'%22symbol%22%3A%22([A-Z]+)%3A([A-Z]+)%22'
    encoded_matches = re.findall(encoded_pattern, raw_html, re.IGNORECASE)

    if encoded_matches:
        for exchange_code, ticker_code in encoded_matches:
            exchange_code = exchange_code.upper()
            ticker_code = ticker_code.upper()
            if exchange_code in exchange_map and 2 <= len(ticker_code) <= 5:
                logger.info(f"[VERIFICATION] Found TradingView ticker (encoded): {exchange_code}:{ticker_code}")
                return ticker_code, exchange_map[exchange_code]

    return None, None


# ----------------------------------------------------------------------------
# What the verifier may write on its own.
#
# By 2026-09-28 it had logged 480 project auto-adds (442 still on file) at a
# precision of 0.35-0.45 -- "Klow Property, British Columbia", "Nevada Gold
# Projects", "James Bay" -- 440 of them with the invalid stage 'exploration',
# and 57 ticker overwrites: about 20 only appended an exchange suffix
# (WLF -> WLF.V, which symbol-keyed lookups then miss), two wrote "TSX-V" as a
# ticker and one wrote the literal "Unknown".
# ----------------------------------------------------------------------------

MAX_AUTO_ADDED_PROJECTS = 5

_GENERIC_PROJECT_TAIL = re.compile(
    r'\s+(?:gold|silver|copper)?\s*(?:project|property|properties|deposit|mine|claims?|prospect)$',
    re.IGNORECASE,
)


def _named_in_text(folded_text: str, name: str) -> bool:
    """True when the identifying part of `name` occurs in the page text."""
    stem = _fold_key(_GENERIC_PROJECT_TAIL.sub('', name.strip()))
    if len(stem) < 3:
        return False
    return re.search(r'(?<![a-z0-9])' + re.escape(stem) + r'(?![a-z0-9])', folded_text) is not None


# A deposit type (and the metals after it) written between a project's name
# and its closing "Project" describes the project; it does not name another.
_DEPOSIT_TYPE_TAIL = re.compile(
    r'\s+(?:vms|vhms|porphyry|epithermal|skarn|iocg|orogenic|crd|sedex)'
    r'(?:\s+(?:copper|gold|silver|zinc|cu|au|ag)(?:[-\s]+(?:copper|gold|silver|zinc|cu|au|ag))*)?'
    r'(?=\s+(?:project|property|properties|deposit|mine|claims?|prospect)$|$)',
    re.IGNORECASE,
)


def _without_deposit_type(name: str) -> str:
    return _DEPOSIT_TYPE_TAIL.sub('', (name or '').strip())


def find_project_under_deposit_type(company, name: str):
    """The company's project that `name` repeats with a deposit type added
    or dropped, or None: "Palmer VMS Project" beside Palmer Project, "Poplar
    Porphyry Project" beside Poplar (both added to Vizsla Copper by the
    verifier on 2026-12-02 and removed the next day). Only a type standing
    last, or just before the closing "Project" / "Property" / "Deposit", is
    read as one: "Porphyry Ridge" keeps its name. For the verifier's
    auto-add alone; find_existing_project stays exact, because two deposits
    of one property can differ by exactly this word."""
    from core.models import Project
    plain = _without_deposit_type(name)
    target = _identity(plain)
    if not target:
        return None
    for project in Project.objects.filter(company=company).order_by('-is_active', 'id'):
        other = _without_deposit_type(project.name)
        if (plain != (name or '').strip() or other != project.name.strip()) and _identity(other) == target:
            return project
    return None


def _auto_add_missing_projects(company, entries, page_text: str):
    """Create the verifier's missing projects that pass the save-time rules.

    Returns (fixes applied, issues for the ones not added).
    """
    from core.models import CompanyPerson, Project
    from mcp_servers.company_scraper import normalize_country

    people = list(CompanyPerson.objects.filter(company=company).values_list('full_name', flat=True))
    folded_text = _fold_key(page_text or '')
    fixes, issues = [], []

    for entry in entries if isinstance(entries, list) else []:
        # The prompt asks for {name, country, province_state} objects;
        # older responses (and a model ignoring the shape) give bare strings.
        if isinstance(entry, dict):
            raw = str(entry.get('name') or '').strip()
            country = str(entry.get('country') or '').strip()
            province = str(entry.get('province_state') or '').strip()[:100]
        else:
            raw, country, province = str(entry or '').strip(), '', ''
        if not raw:
            continue

        name, trailing_location = tidy_project_name(raw)
        name = name[:200]
        reason = project_name_rejection_reason(
            name, company_name=company.name, people=people, strict=True,
        )
        if not reason and not _named_in_text(folded_text, name):
            # Grounding: the verifier sees at most 6,000 characters of page
            # text, and a name it cannot point to there is a paraphrase or a
            # guess.
            reason = 'not found in the fetched website text'
        if not reason and len(fixes) >= MAX_AUTO_ADDED_PROJECTS:
            reason = f'over the {MAX_AUTO_ADDED_PROJECTS}-project auto-add limit'
        if reason:
            issues.append({
                'field': 'projects', 'severity': 'info',
                'message': f"Possible project not auto-added: {raw!r} ({reason})",
            })
            continue
        if find_existing_project(company, name):
            continue
        twin = find_project_under_deposit_type(company, name)
        if twin is not None:
            issues.append({
                'field': 'projects', 'severity': 'info',
                'message': (f"Possible project not auto-added: {raw!r} (reads as {twin.name!r}, on file, "
                            f"with a deposit type added or dropped)"),
            })
            continue

        Project.objects.create(
            company=company,
            name=name,
            # Blank unless the name states a stage; 'exploration' is not a
            # PROJECT_STAGES key.
            project_stage=infer_project_stage_from_name(name, default=''),
            country=normalize_country(country or trailing_location)[:100],
            province_state=province,
        )
        fixes.append(f'Added project: {name}')
    return fixes, issues


_NOT_TICKERS = {
    'UNKNOWN', 'NONE', 'NULL', 'TBD', 'NA', 'N/A', 'PRIVATE', 'NOT', 'CAPTURED',
    'TSX', 'TSXV', 'CSE', 'NEO', 'OTC', 'OTCQB', 'OTCQX', 'NYSE', 'NASDAQ',
    'ASX', 'AIM', 'US', 'GOLD',
}
_EXCHANGE_PREFIX = {
    'TSXV': 'tsxv', 'TSX': 'tsx', 'CSE': 'cse', 'NEO': 'other', 'NASDAQ': 'nasdaq',
    'ASX': 'asx', 'NYSE': 'nyse', 'NYSEAMERICAN': 'nyse_american',
}
# Yahoo-style suffixes. Company.ticker_symbol holds the bare symbol -- all but
# 29 companies on 2026-09-28, and those 29 were the verifier's doing -- with
# the exchange in Company.exchange.
_TICKER_SUFFIX = {'V': 'tsxv', 'VN': 'tsxv', 'TO': 'tsx', 'CN': 'cse', 'NE': 'other'}


def normalize_ticker(value) -> Tuple[str, str]:
    """(bare ticker, exchange key implied by a prefix/suffix) or ('', '').

    "TSXV: WLF", "WLF.V" and "wlf" all give ('WLF', ...). Anything that is
    not a plausible symbol -- "Unknown", "TSX-V" -- gives ('', '').
    """
    text = re.sub(r'\s+', ' ', str(value or '')).strip().upper()
    exchange = ''
    prefixed = re.match(
        r'^(TSX[ .\-]?V|TSXV|TSX|CSE|NEO|NYSE(?: ?AMERICAN)?|NASDAQ|OTC[A-Z]*|ASX)\s*[: ]\s*([A-Z0-9.]+)$',
        text,
    )
    if prefixed:
        key = re.sub(r'[ .\-]', '', prefixed.group(1))
        exchange = _EXCHANGE_PREFIX.get(key, 'otc' if key.startswith('OTC') else '')
        text = prefixed.group(2)
    suffixed = re.match(r'^([A-Z0-9]{1,6})\.(V|VN|TO|CN|NE)$', text)
    if suffixed:
        text = suffixed.group(1)
        exchange = exchange or _TICKER_SUFFIX[suffixed.group(2)]
    if text in _NOT_TICKERS or not re.fullmatch(r'[A-Z][A-Z0-9]{0,5}(?:\.[A-Z]{1,2})?', text):
        return '', ''
    return text, exchange


def _apply_suggested_ticker(company, suggested, page_text: str):
    """Apply the verifier's suggested ticker when it is a real, different
    symbol that the fetched page shows. Returns (fix message, issue)."""
    if not suggested:
        return '', None
    ticker, _exchange = normalize_ticker(suggested)
    if not ticker:
        return '', {
            'field': 'ticker', 'severity': 'info',
            'message': f"Suggested ticker {str(suggested)[:40]!r} is not a ticker symbol; not applied",
        }
    current, _ = normalize_ticker(company.ticker_symbol)
    if ticker == current:
        return '', None  # same symbol, only a suffix or case differs
    if not page_text or not re.search(r'(?<![A-Za-z0-9])' + re.escape(ticker) + r'(?![A-Za-z0-9])', page_text):
        return '', {
            'field': 'ticker', 'severity': 'warning',
            'message': (
                f"Suggested ticker {ticker} (saved: {company.ticker_symbol or 'none'}) "
                f"does not appear on the fetched pages; not applied"
            ),
        }
    old_ticker = company.ticker_symbol
    company.ticker_symbol = ticker
    company.save(update_fields=['ticker_symbol'])
    return f'Fixed ticker: {old_ticker} -> {ticker}', None


def verify_onboarded_company(company_id: int, news_scrape_queued: bool = False) -> Dict:
    """
    Post-save verification of onboarded company data using Claude.

    This function runs AFTER a company is saved to verify:
    1. Description is present and meaningful
    2. Projects were captured (if company has projects)
    3. Key company info is complete (ticker, exchange, etc.)
    4. News items were captured

    ``news_scrape_queued``: the caller has queued the full news scrape
    itself, so a company with no release on file yet is not sent a second
    one. Both onboarding paths do; without it every onboarding crawled the
    news twice, on both `interactive` slots at once (Canuc 457, 2026-11-20:
    the manual backfills waited 80 s for a slot).

    Returns a verification report with issues and suggestions.
    """
    from core.models import Company, Project, NewsRelease

    try:
        company = Company.objects.get(id=company_id)
    except Company.DoesNotExist:
        return {'status': 'error', 'message': f'Company {company_id} not found'}

    # Gather current data
    projects = list(Project.objects.filter(company=company).values('name', 'country', 'primary_commodity'))
    news_count = NewsRelease.objects.filter(company=company).count()

    current_data = {
        'name': company.name,
        'ticker': company.ticker_symbol,
        'exchange': company.exchange,
        'description': company.description[:500] if company.description else None,
        'website': company.website,
        'projects_count': len(projects),
        'projects': [p['name'] for p in projects],
        'news_count': news_count,
        'has_logo': bool(company.logo_url),
    }

    # Fetch the website to compare - fetch MULTIPLE pages for complete data
    # Mining companies typically have projects on /projects/, /properties/, or /assets/
    # Use Playwright to handle Cloudflare-protected sites (httpx fails on these)
    website_content = None
    projects_content = None
    extracted_ticker = None
    extracted_exchange = None

    if company.website:
        logger.info(f"[VERIFICATION] Fetching pages with Playwright for {company.website}...")
        website_content, projects_content = _fetch_pages_with_playwright(company.website)

        if website_content:
            logger.info(f"[VERIFICATION] Homepage content fetched: {len(website_content)} chars")
        else:
            logger.info(f"[VERIFICATION] Warning: Could not fetch homepage")

        if projects_content:
            logger.info(f"[VERIFICATION] Projects page content fetched: {len(projects_content)} chars")
        else:
            logger.info(f"[VERIFICATION] Warning: No projects page found")

        # Try to extract ticker from TradingView widget (if ticker is missing)
        if not current_data['ticker']:
            extracted_ticker, extracted_exchange = _extract_tradingview_ticker(company.website)
            if extracted_ticker:
                logger.info(f"[VERIFICATION] Found TradingView ticker: {extracted_exchange}:{extracted_ticker}")

    # Use Claude to verify
    client = get_claude_client()
    if not client:
        # Basic verification without Claude
        return _basic_verification(current_data)

    prompt = f"""You are verifying onboarded company data for a mining intelligence platform.

COMPANY DATA SAVED:
- Name: {current_data['name']}
- Ticker: {current_data['ticker'] or 'NOT CAPTURED'}
- Exchange: {current_data['exchange'] or 'NOT CAPTURED'}
- Description: {current_data['description'] or 'NOT CAPTURED'}
- Projects: {current_data['projects_count']} projects: {', '.join(current_data['projects']) if current_data['projects'] else 'NONE'}
- News Items: {current_data['news_count']} {'(CRITICAL: NO NEWS CAPTURED!)' if current_data['news_count'] == 0 else ''}
- Has Logo: {current_data['has_logo']}

WEBSITE URL: {company.website}

HOMEPAGE CONTENT:
{website_content[:3000] if website_content else 'COULD NOT FETCH'}

PROJECTS PAGE CONTENT (from /projects/ or similar):
{projects_content[:3000] if projects_content else 'NO PROJECTS PAGE FOUND - check homepage for project mentions'}

VERIFICATION TASK:
1. Check if the DESCRIPTION is present and meaningful. If missing or empty, extract what should be the description from the website content.

2. **CRITICAL FOR PROJECTS**:
   - The saved data shows {current_data['projects_count']} projects
   - Look in BOTH the homepage AND the projects page content for project names
   - If you find ANY projects on the website that are NOT in the saved data, you MUST add them to "missing_projects"
   - IMPORTANT: If projects_count is 0 and you find projects on the website, ALL those projects should go in "missing_projects"
   - Extract project names like "La Plata", "Keno Silver", "Black Pine", etc., written exactly as the website writes them
   - A saved project spelled differently on the website (with or without "Project"/"Property", a metal name, a location, or different capitalisation) is NOT missing - do not list it
   - Do not list regions, districts, groups of projects ("Nevada Gold Projects"), drill targets or zones

3. Check if TICKER/EXCHANGE is correct by looking at the website header (often shows "TSX-V: XXX" or "TSX: XXX").
   IMPORTANT: Canadian companies often have BOTH TSX and NYSE/OTC tickers. Always use the PRIMARY TSX/TSX-V ticker, not the US secondary ticker.

4. **CRITICAL**: If News Items is 0, this is a MAJOR issue - flag it as critical severity with field "news".

5. Identify any other MISSING DATA that should have been captured.

Respond with JSON only:
{{
  "status": "complete" | "incomplete" | "needs_review",
  "issues": [
    {{"field": "projects", "severity": "critical", "message": "0 projects captured but website shows X projects"}}
  ],
  "missing_projects": [{{"name": "Project Name 1", "country": "Canada", "province_state": "British Columbia"}}, {{"name": "Project Name 2", "country": "", "province_state": ""}}],
  "suggested_description": "..." (only if description is missing or poor),
  "suggested_ticker": "..." (only if ticker appears wrong or missing),
  "overall_score": 0-100 (completeness percentage - should be LOW if projects are missing!)
}}

IMPORTANT: If saved projects count is 0 but you find projects on the website, put ALL found projects in "missing_projects" and set status to "incomplete"."""

    try:
        response = client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=2048,
            messages=[{"role": "user", "content": prompt}]
        )

        result_text = response.content[0].text.strip()

        # Parse JSON - extract the JSON object even if there's extra text
        # Find the first complete JSON object (handles nested braces)
        def extract_json(text):
            start = text.find('{')
            if start == -1:
                return None
            depth = 0
            for i, char in enumerate(text[start:], start):
                if char == '{':
                    depth += 1
                elif char == '}':
                    depth -= 1
                    if depth == 0:
                        return text[start:i+1]
            return None

        json_str = extract_json(result_text)
        if json_str:
            try:
                verification = json.loads(json_str)
            except json.JSONDecodeError as e:
                logger.info(f"[VERIFICATION] JSON parse error: {e}")
                verification = {'status': 'error', 'message': f'JSON parse error: {e}'}
        else:
            verification = {'status': 'error', 'message': 'Could not find JSON in Claude response'}

        # Auto-fix issues if possible
        fixes_applied = []

        # Fix missing ticker from TradingView extraction (takes precedence over Claude suggestion)
        if extracted_ticker and not current_data['ticker']:
            company.ticker_symbol = extracted_ticker
            if extracted_exchange:
                company.exchange = extracted_exchange
                company.save(update_fields=['ticker_symbol', 'exchange'])
                fixes_applied.append(f'Added ticker from TradingView: {extracted_exchange}:{extracted_ticker}')
                logger.info(f"[VERIFICATION] Auto-fixed: Ticker {extracted_exchange}:{extracted_ticker} for {company.name}")
            else:
                company.save(update_fields=['ticker_symbol'])
                fixes_applied.append(f'Added ticker from TradingView: {extracted_ticker}')
                logger.info(f"[VERIFICATION] Auto-fixed: Ticker {extracted_ticker} for {company.name}")

        # Fix missing description
        if verification.get('suggested_description') and not current_data['description']:
            company.description = verification['suggested_description'][:1000]
            company.save(update_fields=['description'])
            fixes_applied.append('Added missing description')
            logger.info(f"[VERIFICATION] Auto-fixed: Added description for {company.name}")

        # Add missing projects -- only names that pass the save-time filters
        # and actually appear in the fetched page text; the rest are logged
        # as issues for a human to look at.
        if not isinstance(verification.get('issues'), list):
            verification['issues'] = []
        page_text = ' '.join(t for t in (website_content, projects_content) if t)
        added, skipped = _auto_add_missing_projects(
            company, verification.get('missing_projects') or [], page_text,
        )
        fixes_applied.extend(added)
        verification['issues'].extend(skipped)
        for fix in added:
            logger.info(f"[VERIFICATION] Auto-fixed: {fix} for {company.name}")

        # Fix ticker if suggested and different (only if not already fixed by TradingView extraction)
        if not extracted_ticker:
            fix, issue = _apply_suggested_ticker(
                company, verification.get('suggested_ticker'), page_text,
            )
            if fix:
                fixes_applied.append(fix)
                logger.info(f"[VERIFICATION] Auto-fixed: {fix} for {company.name}")
            if issue:
                verification['issues'].append(issue)

        # Trigger news scrape if no news captured (and the caller has not)
        if current_data['news_count'] == 0 and not news_scrape_queued:
            try:
                from core.tasks import scrape_company_news_task
                scrape_company_news_task.delay(company.id)
                fixes_applied.append('Triggered news scrape (0 news items found)')
                logger.info(f"[VERIFICATION] Auto-triggered news scrape for {company.name} (0 news)")
            except Exception as e:
                logger.info(f"[VERIFICATION] Could not trigger news scrape: {e}")

        # Clean up duplicate news items (e.g., same news with different URL paths)
        if current_data['news_count'] > 0:
            cleanup_result = cleanup_duplicate_news(company_id)
            if cleanup_result.get('removed', 0) > 0:
                fixes_applied.append(f"Removed {cleanup_result['removed']} duplicate news items")
                logger.info(f"[VERIFICATION] Cleaned up {cleanup_result['removed']} duplicate news for {company.name}")

        verification['fixes_applied'] = fixes_applied
        verification['company_id'] = company_id
        verification['company_name'] = company.name

        # Log the verification result
        _log_verification_result(company, verification)

        return verification

    except Exception as e:
        logger.info(f"[VERIFICATION] Error: {e}")
        import traceback
        traceback.print_exc()
        return {'status': 'error', 'message': str(e), 'company_id': company_id}


def _basic_verification(current_data: Dict) -> Dict:
    """Basic verification without Claude API."""
    issues = []

    if not current_data['description']:
        issues.append({
            'field': 'description',
            'severity': 'critical',
            'message': 'No company description captured'
        })

    if not current_data['ticker']:
        issues.append({
            'field': 'ticker',
            'severity': 'warning',
            'message': 'No ticker symbol captured'
        })

    if current_data['projects_count'] == 0:
        issues.append({
            'field': 'projects',
            'severity': 'warning',
            'message': 'No projects captured'
        })

    if current_data['news_count'] == 0:
        issues.append({
            'field': 'news',
            'severity': 'warning',
            'message': 'No news items captured'
        })

    # Calculate score
    score = 100
    for issue in issues:
        if issue['severity'] == 'critical':
            score -= 25
        else:
            score -= 10
    score = max(0, score)

    # Status derives FROM the score, matching the documented bands
    # (complete 90-100, incomplete 50-89, needs_review <50). Computing them
    # independently stored contradictory pairs like (needs_review, 75).
    if score >= 90:
        status = 'complete'
    elif score >= 50:
        status = 'incomplete'
    else:
        status = 'needs_review'

    return {
        'status': status,
        'issues': issues,
        'overall_score': score,
        'missing_projects': [],
        'fixes_applied': []
    }


def _log_verification_result(company, verification: Dict):
    """Log verification results for review."""
    from core.models import CompanyVerificationLog

    try:
        CompanyVerificationLog.objects.create(
            company=company,
            status=verification.get('status', 'unknown'),
            overall_score=verification.get('overall_score', 0),
            issues=verification.get('issues', []),
            fixes_applied=verification.get('fixes_applied', []),
        )
    except Exception as e:
        # Model might not exist yet, just log to console
        logger.info(f"[VERIFICATION] Result for {company.name}: {verification.get('status')} (score: {verification.get('overall_score', 0)})")
        if verification.get('issues'):
            for issue in verification['issues']:
                logger.info(f"  - [{issue.get('severity', 'info')}] {issue.get('field')}: {issue.get('message')}")
        if verification.get('fixes_applied'):
            for fix in verification['fixes_applied']:
                logger.info(f"  - [FIXED] {fix}")


def cleanup_duplicate_news(company_id: int) -> Dict:
    """
    Detect and remove duplicate news items for a company.

    Duplicates are identified by:
    1. Same URL slug (e.g., /news/article vs /news/2026/article)
    2. Same title + date combination

    Returns a report of what was cleaned up.
    """
    from core.models import Company, NewsRelease

    try:
        company = Company.objects.get(id=company_id)
    except Company.DoesNotExist:
        return {'status': 'error', 'message': f'Company {company_id} not found'}

    news_items = list(NewsRelease.objects.filter(company=company))

    if not news_items:
        return {'status': 'ok', 'message': 'No news items to clean', 'removed': 0}

    # Track duplicates by slug
    slug_to_news = {}  # Map slug -> list of news items
    for news in news_items:
        slug = extract_url_slug(news.url)
        if slug and len(slug) > 10:  # Only meaningful slugs
            if slug not in slug_to_news:
                slug_to_news[slug] = []
            slug_to_news[slug].append(news)

    # Also track by title+date
    title_date_to_news = {}
    for news in news_items:
        key = f"{news.title.lower().strip()}|{news.release_date}"
        if key not in title_date_to_news:
            title_date_to_news[key] = []
        title_date_to_news[key].append(news)

    # Find and remove duplicates
    to_delete = set()

    # Remove slug duplicates (keep the one with shortest URL path - usually canonical)
    for slug, items in slug_to_news.items():
        if len(items) > 1:
            # Sort by URL depth (fewer slashes = more canonical)
            items.sort(key=lambda x: x.url.count('/'))
            # Keep first, delete rest
            for item in items[1:]:
                to_delete.add(item.id)

    # Remove title+date duplicates that weren't caught by slug
    for key, items in title_date_to_news.items():
        remaining = [i for i in items if i.id not in to_delete]
        if len(remaining) > 1:
            # Keep one, delete rest
            for item in remaining[1:]:
                to_delete.add(item.id)

    # Delete duplicates
    if to_delete:
        deleted_count = NewsRelease.objects.filter(id__in=to_delete).delete()[0]
        logger.info(f"[CLEANUP] Removed {deleted_count} duplicate news items for {company.name}")
        return {
            'status': 'cleaned',
            'company_id': company_id,
            'company_name': company.name,
            'removed': deleted_count,
            'remaining': len(news_items) - deleted_count,
            'message': f'Removed {deleted_count} duplicate news items'
        }

    return {
        'status': 'ok',
        'company_id': company_id,
        'company_name': company.name,
        'removed': 0,
        'remaining': len(news_items),
        'message': 'No duplicates found'
    }

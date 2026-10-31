"""
Fill Project.country (and province_state) where it is blank or 'Unknown'.

    manage.py backfill_project_locations --dry-run            # gazetteer pass, report
    manage.py backfill_project_locations                      # gazetteer pass, write
    manage.py backfill_project_locations --claude --dry-run   # + Claude pass, report + cost
    manage.py backfill_project_locations --claude             # + Claude pass, write
    manage.py backfill_project_locations --company-id 432 --no-province  # one company, country only

On 2026-09-22, 645 of 1,359 active projects had no country: 476 blank and
169 literally 'Unknown' (the onboarding default, since removed). Only 62 of
them carry a description and 586 belong to companies with no headquarters
country either, so there is no field to copy from. The location has to be
read out of the text that mentions the project: the project's own
description, the releases linked to it or that name it, the first pages of
any technical report filed for it, and the company description.

Pass 1 (free, deterministic): a gazetteer of countries, Canadian provinces
and US states is matched against that evidence. A country is accepted when
it is the only one mentioned, or leads the next by at least two mentions.

Pass 2 (--claude, billable): the projects pass 1 could not settle, and that
have at least 200 characters of evidence, go to claude-haiku-4-5 with the
evidence and a JSON answer is accepted at confidence >= 0.7. Dry-run prints
the count and an estimated cost before anything is spent.

Never overwrites a country already set. Projects with no evidence at all are
listed in the summary and left alone.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict

from django.core.management.base import BaseCommand
from django.db.models import Q

from core.models import Company, DocumentChunk, NewsRelease, Project
from core.project_linking import project_stem

logger = logging.getLogger(__name__)

CLAUDE_MODEL = 'claude-haiku-4-5'
MIN_EVIDENCE_CHARS = 200
EVIDENCE_CAP = 3000
CONFIDENCE_FLOOR = 0.7
# Haiku 4.5 list price: $1 / M input, $5 / M output. ~900 input + ~40 output
# tokens per project.
EST_COST_PER_CALL_USD = 0.0011

CANADA_PROVINCES = [
    'British Columbia', 'Alberta', 'Saskatchewan', 'Manitoba', 'Ontario', 'Quebec',
    'Québec', 'New Brunswick', 'Nova Scotia', 'Prince Edward Island', 'Newfoundland',
    'Labrador', 'Yukon', 'Northwest Territories', 'Nunavut',
]
# No 'Georgia': the state name collides with the country, and a Scottie
# Resources project in British Columbia is literally named Georgia.
US_STATES = [
    'Alaska', 'Arizona', 'Nevada', 'Idaho', 'Montana', 'Utah', 'Colorado', 'Wyoming',
    'New Mexico', 'California', 'Oregon', 'Washington State', 'Minnesota', 'Michigan',
    'Wisconsin', 'South Dakota', 'North Dakota', 'Texas', 'Tennessee', 'North Carolina',
    'South Carolina', 'Virginia', 'Alabama', 'Maine', 'Vermont',
    'New Hampshire', 'Pennsylvania', 'Kentucky', 'Arkansas', 'Missouri', 'Oklahoma',
]
COUNTRIES = [
    'Canada', 'Mexico', 'Peru', 'Chile', 'Argentina', 'Colombia', 'Ecuador', 'Bolivia',
    'Brazil', 'Guyana', 'Suriname', 'Venezuela', 'Uruguay', 'Paraguay', 'Nicaragua',
    'Honduras', 'Guatemala', 'Panama', 'Costa Rica', 'El Salvador', 'Haiti', 'Jamaica',
    'Cuba', 'Dominican Republic', 'Australia', 'New Zealand', 'Papua New Guinea',
    'Solomon Islands', 'New Caledonia', 'Fiji', 'Indonesia', 'Philippines', 'Malaysia',
    'Vietnam', 'Laos', 'Cambodia', 'Thailand', 'Myanmar', 'India', 'Pakistan',
    'Mongolia', 'China', 'Japan', 'South Korea', 'Taiwan', 'Kazakhstan', 'Kyrgyzstan',
    'Uzbekistan', 'Tajikistan', 'Armenia', 'Turkey', 'Türkiye', 'Iran', 'Oman', 'Jordan',
    'Saudi Arabia', 'Serbia', 'Bulgaria', 'Romania', 'Greece', 'Slovakia', 'Poland',
    'Germany', 'Austria', 'Italy', 'France', 'Spain', 'Portugal', 'Ireland',
    'United Kingdom', 'Scotland', 'Sweden', 'Finland', 'Norway', 'Iceland', 'Greenland',
    'Russia', 'Ukraine', 'Morocco', 'Mauritania', 'Senegal', 'Mali', 'Guinea',
    'Sierra Leone', 'Liberia', "Côte d'Ivoire", 'Ivory Coast', 'Ghana', 'Burkina Faso',
    'Niger', 'Nigeria', 'Cameroon', 'Gabon', 'Democratic Republic of Congo', 'DRC',
    'Angola', 'Zambia', 'Zimbabwe', 'Botswana', 'Namibia', 'South Africa', 'Mozambique',
    'Madagascar', 'Tanzania', 'Kenya', 'Uganda', 'Ethiopia', 'Eritrea', 'Sudan', 'Egypt',
]
COUNTRY_ALIASES = {
    'united states': 'USA', 'united states of america': 'USA', 'u.s.a.': 'USA',
    'u.s.': 'USA', 'usa': 'USA', 'us': 'USA', 'america': 'USA',
    'ivory coast': "Côte d'Ivoire", 'türkiye': 'Turkey', 'québec': 'Quebec',
    'drc': 'Democratic Republic of Congo',
}


def _wb(term: str) -> re.Pattern:
    return re.compile(r'(?<![A-Za-z])' + re.escape(term) + r'(?![A-Za-z])', re.IGNORECASE)


# Longest term first, and each match is blanked out of the evidence before
# shorter terms are tried, so 'New Mexico' never also counts as 'Mexico' and
# 'Papua New Guinea' never also counts as 'Guinea'.
GAZETTEER: list[tuple[re.Pattern, str, str]] = sorted(
    [(_wb(p), 'Canada', p) for p in CANADA_PROVINCES]
    + [(_wb(s), 'USA', s) for s in US_STATES]
    + [(_wb(c), c, '') for c in COUNTRIES]
    + [(_wb(a), 'USA', '') for a in ('United States', 'U.S.', 'USA')],
    key=lambda entry: -len(entry[0].pattern),
)


def normalize_country(value: str) -> str:
    v = (value or '').strip()
    return COUNTRY_ALIASES.get(v.lower(), v)


def gather_evidence(project: Project, release_rows: list[tuple[str, str]],
                    company_project_count: int) -> str:
    """Text that plausibly locates this project, most specific first."""
    parts: list[str] = []
    if project.description:
        parts.append(project.description)
    stem = project_stem(project.name)
    for title, summary in release_rows:
        text = f'{title}. {summary or ""}'
        if stem and stem in text.lower():
            parts.append(text)
    for text in DocumentChunk.objects.filter(
        document__project=project,
    ).order_by('document_id', 'chunk_index').values_list('text', flat=True)[:3]:
        parts.append(text)
    # A company description locates its only project; with several projects it
    # is ambiguous, so it is used only as a last resort with nothing else.
    if project.company.description and (company_project_count == 1 or not parts):
        parts.append(project.company.description)
    return '\n'.join(p.strip() for p in parts if p)[:EVIDENCE_CAP]


def gazetteer_guess(evidence: str, project_name: str = '') -> tuple[str, str] | None:
    countries: Counter = Counter()
    province_for: dict[str, Counter] = defaultdict(Counter)
    for pattern, country, province in GAZETTEER:
        # A place name that is part of the project's own name is not a
        # location clue ("Georgia Project", "Nevada King", "Mexico Silver").
        if pattern.search(project_name or ''):
            continue
        evidence, n = pattern.subn(' ', evidence)
        if not n:
            continue
        country = normalize_country(country)
        countries[country] += n
        if province:
            province_for[country][normalize_country(province)] += n
    if not countries:
        return None
    ranked = countries.most_common(2)
    top, top_n = ranked[0]
    if len(ranked) > 1 and top_n - ranked[1][1] < 2:
        return None
    province = province_for[top].most_common(1)[0][0] if province_for[top] else ''
    return top, province


def claude_guess(client, project: Project, evidence: str) -> tuple[str, str, float] | None:
    prompt = (
        f'Project: "{project.name}" owned by {project.company.name}.\n'
        f'From the evidence below, in which country (and province/state if stated) '
        f'is this mineral project located? Answer only from the evidence; if it does '
        f'not say, return an empty country.\n\n'
        f'Reply with JSON only: {{"country": "...", "province_state": "...", '
        f'"confidence": 0.0-1.0}}\n\nEVIDENCE:\n{evidence}'
    )
    try:
        response = client.messages.create(
            model=CLAUDE_MODEL, max_tokens=120,
            messages=[{'role': 'user', 'content': prompt}],
        )
        text = ''.join(b.text for b in response.content if getattr(b, 'type', '') == 'text').strip()
        if text.startswith('```'):
            text = text.strip('`').split('\n', 1)[-1].rsplit('```', 1)[0]
        data = json.loads(text)
        return (
            normalize_country(str(data.get('country', ''))),
            str(data.get('province_state', '') or '')[:100],
            float(data.get('confidence', 0) or 0),
        )
    except Exception as exc:  # noqa: BLE001 — one bad answer must not stop the batch
        logger.warning('Claude location guess failed for project %s: %s', project.id, exc)
        return None


class Command(BaseCommand):
    help = "Fill blank/'Unknown' Project.country from the text that mentions each project."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Report; write nothing.')
        parser.add_argument('--claude', action='store_true',
                            help='Send unresolved projects with evidence to Claude (billable).')
        parser.add_argument('--limit', type=int, default=None, help='Cap projects considered.')
        parser.add_argument('--company-id', type=int, default=None,
                            help='Only this company (the onboarding backfill step).')
        parser.add_argument('--no-province', action='store_true',
                            help='Set the country only, never province_state. The evidence is '
                                 "the company's releases as a whole, so the province is the one "
                                 'the company mentions most: with projects in two states the '
                                 'country is right and the state is likely wrong.')

    def handle(self, *args, **opts):
        candidates = (
            Project.objects
            .filter(is_active=True)
            .filter(Q(country='') | Q(country__iexact='unknown'))
            .select_related('company')
            .order_by('company_id', 'id')
        )
        if opts.get('company_id'):
            candidates = candidates.filter(company_id=opts['company_id'])
        if opts['limit']:
            candidates = candidates[: opts['limit']]
        candidates = list(candidates)

        company_ids = {p.company_id for p in candidates}
        releases_by_company: dict[int, list[tuple[str, str]]] = defaultdict(list)
        for cid, title, summary in (
            NewsRelease.objects.filter(company_id__in=company_ids)
            .order_by('-release_date')
            .values_list('company_id', 'title', 'summary')[:20000]
        ):
            if len(releases_by_company[cid]) < 60:
                releases_by_company[cid].append((title, summary))
        project_counts = Counter(
            Project.objects.filter(company_id__in=company_ids, is_active=True)
            .values_list('company_id', flat=True)
        )

        resolved: list[tuple[Project, str, str, str]] = []  # project, country, province, how
        unresolved_with_evidence: list[tuple[Project, str]] = []
        no_evidence = 0

        for project in candidates:
            evidence = gather_evidence(
                project, releases_by_company.get(project.company_id, []),
                project_counts[project.company_id],
            )
            if len(evidence) < MIN_EVIDENCE_CHARS:
                no_evidence += 1
                continue
            guess = gazetteer_guess(evidence, f'{project.name} {project.company.name}')
            if guess:
                resolved.append((project, guess[0], guess[1], 'gazetteer'))
            else:
                unresolved_with_evidence.append((project, evidence))

        claude_calls = 0
        if opts['claude'] and unresolved_with_evidence and not opts['dry_run']:
            import anthropic
            from django.conf import settings
            client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
            for project, evidence in unresolved_with_evidence:
                claude_calls += 1
                answer = claude_guess(client, project, evidence)
                if answer and answer[0] and answer[2] >= CONFIDENCE_FLOOR:
                    resolved.append((project, answer[0], answer[1], f'claude {answer[2]:.2f}'))

        if opts.get('no_province'):
            resolved = [(project, country, '', how) for project, country, _province, how in resolved]

        if not opts['dry_run']:
            for project, country, province, _how in resolved:
                fields = {'country': country[:100]}
                if province and not project.province_state:
                    fields['province_state'] = province[:100]
                Project.objects.filter(pk=project.pk).update(**fields)

        verb = 'would set' if opts['dry_run'] else 'set'
        by_how = Counter(how.split()[0] for _, _, _, how in resolved)
        self.stdout.write(
            f"{len(candidates)} projects without a country: {verb} {len(resolved)} "
            f"({dict(by_how)}); {len(unresolved_with_evidence) - (claude_calls and len([r for r in resolved if r[3].startswith('claude')]) or 0)} "
            f"unresolved with evidence; {no_evidence} with no usable evidence."
        )
        if opts['dry_run'] and unresolved_with_evidence:
            n = len(unresolved_with_evidence)
            self.stdout.write(
                f"--claude would send {n} projects to {CLAUDE_MODEL}, "
                f"estimated cost ${n * EST_COST_PER_CALL_USD:.2f}"
            )
        if claude_calls:
            self.stdout.write(
                f"Claude calls made: {claude_calls}, estimated cost "
                f"${claude_calls * EST_COST_PER_CALL_USD:.2f}"
            )
        for project, country, province, how in resolved[:25]:
            self.stdout.write(f"  {project.company.name} — {project.name}: "
                              f"{country}{', ' + province if province else ''}  [{how}]")
        if len(resolved) > 25:
            self.stdout.write(f"  … and {len(resolved) - 25} more")

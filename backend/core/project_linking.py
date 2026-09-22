"""
Link a news release to one of its company's projects by name.

`NewsRelease.project` had never been set on any row (0 of 1,900 releases in
the 90 days to 2026-09-22), although 31% of releases name a project in their
title or summary. Everything that wants to group news by project — the
weekly report's drill board, the project pages, the release archive — was
stuck at the company level for want of this one deterministic match.

Rules, in order:
  1. A match must be a whole-word occurrence of the project's *stem* — the
     name with a trailing generic word (project, property, mine, deposit,
     claims, prospect) removed — and the stem must be at least four
     characters. "Gold Project" stems to "gold" and is skipped as generic.
  2. Title matches win over summary matches.
  3. Among several matches in the same field, the longest stem wins (so
     "Lucy North" beats "Lucy").
  4. Two different projects matching only in the summary is ambiguous:
     return None rather than guess.

Pure functions; no database access. Used at storage time by
`mcp_servers/news_release_storage.py` and in bulk by
`manage.py link_release_projects`.
"""

from __future__ import annotations

import re
from typing import Iterable

_GENERIC_TAIL = re.compile(
    r"\s+(project|property|properties|mine|deposit|claims?|prospect|projects?)$",
    re.IGNORECASE,
)
# Stems that would match far too much on their own.
_GENERIC_STEMS = frozenset({
    'gold', 'silver', 'copper', 'nickel', 'lithium', 'uranium', 'zinc',
    'cobalt', 'graphite', 'platinum', 'palladium', 'main', 'north', 'south',
    'east', 'west', 'central', 'new', 'flagship', 'exploration', 'mining',
    'mineral', 'minerals', 'resources', 'metals', 'corp', 'district',
})
MIN_STEM_LEN = 4


def project_stem(name: str) -> str | None:
    """Return the lower-cased matchable stem of a project name, or None."""
    stem = _GENERIC_TAIL.sub('', (name or '').strip()).strip().lower()
    if len(stem) < MIN_STEM_LEN or stem in _GENERIC_STEMS:
        return None
    return stem


def _find(stem: str, text: str) -> bool:
    return re.search(r'(?<![A-Za-z0-9])' + re.escape(stem) + r'(?![A-Za-z0-9])', text) is not None


def match_project(projects: Iterable[tuple[int, str]], title: str, summary: str = '') -> int | None:
    """
    projects: iterable of (project_id, project_name) for ONE company.
    Returns the id of the project the release is about, or None.
    """
    stems = []
    for pid, name in projects:
        stem = project_stem(name)
        if stem:
            stems.append((pid, stem))
    if not stems:
        return None

    title_l = (title or '').lower()
    summary_l = (summary or '').lower()

    title_hits = [(pid, stem) for pid, stem in stems if _find(stem, title_l)]
    if title_hits:
        return max(title_hits, key=lambda h: len(h[1]))[0]

    summary_hits = [(pid, stem) for pid, stem in stems if _find(stem, summary_l)]
    distinct = {pid for pid, _ in summary_hits}
    if len(distinct) == 1:
        return summary_hits[0][0]
    return None

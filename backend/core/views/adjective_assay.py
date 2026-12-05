"""The Adjective Assay's receipt: what was counted in one release
(core/adjective_assay.py; the "Socrates Personality Layer" doc, section 5).

GET /api/news-releases/<id>/assay/

The score is the text's, not the company's. Every promotional hit comes
back with its sentence and its place in it, and the evidence with its
counts and a sample of the figures, so the reader can check the arithmetic.
"""
import re

from django.core.cache import cache
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .. import adjective_assay as aa
from ..models import NewsRelease

SAMPLE_FIGURES = 12
SENTENCE_MAX = 320
METHOD = ("Promotion counted against evidence: each promotional word or phrase is a point, two in the "
          "headline, half beside a figure with a unit; each figure with a unit, table row, named "
          "Qualified Person, named assay lab and QA/QC paragraph is a point of evidence. Score = 100 x "
          "promotion / (promotion + evidence). The forward-looking statements, the About paragraph, the "
          "contact block and the exchange's disclaimer are left out, and words inside the company's or its "
          "projects' names are not counted. The band is where the score sits among every release on file.")

_SENTENCE_END = re.compile(r'(?<=[.!?])\s+|\n')


def _sentence(body: str, start: int, end: int):
    """The sentence around [start, end) and the hit's place in it."""
    left = 0
    for m in _SENTENCE_END.finditer(body, 0, start):
        left = m.end()
    m = _SENTENCE_END.search(body, end)
    right = m.start() if m else len(body)
    s, e = left, right
    if e - s > SENTENCE_MAX:
        s = max(s, start - SENTENCE_MAX // 2)
        e = min(e, s + SENTENCE_MAX)
    text = body[s:e]
    lead = '…' if s > left else ''
    tail = '…' if e < right else ''
    return f"{lead}{text}{tail}", start - s + len(lead), end - s + len(lead)


def receipt(release) -> dict:
    names = aa.names_for([release.company_id]).get(release.company_id, ())
    res = aa.assay(release.full_text or '', release.title or '', names, aa.labs_on_file())
    hits = []
    for h in res.hits:
        if h.where == 'headline':
            sentence, s, e = release.title, h.start, h.start + len(h.text)
        else:
            sentence, s, e = _sentence(res.body, h.start, h.start + len(h.text))
        hits.append({'label': h.label.replace('banned:', ''), 'group': h.group, 'where': h.where,
                     'weight': h.weight, 'backed': h.backed, 'sentence': sentence, 'at': [s, e]})
    band = aa.band_info(res.score)
    return {
        'id': release.id,
        'title': release.title,
        'scored': res.score is not None,
        'reason': res.reason,
        'score': None if res.score is None else round(res.score),
        'band': band,
        'bands': [label for _, label, _ in aa.BANDS],
        'promotion': round(res.promotion, 1),
        'evidence': round(res.evidence, 1),
        'hits': hits,
        'figures': res.figures,
        'figure_samples': [res.body[s:e] for s, e in res.figure_spans[:SAMPLE_FIGURES]],
        'table_rows': res.table_rows,
        'qualified_person': res.qp,
        'lab': res.lab,
        'qaqc': res.qaqc,
        'method': METHOD,
        'version': aa.VERSION,
    }


@api_view(['GET'])
@permission_classes([AllowAny])
def release_assay(request, release_id):
    key = f'adjective_assay:receipt:v{aa.VERSION}:{release_id}'
    hit = cache.get(key)
    if hit is not None:
        return Response(hit)
    release = (NewsRelease.objects.filter(NewsRelease.shown_q(), id=release_id, company__is_active=True)
               .only('id', 'company_id', 'title', 'full_text').first())
    if release is None or not release.full_text:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    data = receipt(release)
    cache.set(key, data, 3600)
    return Response(data)

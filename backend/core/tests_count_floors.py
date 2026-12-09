"""
Counts in backend copy come from core/count_floors.py (SEO plan of
2026-12-09, consistency sweep): the welcome emails said "500+ profiles"
with 423 companies on file, and the frontend's own test reads `frontend/`
only. No database.
"""

import re
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase

from core.count_floors import FLOORS

# The frontend test's pattern (tests/unit/countFloors.test.mjs), with
# "profiles" added: the welcome emails count profiles.
TYPED_FLOOR = re.compile(
    r'\b\d[\d,]*\+\s+(?:[A-Za-z-]+\s+){0,3}'
    r'(?:companies|miners|stocks|terms|reports|releases|filings|documents|'
    r'definitions|profiles)\b'
)
DJANGO_TAG = re.compile(r'{%.*?%}|{{.*?}}|{#.*?#}', re.S)

BACKEND = Path(settings.BASE_DIR)
FRONTEND_FLOORS = BACKEND.parent / 'frontend' / 'lib' / 'countFloors.ts'


def template_files():
    for root in [BACKEND / 'core' / 'templates', BACKEND / 'templates']:
        if root.is_dir():
            yield from (p for p in root.rglob('*') if p.suffix in ('.html', '.txt'))


class CountFloorsTests(SimpleTestCase):
    def test_same_floors_as_the_frontend(self):
        if not FRONTEND_FLOORS.exists():
            self.skipTest('no frontend checkout beside the backend')
        src = FRONTEND_FLOORS.read_text(encoding='utf-8')
        block = src[src.index('export const FLOORS'):]
        block = block[:block.index('}')]
        frontend = dict(re.findall(r'(\w+):\s*"([^"]+)"', block))
        self.assertEqual(frontend, FLOORS)

    def test_no_template_types_a_floor(self):
        offenders = []
        for path in template_files():
            text = DJANGO_TAG.sub(' ', path.read_text(encoding='utf-8'))
            text = re.sub(r'\s+', ' ', text)
            for m in TYPED_FLOOR.finditer(text):
                offenders.append(f'{path.relative_to(BACKEND)}: {m.group(0)}')
        self.assertEqual(offenders, [])

    def test_welcome_emails_print_the_floor(self):
        for name in ('welcome_email_beta.html', 'welcome_email_draft.html'):
            html = render_to_string(name, {'floors': FLOORS})
            text = re.sub(r'\s+', ' ', html)
            self.assertIn(f"{FLOORS['companies']} ", text, name)
            self.assertNotIn('500+', text, name)

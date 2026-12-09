"""
Published answers placed beyond their own page (2026-11-27, item 14 of the
Ask Socrates engagement plan): the excerpt the guides, the company profiles
and the /ask-socrates introduction show, and the companies an answer counts
for on a profile (core/socrates_publishing.py, views/socrates.py).
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import socrates_publishing as publishing
from core.models import Company, SocratesDialogue, SocratesTurn

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                      'LOCATION': 'tests-socrates-public-answers'}}


class ExcerptTests(SimpleTestCase):
    def test_plain_prose_from_markdown(self):
        text = ('## Kuya Silver Corp (CSE: KUYA)\n\n'
                '**Snapshot:** C$0.52 per share, see [the release](https://example.com/r).\n'
                '- **Bethania** (Peru) in production\n'
                '1. Silver Kings, early stage\n'
                '[[follow-up]] What did it pay for Bethania?')
        self.assertEqual(
            publishing.answer_excerpt(text),
            'Snapshot: C$0.52 per share, see the release. Bethania (Peru) in production; '
            'Silver Kings, early stage')

    def test_bold_only_lines_are_sub_headings(self):
        text = '**Terms of the raise**\n- Oct 27: up to $1,000,000 in units\n- Nov 4: upsized'
        self.assertEqual(publishing.answer_excerpt(text),
                         'Oct 27: up to $1,000,000 in units; Nov 4: upsized')

    def test_a_table_gives_way_to_the_prose_around_it(self):
        text = ('Six gold companies with Quebec projects:\n\n'
                '| Company | Ticker |\n|---|---|\n| Sirios Resources | SOI |\n\n'
                'All are early-stage explorers.')
        self.assertEqual(publishing.answer_excerpt(text),
                         'Six gold companies with Quebec projects: All are early-stage explorers.')

    def test_cut_at_the_word_limit_with_an_ellipsis(self):
        text = ' '.join(f'w{i}' for i in range(100))
        out = publishing.answer_excerpt(text, max_words=60)
        self.assertEqual(len(out.split()), 60)
        self.assertTrue(out.endswith('w59…'))

    def test_short_answer_is_whole(self):
        self.assertEqual(publishing.answer_excerpt('Hole AG-1 returned 10 m at 2 g/t gold.'),
                         'Hole AG-1 returned 10 m at 2 g/t gold.')

    def test_words_with_underscores_keep_them(self):
        self.assertEqual(publishing.answer_excerpt('The field market_cap_usd is in *US* dollars.'),
                         'The field market_cap_usd is in US dollars.')


@override_settings(CACHES=LOCMEM)
class AboutCompanyTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = get_user_model().objects.create_superuser(
            username='ed', email='ed@x.test', password='x' * 16)
        self.acme = Company.objects.create(name='Acme Gold Corp.', is_active=True, status='public')
        self.zeta = Company.objects.create(name='Zeta Copper Ltd.', is_active=True, status='public')
        self.anon = APIClient()

    def publish(self, question, answer='Hole AG-1 returned 10 m at 2 g/t gold.', slug=None, **fields):
        d = SocratesDialogue.objects.create(user=self.owner, title=question, **fields)
        SocratesTurn.objects.create(dialogue=d, role='user', content=question)
        SocratesTurn.objects.create(dialogue=d, role='assistant', content=answer)
        d.is_public = True
        d.public_slug = slug or f'answer-{d.pk}'
        d.published_at = timezone.now()
        d.save()
        publishing.clear_public_cache()
        return d

    def rows(self, company=None):
        url = '/api/socrates/public/' + (f'?company={company}' if company else '')
        return self.anon.get(url).json()['results']

    def test_unscoped_question_counts_for_the_company_it_names(self):
        self.publish('What did Acme Gold just report from the drill bit?', slug='acme')
        self.assertEqual([r['slug'] for r in self.rows(self.acme.id)], ['acme'])
        self.assertEqual(self.rows(self.zeta.id), [])
        row = self.rows()[0]
        self.assertEqual(row['company_ids'], [self.acme.id])
        self.assertEqual(row['excerpt'], 'Hole AG-1 returned 10 m at 2 g/t gold.')
        self.assertIsNone(row['company'])   # the record is unchanged

    def test_the_answers_own_company_wins(self):
        self.publish('How does Acme Gold compare?', slug='scoped', company=self.zeta)
        self.assertEqual([r['slug'] for r in self.rows(self.zeta.id)], ['scoped'])
        self.assertEqual(self.rows(self.acme.id), [])

    def test_a_question_naming_two_companies_counts_for_neither(self):
        self.publish('Compare Acme Gold with Zeta Copper', slug='both')
        self.assertEqual(self.rows()[0]['company_ids'], [])
        self.assertEqual(self.rows(self.acme.id), [])

    def test_detail_carries_the_excerpt(self):
        self.publish('What did Acme Gold report?', answer='## Heading\n\n**Hole AG-1** hit gold.', slug='d')
        body = self.anon.get('/api/socrates/public/d/').json()
        self.assertEqual(body['excerpt'], 'Hole AG-1 hit gold.')

    def test_a_turn_added_after_publication_is_not_the_excerpt(self):
        d = self.publish('What did Acme Gold report?', answer='First answer.', slug='later')
        SocratesTurn.objects.create(dialogue=d, role='assistant', content='Later answer.')
        SocratesTurn.objects.filter(dialogue=d, content='First answer.').update(
            created_at=d.published_at - timedelta(minutes=1))
        SocratesTurn.objects.filter(dialogue=d, content='Later answer.').update(
            created_at=d.published_at + timedelta(minutes=1))
        publishing.clear_public_cache()
        self.assertEqual(self.rows()[0]['excerpt'], 'First answer.')

    def test_a_source_row_for_a_company_no_longer_shown_is_left_off(self):
        # Found by the first link check (2026-12-09): a published answer's
        # company row pointed at a company deactivated since, a 404.
        gone = Company.objects.create(name='Gone Gold Ltd.', is_active=True, status='public')
        d = self.publish('Which gold companies have reserves?', slug='rows')
        answer = SocratesTurn.objects.get(dialogue=d, role='assistant')
        answer.sources = [
            {'kind': 'company', 'title': 'Acme Gold Corp.', 'url': f'/companies/{self.acme.id}-acme-gold-corp'},
            {'kind': 'company', 'title': 'Gone Gold Ltd.', 'url': f'/companies/{gone.id}-gone-gold'},
            {'kind': 'release', 'title': 'A release', 'url': 'https://example.com/r'},
            {'kind': 'tool', 'title': 'Peer comparison', 'url': f'/investor-tools/peer-comparison?company_id={gone.id}'},
        ]
        answer.save(update_fields=['sources'])

        def titles():
            body = self.anon.get('/api/socrates/public/rows/').json()
            return [s['title'] for t in body['turns'] for s in t.get('sources') or []]

        self.assertEqual(len(titles()), 4)
        Company.objects.filter(id=gone.id).update(is_active=False)
        self.assertEqual(titles(), ['Acme Gold Corp.', 'A release', 'Peer comparison'])
        # the stored turn keeps its row, so a company shown again has it back
        answer.refresh_from_db()
        self.assertEqual(len(answer.sources), 4)
        Company.objects.filter(id=gone.id).update(is_active=True)
        self.assertEqual(len(titles()), 4)

